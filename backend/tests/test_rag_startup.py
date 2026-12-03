import io
import json
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from backend.chat_knowledge import SourceAttribution
from backend.main import app
from backend.rag_startup import CorpusInputs, approval_digest
from backend.routers.auth import create_access_token
from medical_rag.ingestion.medical_context import ApplicabilityRules, MedicalContext
from medical_rag.ingestion.review_gate import UsageOperation
from medical_rag.retrieval.hybrid_search import EvidenceQuestion
from medical_rag.tests.test_hybrid_search import SyntheticEmbedder, _with_embed
from medical_rag.tests.test_reviewed_corpus import _fixture


class RagStartupTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "active-approvals.json"
        self.secret = "synthetic-startup-auth-key-2026-for-tests"
        self.enterContext(patch.dict(os.environ, {
            "FITIF_RAG_FACTORY": "deployment_fixture:load",
            "FITIF_RAG_APPROVALS_FILE": str(self.path),
            "JWT_SECRET_KEY": self.secret,
            "FITIF_GEMMA_MODEL": "mock-gemma",
            "FITIF_OLLAMA_URL": "http://127.0.0.1:11434",
            "FITIF_ALLOW_MODEL_MEASUREMENTS": "0",
        }))
        self.enterContext(patch("psycopg2.connect", side_effect=AssertionError("No real database")))
        auth = self.enterContext(patch("backend.routers.auth.get_connection"))
        auth.return_value.cursor.return_value.__enter__.return_value.fetchone.return_value = (901, "fixture", None)
        context = self.enterContext(patch("backend.patient_context.get_connection"))
        self.cursor = context.return_value.cursor.return_value.__enter__.return_value
        self.cursor.fetchone.return_value = (1940,)
        self.measurements = self.enterContext(patch(
            "backend.routers.gemma_chat.load_measurement_history", return_value={"synthetic": "record"}
        ))
        self.enterContext(patch("backend.routers.gemma_chat.ensure_model_ready"))
        self.model = self.enterContext(patch("backend.routers.gemma_chat.local_opener.open",
            side_effect=lambda *_a, **_k: io.StringIO('{"message":{"content":"synthetic answer"}}')
        ))
        self.embedder = SyntheticEmbedder()
        self.create_embedder = Mock(return_value=self.embedder)
        self.source = SourceAttribution("Fixture source", "Fixture publisher", "Fixture author",
                                        "https://example.invalid/source", "https://example.invalid/license",
                                        "Synthetic")
        self.document = self.document_fixture("fixture")
        self.factory = Mock()
        self.configure(self.document)
        self.import_module = self.enterContext(patch(
            "backend.rag_startup.import_module", return_value=SimpleNamespace(load=self.factory)
        ))

    def document_fixture(self, name, *, isbn=False):
        document = _with_embed(_fixture(name, isbn=isbn, terms="Sync settings"))
        review, = document.reviews
        grant, = document.permission.ranges
        now = datetime.now(timezone.utc)
        context = MedicalContext(applicability=ApplicabilityRules(frozenset({"settings"}), True, min_age=65))
        return replace(
            document, reviews=(replace(review, medical_context=context),),
            permission=replace(document.permission, valid_from=now - timedelta(days=1),
                               expires_at=now + timedelta(days=1),
                               ranges=(replace(grant, allowed_operations=grant.allowed_operations
                                               | {UsageOperation.CITE_WITH_ATTRIBUTION}),)),
        )

    def configure(self, *documents, source=None):
        source = source if source is not None else self.source
        self.factory.return_value = CorpusInputs(
            documents, self.create_embedder, lambda text: (EvidenceQuestion(text, "settings"),),
            {(doc.parsed.document_id, doc.version, doc.source_file_sha256): source for doc in documents},
        )

    def activate(self, *documents):
        self.path.write_text(json.dumps({
            "active_approvals": [approval_digest(doc, self.source) for doc in documents]
        }), encoding="utf-8")

    def ask(self, client, *, authorized=True, **options):
        headers = {"Authorization": "Bearer " + create_access_token(901, self.secret)} if authorized else {}
        return client.post("/api/chat", headers=headers, json={
            "messages": [{"role": "user", "content": "설정 동기화"}], **options,
        })

    def assert_blocked(self, client):
        response = self.ask(client)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["evidence_status"], "insufficient_evidence")
        self.assertEqual(response.json()["citations"], [])

    def test_startup_wires_approved_document_and_authenticated_patient_tools(self):
        self.activate(self.document)
        with TestClient(app) as client:
            self.assertEqual(self.ask(client, authorized=False).status_code, 401)
            self.model.assert_not_called()
            result = self.ask(client, include_measurements=True).json()
            self.assertEqual(result["evidence_status"], "evidence_found")
            self.assertEqual(result["citations"][0]["ranges"], [{"page": 1, "start": 0, "end": 14}])
            self.assertEqual(result["citations"][0]["source_url"], self.source.source_url)
            self.assertEqual(result["tool_results"][0]["data"], {"synthetic": "record"})
            self.measurements.assert_called_once_with(901, limit=3)
            self.assertEqual(self.cursor.execute.call_args.args[1], (901,))
            request = self.model.call_args.args[0]
            self.assertEqual(request.full_url, "http://127.0.0.1:11434/api/chat")
            body = json.loads(request.data)
            self.assertEqual(body["model"], "mock-gemma")
            self.assertIn("Sync settings.", body["messages"][0]["content"])
            self.assertNotIn("synthetic", body["messages"][0]["content"])
        self.assertIsNone(app.state.chat_knowledge)

    def test_missing_or_malformed_approval_file_never_imports_factory(self):
        for raw in (None, '{"active_approvals":[]}', '{"active_approvals":[],"active_approvals":[]}',
                    '{"active_approvals":["wrong"]}', '{"active_approvals":true}'):
            with self.subTest(raw=raw):
                if raw is not None:
                    self.path.write_text(raw, encoding="utf-8")
                with TestClient(app) as client:
                    self.assert_blocked(client)
        self.import_module.assert_not_called()
        self.model.assert_not_called()

    def test_factory_failure_leaves_non_medical_endpoints_available(self):
        self.activate(self.document)
        self.factory.side_effect = RuntimeError("synthetic factory failure")
        with TestClient(app) as client:
            self.assertEqual(client.get("/health").status_code, 200)
            self.assert_blocked(client)
            result = self.ask(client, include_measurements=True).json()
            self.assertEqual(result["tool_results"][0]["data"], {"synthetic": "record"})
        self.model.assert_not_called()

    def test_attribution_change_and_missing_attribution_are_not_activated(self):
        self.activate(self.document)
        for source in (replace(self.source, source_url="https://example.invalid/substitute"),
                       replace(self.source, license_url="http://example.invalid/license")):
            with self.subTest(source=source):
                self.configure(self.document, source=source)
                with TestClient(app) as client:
                    self.assert_blocked(client)
        self.factory.return_value = replace(self.factory.return_value, attribution={})
        with TestClient(app) as client:
            self.assert_blocked(client)
        self.create_embedder.assert_not_called()
        self.model.assert_not_called()

    def test_undated_expired_and_changed_permissions_do_not_load(self):
        now = datetime.now(timezone.utc)
        original = self.document
        for permission in (replace(original.permission, expires_at=None),
                           replace(original.permission, expires_at=now - timedelta(minutes=1)),
                           replace(original.permission, evidence_reference="changed grant")):
            with self.subTest(permission=permission):
                candidate = replace(original, permission=permission)
                self.configure(candidate)
                self.activate(candidate if permission.evidence_reference == original.permission.evidence_reference else original)
                with TestClient(app) as client:
                    self.assert_blocked(client)
        self.create_embedder.assert_not_called()
        self.model.assert_not_called()

    def test_page_hash_mismatch_and_absent_embed_scope_do_not_send_evidence(self):
        document = self.document
        review, = document.reviews
        grant, = document.permission.ranges
        wrong_review = replace(document, reviews=(replace(review, page_text_sha256="0" * 64),))
        no_embed = replace(document, permission=replace(document.permission, ranges=(
            replace(grant, allowed_operations=grant.allowed_operations - {UsageOperation.EMBED}),
        )))
        for candidate in (wrong_review, no_embed):
            with self.subTest(candidate=candidate):
                self.configure(candidate)
                self.activate(candidate)
                with TestClient(app) as client:
                    self.assert_blocked(client)
        self.assertEqual(self.embedder.passages, [])
        self.model.assert_not_called()

    def test_removing_activation_revokes_one_document_and_keeps_other(self):
        other = self.document_fixture("isbn-fixture", isbn=True)
        self.configure(self.document, other)
        self.activate(self.document, other)
        with TestClient(app) as client:
            self.assertIn("fixture", {c["document_id"] for c in self.ask(client).json()["citations"]})
            self.activate(other)
            citations = self.ask(client).json()["citations"]
            self.assertEqual({c["document_id"] for c in citations}, {"isbn-fixture"})
            self.activate(self.document, other)
            self.assertEqual({c["document_id"] for c in self.ask(client).json()["citations"]}, {"isbn-fixture"})
            self.path.unlink()
            self.model.reset_mock()
            self.assert_blocked(client)
            self.model.assert_not_called()

    def test_revocation_during_model_call_discards_answer_and_citations(self):
        self.activate(self.document)
        def revoke(*args, **kwargs):
            self.activate()
            return io.StringIO('{"message":{"content":"must not escape"}}')
        self.model.side_effect = revoke
        with TestClient(app) as client:
            self.assert_blocked(client)
            self.model.assert_called_once()

    def test_expiry_at_response_time_blocks_evidence(self):
        self.activate(self.document)
        with TestClient(app) as client:
            with patch("medical_rag.ingestion.review_gate._utc_now", return_value=self.document.permission.expires_at):
                self.assert_blocked(client)
            self.model.assert_not_called()

    def test_revocation_at_startup_prevents_embedding(self):
        self.activate(self.document)
        def revoked_embedder():
            self.activate()
            return self.embedder
        self.create_embedder.side_effect = revoked_embedder
        with TestClient(app) as client:
            self.assert_blocked(client)
        self.assertEqual(self.embedder.passages, [])
        self.model.assert_not_called()
