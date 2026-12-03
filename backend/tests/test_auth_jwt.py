import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import jwt
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from backend.routers import auth


class AuthJWTTests(unittest.TestCase):
    MEMBER_ID = 271
    TEST_KEY = "synthetic-jwt-regression-test-key-only"
    OTHER_KEY = "different-synthetic-jwt-regression-key"

    def setUp(self):
        self.env = self.enterContext(
            patch.dict(os.environ, {"JWT_SECRET_KEY": self.TEST_KEY})
        )
        self.connect = self.enterContext(patch.object(auth, "get_connection"))
        self.connection = self.connect.return_value
        self.cursor = self.connection.cursor.return_value.__enter__.return_value
        self.cursor.fetchone.return_value = (self.MEMBER_ID, "syntheticuser", None)

    def make_claims(self):
        now = datetime.now(timezone.utc)
        return {
            "sub": str(self.MEMBER_ID),
            "iss": "fitif-api",
            "aud": "fitif-web",
            "iat": now,
            "exp": now + timedelta(minutes=30),
        }

    def validate(self, token):
        credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
        return auth.get_current_member(credentials)

    def assert_token_rejected(self, token):
        with self.assertRaises(HTTPException) as raised:
            self.validate(token)
        self.assertEqual(raised.exception.status_code, 401)
        self.assertEqual(raised.exception.headers, {"WWW-Authenticate": "Bearer"})
        self.connect.assert_not_called()

    def test_issued_token_has_valid_signature_and_required_claims(self):
        token = auth.create_access_token(self.MEMBER_ID, self.TEST_KEY)
        claims = jwt.decode(
            token,
            self.TEST_KEY,
            algorithms=["HS256"],
            issuer="fitif-api",
            audience="fitif-web",
            options={"require": ["sub", "exp", "iat", "iss", "aud"]},
        )
        self.assertEqual(claims["sub"], str(self.MEMBER_ID))
        self.assertEqual(claims["exp"] - claims["iat"], 30 * 60)
        self.assertEqual(self.validate(token)["member_id"], self.MEMBER_ID)
        self.connect.assert_called_once_with()

    def test_expired_token_is_rejected(self):
        claims = self.make_claims()
        claims["exp"] = claims["iat"] - timedelta(minutes=1)
        self.assert_token_rejected(jwt.encode(claims, self.TEST_KEY, algorithm="HS256"))

    def test_token_with_wrong_signature_is_rejected(self):
        token = jwt.encode(self.make_claims(), self.OTHER_KEY, algorithm="HS256")
        self.assert_token_rejected(token)

    def test_token_with_wrong_issuer_is_rejected(self):
        claims = {**self.make_claims(), "iss": "synthetic-other-issuer"}
        self.assert_token_rejected(jwt.encode(claims, self.TEST_KEY, algorithm="HS256"))

    def test_token_with_wrong_audience_is_rejected(self):
        claims = {**self.make_claims(), "aud": "synthetic-other-audience"}
        self.assert_token_rejected(jwt.encode(claims, self.TEST_KEY, algorithm="HS256"))

    def test_missing_required_claim_is_rejected(self):
        for field in ("exp", "sub"):
            with self.subTest(field=field):
                claims = self.make_claims()
                del claims[field]
                token = jwt.encode(claims, self.TEST_KEY, algorithm="HS256")
                self.assert_token_rejected(token)

    def test_missing_or_invalid_secret_fails_safely(self):
        token = auth.create_access_token(self.MEMBER_ID, self.TEST_KEY)
        for label, key in (
            ("unset", None),
            ("empty", ""),
            ("whitespace", " " * 32),
            ("short", "short-test-key"),
        ):
            with self.subTest(setting=label):
                if key is None:
                    self.env.pop("JWT_SECRET_KEY", None)
                else:
                    self.env["JWT_SECRET_KEY"] = key
                with self.assertRaises(HTTPException) as raised:
                    self.validate(token)
                self.assertEqual(raised.exception.status_code, 503)
                self.assertEqual(raised.exception.detail, "Authentication temporarily unavailable")
                self.connect.assert_not_called()

    def test_member_lookup_uses_verified_subject_instead_of_member_id_claim(self):
        claims = {**self.make_claims(), "member_id": self.MEMBER_ID + 1}
        token = jwt.encode(claims, self.TEST_KEY, algorithm="HS256")

        member = self.validate(token)

        self.cursor.execute.assert_called_once()
        sql, params = self.cursor.execute.call_args.args
        self.assertIn("WHERE member_id = %s", sql)
        self.assertEqual(params, (self.MEMBER_ID,))
        self.assertEqual(member["member_id"], self.MEMBER_ID)
