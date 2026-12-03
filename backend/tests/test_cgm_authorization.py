import os
import socket
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import jwt
from fastapi.testclient import TestClient

from backend.main import app
from backend.routers import auth


class CGMAuthorizationTests(unittest.TestCase):
    MEMBER_A = 901
    MEMBER_B = 902
    TEST_KEY = "synthetic-cgm-authorization-test-key"

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"JWT_SECRET_KEY": self.TEST_KEY}))
        self.auth_db = self.enterContext(patch("backend.routers.auth.get_connection"))
        self.cgm_db = self.enterContext(patch("backend.main.get_connection"))
        self.enterContext(
            patch("psycopg2.connect", side_effect=AssertionError("Real DB connection"))
        )
        self.member_cursor = self.auth_db.return_value.cursor.return_value.__enter__.return_value
        self.member_cursor.fetchone.return_value = (self.MEMBER_A, "synthetic-a", None)
        self.cgm_cursor = self.cgm_db.return_value.cursor.return_value.__enter__.return_value
        self.cgm_cursor.fetchall.return_value = []
        self.client = self.enterContext(TestClient(app))
        # The TestClient portal is running. Deny outbound socket calls during requests.
        for name in ("connect", "connect_ex"):
            self.enterContext(
                patch.object(socket.socket, name, side_effect=AssertionError("Outbound connection"))
            )

    def get_cgm(self, token=None, **params):
        headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
        return self.client.get("/api/cgm/readings", params=params, headers=headers)

    def token_for_a(self):
        return auth.create_access_token(self.MEMBER_A, self.TEST_KEY)

    def assert_unauthorized(self, token=None):
        response = self.get_cgm(token, member_id=self.MEMBER_A)
        self.assertEqual(response.status_code, 401)
        self.cgm_db.assert_not_called()

    def test_missing_token_is_rejected(self):
        self.assert_unauthorized()

    def test_invalid_token_is_rejected(self):
        self.assert_unauthorized("invalid-synthetic-token")

    def test_expired_token_is_rejected(self):
        expired = jwt.encode(
            {
                "sub": str(self.MEMBER_A),
                "iss": "fitif-api",
                "aud": "fitif-web",
                "exp": datetime.now(timezone.utc) - timedelta(minutes=1),
            },
            self.TEST_KEY,
            algorithm="HS256",
        )
        self.assert_unauthorized(expired)

    def test_own_lookup_uses_verified_subject_without_request_member_id(self):
        measured_at = datetime(2026, 1, 2, 12, tzinfo=timezone.utc)
        self.cgm_cursor.fetchall.return_value = [(11, measured_at, 110, "synthetic-a", False)]

        response = self.get_cgm(self.token_for_a())

        self.assertEqual(response.status_code, 200)
        self.member_cursor.execute.assert_called_once()
        self.assertEqual(self.member_cursor.execute.call_args.args[1], (self.MEMBER_A,))
        self.cgm_cursor.execute.assert_called_once()
        self.assertEqual(self.cgm_cursor.execute.call_args.args[1][0], self.MEMBER_A)
        self.assertEqual(response.json()["member_id"], self.MEMBER_A)
        self.assertEqual([row["reading_id"] for row in response.json()["readings"]], [11])

    def test_other_member_is_forbidden(self):
        response = self.get_cgm(self.token_for_a(), member_id=self.MEMBER_B)
        self.assertEqual(response.status_code, 403)

    def test_cross_member_request_does_not_query_cgm_db(self):
        self.get_cgm(self.token_for_a(), member_id=self.MEMBER_B)
        self.cgm_db.assert_not_called()
        self.cgm_cursor.execute.assert_not_called()

    def test_cgm_query_and_response_keep_existing_contract(self):
        start = datetime(2026, 1, 2, tzinfo=timezone.utc)
        end = start + timedelta(days=1)
        latest = start + timedelta(hours=12)
        self.cgm_cursor.fetchall.return_value = [
            (13, latest, 115, "synthetic-a", False),
            (12, latest, 112, "synthetic-a", True),
        ]
        response = self.get_cgm(
            self.token_for_a(),
            member_id=self.MEMBER_A,
            start_at=start.isoformat(),
            end_at=end.isoformat(),
            limit=2,
        )

        self.assertEqual(response.status_code, 200)
        self.cgm_cursor.execute.assert_called_once()
        sql, params = self.cgm_cursor.execute.call_args.args
        self.assertEqual(params, (self.MEMBER_A, start, start, end, end, 2))
        sql = " ".join(sql.split())
        for clause in (
            "WHERE member_id = %s",
            "measured_at >= %s::timestamptz",
            "measured_at < %s::timestamptz",
            "ORDER BY measured_at DESC, reading_id DESC",
            "LIMIT %s",
        ):
            self.assertIn(clause, sql)

        data = response.json()
        self.assertEqual(
            set(data), {"member_id", "start_at", "end_at", "count", "limit", "readings"}
        )
        self.assertEqual((data["member_id"], data["count"], data["limit"]), (self.MEMBER_A, 2, 2))
        self.assertEqual(datetime.fromisoformat(data["start_at"]), start)
        self.assertEqual(datetime.fromisoformat(data["end_at"]), end)
        self.assertEqual([row["reading_id"] for row in data["readings"]], [13, 12])
        for row, glucose, interpolated in zip(data["readings"], (115, 112), (False, True)):
            self.assertEqual(
                set(row), {"reading_id", "measured_at", "glucose_mg_dl", "device", "is_interpolated"}
            )
            self.assertEqual(datetime.fromisoformat(row["measured_at"]), latest)
            self.assertEqual(row["glucose_mg_dl"], glucose)
            self.assertEqual(row["device"], "synthetic-a")
            self.assertIs(row["is_interpolated"], interpolated)
