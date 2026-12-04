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

    def test_only_stated_measurements_become_drafts(self):
        client = TestClient(app)
        with (
            patch.dict(app.dependency_overrides, {get_current_member: lambda: {"member_id": 7}}),
            patch.object(chat_multimodal, "call_ollama", return_value=(
                '{"intent":"extract","extracted":{"glucose_mg_dl":110,'
                '"bp_systolic":140,"bp_diastolic":80}}'
            )),
        ):
            draft = client.post("/api/chat/multimodal/parse",
                                json={"text": "혈당 110 mg/dL 혈압 140 기록해 주세요."}).json()
        self.assertEqual(draft["extracted"]["glucose_mg_dl"], 110)
        self.assertEqual(draft["extracted"]["bp_systolic"], 140)
        self.assertIsNone(draft["extracted"]["bp_diastolic"])
        self.assertEqual(draft["missing_fields"], ["bp_diastolic"])

    def test_medical_and_small_talk_route_to_existing_chat(self):
        client = TestClient(app)
        with (
            patch.dict(app.dependency_overrides, {get_current_member: lambda: {"member_id": 7}}),
            patch.object(chat_multimodal, "analyze_with_llm") as extractor,
            patch("backend.routers.gemma_chat.call_ollama", return_value="반갑습니다.") as model,
        ):
            hello = client.post("/api/chat/multimodal/parse", json={"text": "안녕하세요!"}).json()
            medical = client.post("/api/chat/multimodal/parse",
                                 json={"text": "혈당 120이면 약을 늘려도 되나요?"}).json()
            urgent = client.post("/api/chat/multimodal/parse",
                                json={"text": "합성 " * 900 + "가슴이 아프고 숨이 차요.",
                                      "target_date": (datetime.now(chat_multimodal.KST) + timedelta(days=1))
                                      .date().isoformat()}).json()
        self.assertEqual(hello["assistant_reply"], "반갑습니다.")
        self.assertEqual(medical["evidence_status"], "insufficient_evidence")
        self.assertIn("119", urgent["assistant_reply"])
        extractor.assert_not_called()
        model.assert_called_once()
