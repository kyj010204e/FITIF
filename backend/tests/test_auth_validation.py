import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.main import app
from backend.routers.auth import create_access_token


class AuthValidationTests(unittest.TestCase):
    def test_auth_validation_returns_only_safe_detail(self):
        registration = {
            "login_id": "syntheticuser",
            "password": "Synthetic-Only-Password",
            "name": "Synthetic User",
            "sex": "F",
            "birth_year": 2000,
            "privacy_agreed": True,
        }
        cases = (
            (
                "short password",
                "/api/auth/register",
                {"json": {**registration, "password": "synth42"}},
            ),
            (
                "missing login ID",
                "/api/auth/login",
                {"json": {"password": registration["password"]}},
            ),
            (
                "malformed JSON",
                "/api/auth/login",
                {
                    "content": '{"password": "Synthetic-Only-Password",',
                    "headers": {"Content-Type": "application/json"},
                },
            ),
            (
                "invalid login ID format",
                "/api/auth/register",
                {"json": {**registration, "login_id": "INVALID!"}},
            ),
        )

        with (
            patch("backend.routers.auth.get_connection") as read_db,
            patch("backend.routers.auth.get_write_connection") as write_db,
            TestClient(app) as client,
        ):
            for name, path, request in cases:
                with self.subTest(name=name):
                    with self.assertNoLogs("backend.routers.auth", level="DEBUG"):
                        response = client.post(path, **request)
                    self.assertEqual(response.status_code, 422)
                    self.assertEqual(response.json(), {"detail": "입력값을 확인해 주세요."})

            read_db.assert_not_called()
            write_db.assert_not_called()

    def test_non_auth_validation_keeps_default_format(self):
        key = "synthetic-auth-validation-signing-key"
        with (
            patch.dict(os.environ, {"JWT_SECRET_KEY": key}),
            patch("backend.routers.auth.get_connection") as member_db,
            patch("backend.main.get_connection") as read_db,
            TestClient(app) as client,
        ):
            member_db.return_value.cursor.return_value.__enter__.return_value.fetchone.return_value = (901, "synthetic", None)
            response = client.get(
                "/api/cgm/readings", params={"member_id": "invalid"},
                headers={"Authorization": f"Bearer {create_access_token(901, key)}"},
            )

        read_db.assert_not_called()
        self.assertEqual(response.status_code, 422)
        self.assertIsInstance(response.json()["detail"], list)
