import unittest
from datetime import date, datetime, timezone
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from backend.main import app
from backend.routers import condition, stress
from backend.routers.auth import get_current_member


class CalendarCheckinTests(unittest.TestCase):
    def test_selected_date_and_today_are_separate(self):
        client = TestClient(app)
        selected_date = date(2025, 1, 31)
        clock = datetime(2025, 1, 31, 15, tzinfo=timezone.utc)  # 2월 1일 00:00 KST
        today = date(2025, 2, 1)
        for module in (stress, condition):
            with self.subTest(metric=module.router.prefix):
                path = module.router.prefix
                connection = MagicMock()
                cursor = connection.cursor.return_value.__enter__.return_value

                self.assertEqual(client.put(f"{path}/readings/{selected_date}", json={"score": 3}).status_code, 401)
                with (
                    patch.dict(app.dependency_overrides, {get_current_member: lambda: {"member_id": 7}}),
                    patch.object(module, "get_write_connection", return_value=connection) as connect,
                    patch.object(module, "datetime") as datetime_mock,
                ):
                    datetime_mock.now.side_effect = clock.astimezone
                    for invalid in ("2025-02-30", "2025-02-02"):
                        self.assertEqual(client.put(f"{path}/readings/{invalid}", json={"score": 3}).status_code, 422)
                    connect.assert_not_called()

                    for destination, expected_day in ((f"readings/{selected_date}", selected_date), ("today", today)):
                        cursor.fetchone.return_value = expected_day, 3, clock
                        response = client.put(f"{path}/{destination}", json={"score": 3})
                        self.assertEqual(response.status_code, 200)
                        self.assertEqual(response.json()["recorded_on"], expected_day.isoformat())
                        self.assertEqual(cursor.execute.call_args.args[1], (7, expected_day, 3))
