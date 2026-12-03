"""Exercise date selection and explicit confirmation without a model or patient DB."""

from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.main import app
from backend.routers import chat_multimodal
from backend.routers.auth import get_current_member


class MultimodalChatTests(unittest.TestCase):
    def test_prepare_validates_selected_date_and_only_issues_a_proposal(self):
        date = (datetime.now(chat_multimodal.KST) - timedelta(days=1)).date().isoformat()
        payload = {"record_date": date, "measured_at": date + "T08:20:00+09:00",
                   "bp_systolic": 118, "bp_diastolic": 72}
        client = TestClient(app)
        prepare = "/api/chat/multimodal/prepare"
        self.assertEqual(client.post(prepare, json=payload).status_code, 401)
        with (
            patch.dict(app.dependency_overrides, {get_current_member: lambda: {"member_id": 7}}),
            patch("backend.measurement_tools.get_jwt_secret", return_value="synthetic-test-secret" * 3),
            patch("backend.measurement_tools.confirm_record", return_value={"reading_id": 1, "replayed": False}) as store,
        ):
            self.assertEqual(client.post(prepare, json=payload | {"measured_at": date + "T02:00:00+09:30"}).status_code, 200)
            self.assertEqual(client.post(prepare, json=payload | {"measured_at": date + "T00:00:00+10:00"}).status_code, 422)
            self.assertEqual(client.post(prepare, json=payload | {"bp_diastolic": None}).status_code, 422)
            self.assertEqual(client.post(prepare, json=payload | {"bp_diastolic": 120}).status_code, 422)
            result = client.post(prepare, json=payload).json()["proposals"][0]
            store.assert_not_called()
            with patch.dict(app.dependency_overrides, {get_current_member: lambda: {"member_id": 8}}):
                self.assertEqual(client.post("/api/chat/measurements/confirm", json={
                    "confirmed": True, "token": result["token"], "proposal": result["proposal"],
                }).status_code, 403)
            store.assert_not_called()
            self.assertEqual(client.post("/api/chat/measurements/confirm", json={
                "confirmed": True, "token": result["token"], "proposal": result["proposal"],
            }).status_code, 200)
            self.assertEqual(store.call_args.args[1], 7)
            self.assertEqual(store.call_args.args[2]["measured_at"], datetime.fromisoformat(
                payload["measured_at"]).astimezone(timezone.utc))

    def test_parse_passes_ocr_as_text_without_writing(self):
        client = TestClient(app)
        with (
            patch.dict(app.dependency_overrides, {get_current_member: lambda: {"member_id": 7}}),
            patch.object(chat_multimodal, "analyze_with_llm", return_value={
                "intent": "commit_pending", "assistant_reply": "", "missing_fields": [],
                "extracted": chat_multimodal.ExtractedDraft().model_dump(),
            }) as analyze,
            patch("backend.measurement_tools.confirm_record") as store,
        ):
            response = client.post("/api/chat/multimodal/parse", json={
                "text": "합성 질문", "ocr_text": "합성 OCR", "source_channel": "image_ocr",
            })
            self.assertEqual(response.status_code, 200)
            self.assertIn("합성 OCR", analyze.call_args.args[0])
            store.assert_not_called()
