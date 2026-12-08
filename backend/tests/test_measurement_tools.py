from datetime import datetime, timedelta, timezone
import os
from unittest import TestCase
from unittest.mock import patch
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import ValidationError

from backend.health_records import Series, confirm_record
from backend.measurement_summary import load_summary, summarize_window
from backend.measurement_tools import Confirmation, ToolCall, execute_tool, save_confirmed


NOW = datetime.now(timezone.utc)


class MeasurementToolsTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"JWT_SECRET_KEY": "synthetic-confirmation-signing-test-key"}))

    def glucose(self, **override):
        return ToolCall(name="record_glucose", arguments={
            "value": 112, "unit": "mg/dL", "context": "fasting",
            "measured_at": "2025-01-01T12:00:00Z", **override,
        })

    def test_window_counts_stats_trend_and_inclusive_start(self):
        times = [NOW - timedelta(days=i) for i in (8, 7, 4, 2, 1, 0)]
        rows = [{"reading_id": i, "measured_at": t, "value": v}
                for i, (t, v) in enumerate(zip(times, [11, 100, 105, None, 130, 99], strict=True))]
        outcome = summarize_window(reversed(rows), ("value",), start=times[1], end=NOW)
        self.assertEqual(outcome["count"], 4)
        self.assertEqual(outcome["fields"]["value"], {
            "count": 3, "missing": 1, "average": 111.67, "min": 100, "max": 130,
            "latest": {"measured_at": times[4], "value": 130}, "trend": "increasing", "delta": 30,
        })

    def test_source_context_freshness_and_interpolated_cgm(self):
        first = {"reading_id": 1, "measured_at": NOW - timedelta(days=8), "glucose_mg_dl": 107,
                 "measurement_context": "fasting"}
        second = {"reading_id": 2, "measured_at": NOW - timedelta(days=1), "glucose_mg_dl": 160,
                  "is_interpolated": True}
        with patch("backend.measurement_summary.list_records", side_effect=[[first], [second], [], []]) as read:
            result = load_summary(102, sources=("manual_glucose", "cgm", "blood_pressure"), now=NOW)
        self.assertTrue(all(call.args[1] == 102 and not call.kwargs["include_notes"] for call in read.call_args_list))
        series = result["series"]
        self.assertEqual(series["manual_glucose"]["status"], "stale")
        self.assertEqual(series["manual_glucose"]["windows"]["7"]["count"], 0)
        self.assertEqual(series["manual_glucose"]["windows"]["30"]["by_context"]["fasting"]["count"], 1)
        self.assertEqual(series["cgm"]["windows"]["7"]["excluded_cgm_points"], 1)
        self.assertEqual(series["cgm"]["windows"]["7"]["fields"]["glucose_mg_dl"]["trend"], "insufficient")
        self.assertEqual(series["blood_pressure"]["status"], "missing")

    def test_invalid_write_fields_and_read_member_override(self):
        for invalid in ({"unit": "mmol/L"}, {"value": -1}, {"measured_at": "2025-01-01T00:00:00"},
                        {"measured_at": "2099-01-01T00:00:00Z"}, {"member_id": 102}):
            with self.subTest(invalid=invalid), self.assertRaises(HTTPException):
                execute_tool(101, self.glucose(**invalid))
        with self.assertRaises(HTTPException):
            execute_tool(101, ToolCall(name="read_glucose", arguments={"member_id": 102}))

    def test_utc_window_across_dst_excludes_null_and_end_boundary(self):
        clock = datetime(2026, 3, 11, 8, tzinfo=ZoneInfo("America/New_York"))
        end = clock.astimezone(timezone.utc)
        start = end - timedelta(days=7)
        rows = [{"reading_id": i, "measured_at": stamp, "glucose_mg_dl": value,
                 "is_interpolated": interpolate, "measurement_context": None}
                for i, (stamp, value, interpolate) in enumerate(
                    [(None, 440, False), (start, 109, False), (end, 999, True)])]
        with patch("backend.measurement_summary.list_records", return_value=rows) as load:
            result = load_summary(101, sources=("manual_glucose", "cgm"), days=(7,), now=clock)
        self.assertEqual(load.call_args.kwargs["start"], start)
        self.assertEqual(result["as_of"], end)
        self.assertEqual(result["series"]["manual_glucose"]["windows"]["7"]["unknown_context"], 1)
        self.assertEqual(result["series"]["cgm"]["windows"]["7"]["excluded_cgm_points"], 0)
        self.assertEqual(result["series"]["cgm"]["windows"]["7"]["fields"]["glucose_mg_dl"]["average"], 109)

    def test_corrupt_values_and_noncanonical_timestamp_are_rejected(self):
        with self.assertRaises(HTTPException) as invalid:
            summarize_window([{"measured_at": NOW, "reading_id": 1, "value": "corrupt"}],
                             ("value",), start=NOW, end=NOW+timedelta(seconds=1))
        self.assertEqual(invalid.exception.status_code, 503)
        for timestamp in ("20250101T120000Z", "2025-01-01T12:00:00+09:00:30"):
            with self.subTest(timestamp=timestamp), self.assertRaises(HTTPException) as invalid:
                execute_tool(101, self.glucose(measured_at=timestamp))
            self.assertEqual(invalid.exception.status_code, 422)

    def test_confirmation_checks_expiry_owner_and_payload_and_reuses_receipt(self):
        call = self.glucose()
        with patch("backend.measurement_tools.confirm_record",
                   return_value={"reading_id": 9, "replayed": False}) as write:
            options = execute_tool(101, call)
            write.assert_not_called()
            body = Confirmation(confirmed=True, token=options["token"], proposal=call)
            with self.assertRaises(ValidationError):
                Confirmation(confirmed="true", token=options["token"], proposal=call)
            with self.assertRaises(HTTPException):
                save_confirmed(102, body)
            with self.assertRaises(HTTPException):
                save_confirmed(101, body.model_copy(update={"proposal": self.glucose(value=140)}))
            expired = execute_tool(101, call, now=NOW - timedelta(minutes=6))
            with self.assertRaises(HTTPException):
                save_confirmed(101, body.model_copy(update={"token": expired["token"]}))
            write.assert_not_called()
            self.assertEqual(save_confirmed(101, body)["reading_id"], 9)
            first_id = write.call_args.args[-1]
            equivalent = self.glucose(value="112.0", measured_at="2025-01-01T21:00:00+09:00")
            new = execute_tool(101, equivalent)
            save_confirmed(101, Confirmation(confirmed=True, token=new["token"], proposal=equivalent))
            self.assertEqual(write.call_args.args[-1], first_id)

    def test_receipt_conflict_does_not_insert_measurement_again(self):
        with patch("backend.health_records.record_cursor") as connection:
            cursor = connection.return_value.__enter__.return_value
            cursor.fetchone.side_effect = [None, (9,)]
            self.assertEqual(confirm_record(Series.GLUCOSE, 101, {}, "receipt"),
                             {"reading_id": 9, "replayed": True})
        self.assertEqual(cursor.execute.call_count, 2)
        self.assertIn("ON CONFLICT", cursor.execute.call_args_list[0].args[0])
        self.assertEqual(cursor.execute.call_args_list[1].args[1], (101, "receipt"))

    def test_two_windows_and_reject_untrusted_read_arguments(self):
        with patch("backend.measurement_tools.load_summary", return_value={}) as read:
            execute_tool(101, ToolCall(name="read_glucose", arguments={"days": [7, 30], "source": "cgm"}))
            self.assertEqual(read.call_args.kwargs["days"], (7, 30))
            self.assertEqual(read.call_args.kwargs["sources"], ("cgm",))
            execute_tool(101, ToolCall(name="summarize_measurements", arguments={"source": "cgm"}))
            self.assertEqual(read.call_args.kwargs["sources"], ("cgm", "blood_pressure"))
            for name, arguments in (
                ("read_glucose", {"days": [7, 7]}), ("read_glucose", {"days": [7, 13]}),
                ("read_glucose", {"days": ["7", 30]}), ("read_glucose", {"days": True}),
                ("read_glucose", {"days": [7, 30], "member_id": 102}),
                ("read_blood_pressure", {"source": "cgm"}),
            ):
                with self.subTest(arguments=arguments), self.assertRaises(HTTPException):
                    execute_tool(101, ToolCall(name=name, arguments=arguments))
            self.assertEqual(read.call_count, 2)

    def test_measurement_write_failure_leaves_receipt_in_same_rollback_scope(self):
        import psycopg2
        from unittest.mock import MagicMock

        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = ("receipt",)
        cursor.execute.side_effect = [None, psycopg2.DatabaseError("synthetic insert failure")]
        values = {"systolic_mm_hg": 120, "diastolic_mm_hg": 80, "measured_at": NOW, "note": None}
        with patch("backend.health_records.get_write_connection", return_value=connection), \
                self.assertRaises(HTTPException) as caught:
            confirm_record(Series.PRESSURE, 101, values, "receipt")
        self.assertEqual(caught.exception.status_code, 503)
        self.assertIs(connection.__exit__.call_args.args[0], psycopg2.DatabaseError)
        self.assertIn("measurement_tool_receipt", cursor.execute.call_args_list[0].args[0])
        self.assertIn("blood_pressure_reading_manual", cursor.execute.call_args_list[1].args[0])
        self.assertEqual(cursor.execute.call_count, 2)
