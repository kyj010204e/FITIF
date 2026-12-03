from datetime import datetime, timedelta, timezone
import os
import unittest
from unittest.mock import patch

import jwt
from fastapi.testclient import TestClient

from backend.main import app
from backend.patient_context import load_measurement_history
from backend.routers.auth import JWT_ALGORITHM, JWT_AUDIENCE, JWT_ISSUER, create_access_token


KEY = "synthetic-measurement-test-signing-key"
WHEN = "2025-01-01T08:00:00+09:00"


class MeasurementIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"JWT_SECRET_KEY": KEY}))
        self.enterContext(patch("psycopg2.connect", side_effect=AssertionError("Real DB is forbidden")))
        auth = self.enterContext(patch("backend.routers.auth.get_connection"))
        auth_cursor = auth.return_value.cursor.return_value.__enter__.return_value
        auth_cursor.fetchone.side_effect = lambda: (auth_cursor.execute.call_args.args[1][0], "synthetic", None)
        self.read = self.enterContext(patch("backend.health_records.get_connection"))
        self.write = self.enterContext(patch("backend.health_records.get_write_connection"))
        self.r = self.read.return_value.cursor.return_value.__enter__.return_value
        self.w = self.write.return_value.cursor.return_value.__enter__.return_value
        self.client = self.enterContext(TestClient(app))

    def headers(self, owner=101):
        return {"Authorization": "Bearer " + create_access_token(owner, KEY)}

    def test_frontend_manual_contract_and_source_preserving_update(self):
        path = "/api/glucose/readings"
        value = {"glucose_mg_dl": 112, "measured_at": WHEN, "measurement_context": "after_meal",
                 "measurement_method": "fingerstick", "note": None}
        timestamp = datetime.fromisoformat(WHEN)
        row = (7, 112, timestamp, "after_meal", "fingerstick", None, "manual", timestamp)
        self.w.fetchone.return_value = row
        response = self.client.post(path, json={**value, "input_method": "manual"}, headers=self.headers())
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.w.execute.call_args.args[1][0], 101)
        self.r.fetchall.return_value = [row]
        response = self.client.get(path, headers=self.headers())
        self.assertEqual(response.json()["readings"][0]["reading_id"], 7)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        response = self.client.put(path + "/7", json=value, headers=self.headers())
        self.assertEqual(response.status_code, 200)
        statement, params = self.w.execute.call_args.args
        self.assertNotIn("input_method =", statement)
        self.assertEqual(params[-2:], (101, 7))

    def test_glucose_update_rejects_future_measurement_before_writing(self):
        response = self.client.put("/api/glucose/readings/7", headers=self.headers(), json={
            "glucose_mg_dl": 112,
            "measured_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
        })
        self.assertEqual(response.status_code, 422)
        self.write.assert_not_called()

    def test_blood_pressure_crud_and_cross_patient_denial(self):
        path = "/api/blood-pressure/readings"
        value = {"systolic_mm_hg": 120, "diastolic_mm_hg": 80, "measured_at": WHEN}
        timestamp = datetime.fromisoformat(WHEN)
        row = (7, 120, 80, timestamp, None, timestamp)
        self.assertEqual(self.client.post(path, json={**value, "member_id": 101},
                                          headers=self.headers(102)).status_code, 403)
        self.write.assert_not_called()
        self.w.fetchone.return_value = row
        self.assertEqual(self.client.post(path, json=value, headers=self.headers()).status_code, 201)
        # The fake query returns a row only for the owner bound in the SQL predicate.
        self.r.fetchone.side_effect = lambda: row if self.r.execute.call_args.args[1] == (101, 7) else None
        self.w.fetchone.side_effect = lambda: row if self.w.execute.call_args.args[1][-2:] == (101, 7) else None
        self.assertEqual(self.client.get(path + "/7", headers=self.headers()).json()["systolic_mm_hg"], 120)
        self.assertEqual(self.client.get(path + "/7", headers=self.headers(102)).status_code, 404)
        self.assertEqual(self.client.put(path + "/7", json=value, headers=self.headers(102)).status_code, 404)
        self.assertEqual(self.client.put(path + "/7", json=value, headers=self.headers()).status_code, 200)
        self.assertEqual(self.client.delete(path + "/7", headers=self.headers(102)).status_code, 404)
        self.assertEqual(self.client.delete(path + "/7", headers=self.headers()).status_code, 204)
        self.assertIn("WHERE member_id = %s AND reading_id = %s", self.w.execute.call_args.args[0])

    def test_expiry_stops_all_api_work(self):
        token = jwt.encode({"sub": "101", "iss": JWT_ISSUER, "aud": JWT_AUDIENCE,
                            "exp": datetime.now(timezone.utc) - timedelta(minutes=1)}, KEY,
                           algorithm=JWT_ALGORITHM)
        headers = {"Authorization": "Bearer " + token}
        for route in ("/api/glucose/readings", "/api/blood-pressure/readings", "/api/patient/measurements",
                      "/api/cgm/readings"):
            self.assertEqual(self.client.get(route, headers=headers).status_code, 401)
        self.assertEqual(self.client.post("/api/chat", headers=headers,
                                         json={"messages": [{"role": "user", "content": "기록"}]}).status_code, 401)
        self.assertEqual(self.client.post("/ocr/save", headers=headers, json={}).status_code, 401)
        self.read.assert_not_called()
        self.write.assert_not_called()

    def test_ocr_legacy_header_does_not_select_another_member(self):
        path = "/api/documents/ocr/save"
        with patch("ocr_loader.ocr_router.get_write_connection") as connect, \
                patch("ocr_loader.ocr_router.load_ocr_result", return_value={"status": "synthetic"}) as load:
            self.assertEqual(self.client.post(path, headers={"X-Member-Id": "101"}, json={}).status_code, 401)
            self.assertEqual(self.client.post(path, headers=self.headers() | {"X-Member-Id": "102"},
                                              json={}).status_code, 403)
            self.assertEqual(self.client.post(path, headers=self.headers(), json={"member_id": 102}).status_code, 403)
            connect.assert_not_called()
            self.assertEqual(self.client.post(path, headers=self.headers(102), json={}).status_code, 200)
            load.assert_called_once_with(connect.return_value, 102, {}, dry_run=True)

    def test_history_distinguishes_age_units_and_missing_and_binds_owner(self):
        now = datetime.now(timezone.utc)
        with patch("backend.patient_context.list_records", side_effect=[
            [{"measured_at": now - timedelta(days=8), "glucose_mg_dl": 112}],
            [],
            [{"measured_at": now - timedelta(minutes=5), "systolic_mm_hg": 120, "diastolic_mm_hg": 80}],
        ]) as lookup:
            report = load_measurement_history(102)
        self.assertEqual([(v["status"], v["unit"]) for v in report["series"].values()],
                         [("stale", "mg/dL"), ("missing", "mg/dL"), ("recent", "mmHg")])
        self.assertTrue(all(call.args[1] == 102 and not call.kwargs["include_notes"]
                            for call in lookup.call_args_list))

    def test_summary_route_uses_jwt_owner_and_no_cache(self):
        with patch("backend.routers.measurements.load_summary", return_value={"series": {}}) as load:
            path = "/api/patient/measurements/summary"
            self.assertEqual(self.client.get(path).status_code, 401)
            load.assert_not_called()
            result = self.client.get(path, headers=self.headers(102))
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers["Cache-Control"], "no-store")
        load.assert_called_once_with(102, sources=("manual_glucose", "cgm", "blood_pressure"))
