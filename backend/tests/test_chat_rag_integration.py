import io
import json
import os
import socket
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.chat_knowledge import ChatKnowledge, SourceAttribution
from backend.main import app
from backend.routers.auth import create_access_token
from llm_app import glucose_api, main as legacy_chat
from medical_rag.ingestion.medical_context import ApplicabilityRules, MedicalContext
from medical_rag.ingestion.review_gate import UsageOperation
from medical_rag.retrieval.hybrid_search import EvidenceQuestion
from medical_rag.tests.test_hybrid_search import SyntheticEmbedder, _with_embed
from medical_rag.tests.test_reviewed_corpus import _fixture


class ChatRagIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.key = "synthetic-auth-signing-key-chat-tests"
        self.enterContext(patch.dict(os.environ, {"JWT_SECRET_KEY": self.key, "FITIF_GEMMA_MODEL": "synthetic-model"}))
        self.enterContext(patch("psycopg2.connect", side_effect=AssertionError("Unexpected real DB connection")))
        auth_db = self.enterContext(patch("backend.routers.auth.get_connection"))
        auth_db.return_value.cursor.return_value.__enter__.return_value.fetchone.return_value = (901, "synthetic", None)
        self.context_db = self.enterContext(patch("backend.patient_context.get_connection"))
        self.cursor = self.context_db.return_value.cursor.return_value.__enter__.return_value
        self.cursor.fetchone.return_value = (1940,)
        self.model = self.enterContext(patch("backend.routers.gemma_chat.local_opener.open"))
        self.model.side_effect = lambda *_args, **_kw: io.StringIO('{"message":{"content":"합성 응답"}}')
        old = getattr(app.state, "chat_knowledge", None)
        self.addCleanup(setattr, app.state, "chat_knowledge", old)
        app.state.chat_knowledge = None
        self.client = self.enterContext(TestClient(app))
        self.legacy_client = self.enterContext(TestClient(legacy_chat.app))
        self.enterContext(patch.object(socket.socket, "connect", side_effect=AssertionError("Unexpected network")))

    def install(self, *, min_age=65, allow_cite=True, valid_from=None, expires_at=None):
        document = _with_embed(_fixture("synthetic", terms="Sync settings"))
        review, = document.reviews
        grant, = document.permission.ranges
        if allow_cite:
            grant = replace(grant, allowed_operations=grant.allowed_operations | {UsageOperation.CITE_WITH_ATTRIBUTION})
        context = MedicalContext(applicability=ApplicabilityRules(frozenset({"settings"}), True, min_age=min_age))
        document = replace(
            document, reviews=(replace(review, medical_context=context),),
            permission=replace(document.permission, ranges=(grant,), valid_from=valid_from, expires_at=expires_at),
        )
        source = SourceAttribution("Synthetic source", "Synthetic publisher", "Synthetic author", "https://example.invalid/source",
                                   "https://example.invalid/license", "Synthetic")
        app.state.chat_knowledge = ChatKnowledge(
            (document,), SyntheticEmbedder(), lambda text: (EvidenceQuestion(text, "settings"),),
            {(document.parsed.document_id, document.version, document.source_file_sha256): source},
        )

    def request(self, *, authorized=True, **fields):
        headers = {"Authorization": "Bearer " + create_access_token(901, self.key)} if authorized else {}
        payload = {"messages": [{"role": "user", "content": "설정 동기화"}], **fields}
        return self.client.post("/api/chat", json=payload, headers=headers)

    def test_authentication_and_request_member_override_are_rejected(self):
        self.install()
        self.assertEqual(self.request(authorized=False).status_code, 401)
        self.assertEqual(self.request(member_id=902).status_code, 422)
        self.context_db.assert_not_called()
        self.model.assert_not_called()

    def test_verified_member_context_and_source_bound_model_request(self):
        self.install()
        response = self.request()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        result = response.json()
        self.assertEqual((result["answer"], result["evidence_status"]), ("합성 응답", "evidence_found"))
        self.assertEqual(result["citations"][0]["ranges"][0]["page"], 1)
        self.cursor.execute.assert_called_once()
        self.assertEqual(self.cursor.execute.call_args.args[1], (901,))
        upstream = self.model.call_args.args[0]
        self.assertFalse(upstream.has_header("Authorization"))
        prompt = json.loads(upstream.data)["messages"][0]["content"]
        self.assertIn("Sync settings.", prompt)
        self.assertNotIn("1940", prompt)
        self.assertNotIn("901", prompt)

    def test_absent_or_mismatching_patient_conditions_do_not_call_model(self):
        self.install(min_age=100)
        result = self.request().json()
        self.assertEqual((result["evidence_status"], result["citations"]), ("insufficient_evidence", []))
        self.assertEqual(result["missing_fields"], [])
        self.cursor.fetchone.return_value = (None,)
        result = self.request().json()
        self.assertEqual(result["missing_fields"], ["age"])
        self.model.assert_not_called()

    def test_no_cite_grant_or_unconfigured_corpus_does_not_reach_model(self):
        self.assertEqual(self.request().json()["evidence_status"], "insufficient_evidence")
        self.context_db.assert_not_called()
        self.install(allow_cite=False)
        self.assertEqual(self.request().json()["evidence_status"], "insufficient_evidence")
        self.model.assert_not_called()

    def test_legacy_chat_rejects_different_member_before_model(self):
        with patch("llm_app.main.call_ollama") as model:
            legacy = self.legacy_client.post(
                "/chat", json={"member_id": 902, "message": "기록 확인"},
                headers={"Authorization": "Bearer " + create_access_token(901, self.key)},
            )
            self.assertEqual(legacy.status_code, 403)
            model.assert_not_called()

    def test_expiry_before_or_during_model_call_withholds_answer(self):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        end = start + timedelta(days=1)
        with patch("medical_rag.ingestion.review_gate._utc_now", return_value=start) as clock:
            self.install(valid_from=start, expires_at=end)
            clock.return_value = end
            self.assertEqual(self.request().json()["evidence_status"], "insufficient_evidence")
            self.model.assert_not_called()
            clock.return_value = start
            self.install(valid_from=start, expires_at=end)

            def expire(*_args, **_kwargs):
                clock.return_value = end
                return io.StringIO('{"message":{"content":"unpublishable"}}')

            self.model.side_effect = expire
            self.assertEqual(self.request().json()["evidence_status"], "insufficient_evidence")
            self.model.assert_called_once()


class CGMClientTests(unittest.TestCase):
    def test_forward_bearer_without_request_id_and_reject_wrong_response_owner(self):
        with patch("llm_app.glucose_api.local_opener.open",
                   return_value=io.StringIO('{"member_id":902,"readings":[]}')) as upstream:
            with self.assertRaisesRegex(RuntimeError, "일치하지 않습니다"):
                glucose_api.fetch_glucose_from_api(901, bearer_token="synthetic")
            request = upstream.call_args.args[0]
            self.assertEqual(request.get_header("Authorization"), "Bearer synthetic")
            self.assertTrue(request.full_url.endswith("/api/cgm/readings?limit=3"))
