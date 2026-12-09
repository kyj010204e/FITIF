"""Scope guard checks without a live database, model, or web server."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from fastapi import Response

from backend.chat_knowledge import ChatKnowledge, SourceAttribution
from backend.routers.gemma_chat import ChatInput, chat
from medical_rag.retrieval.applicability import PatientContext
from medical_rag.retrieval.hybrid_search import EvidenceQuestion, GenerationEvidence


class CommunityScopeTests(unittest.TestCase):
    def ask(self, *, approved):
        question = EvidenceQuestion("older adult community activity support", "older_adult_community_activity_support")
        knowledge = Mock(spec=ChatKnowledge)
        knowledge.plan_questions = Mock(return_value=(question,))
        knowledge.search_for_patient.return_value = GenerationEvidence("evidence_found")
        chunk = SimpleNamespace(
            document_id="synthetic", version="1", doi=None, isbn_edition=None,
            source_ranges=(SimpleNamespace(pdf_page=19, start=5, end=20),),
        )
        source = SourceAttribution(
            "Synthetic source", "Synthetic publisher", "Synthetic author", "https://example.invalid/source",
            "https://example.invalid/license", "Synthetic",
        )
        knowledge.evidence_for_prompt.return_value = ((chunk, source),) if approved else ()
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(chat_knowledge=knowledge)))
        payload = ChatInput(messages=[{"role": "user", "content": "근처 어르신 운동 프로그램에 연결해 주세요."}])
        with patch("backend.routers.gemma_chat.load_patient_context", return_value=PatientContext(age=73)), \
             patch("backend.routers.gemma_chat.generate_answer") as model:
            result = chat(payload, request, Response(), {"member_id": 901})
        model.assert_not_called()
        return result

    def test_approved_citation_without_referral_claim(self):
        result = self.ask(approved=True)
        self.assertEqual(result["evidence_status"], "evidence_found")
        self.assertEqual(result["citations"][0]["ranges"][0]["page"], 19)
        self.assertIn("개별 기관을 찾아주거나 연결·예약을 진행할 수 없어요", result["answer"])

    def test_missing_citation_stays_insufficient(self):
        result = self.ask(approved=False)
        self.assertEqual((result["evidence_status"], result["citations"]), ("insufficient_evidence", []))
