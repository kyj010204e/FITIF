import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

from medical_rag.evaluation.medical_rag_benchmark import evaluate_medical_cases
from medical_rag.evaluation.medical_rag_cases import (
    APPROVED_LOCATION_SEEDS, MEDICAL_CASES, EvidenceAnchor, MedicalCase,
)
from medical_rag.ingestion.batch_preflight import plan_pdf_batch
from medical_rag.ingestion.document_profiles import load_document_profiles
from medical_rag.ingestion.medical_context import ApplicabilityRules, MedicalContext
from medical_rag.retrieval.applicability import PatientContext
from medical_rag.retrieval.corpus import ReviewedCorpus
from medical_rag.retrieval.hybrid_search import EvidenceQuestion, HybridMedicalSearch
from medical_rag.tests.test_hybrid_search import SyntheticEmbedder, _with_embed
from medical_rag.tests.test_reviewed_corpus import _fixture


class Step09PreparationTests(unittest.TestCase):
    def test_preflight_accounts_for_catalog_without_opening_pdfs(self):
        catalog = Path(__file__).resolve().parents[1] / "sources" / "catalog.json"
        rows = plan_pdf_batch(load_document_profiles(catalog))
        self.assertEqual(len(rows), 23)
        self.assertEqual(sum("trusted_parser_binding" in row.missing_metadata for row in rows), 20)
        self.assertEqual(sum(row.parser_profile is not None for row in rows), 3)

    def test_edition_change_cannot_borrow_trusted_parser_binding(self):
        catalog = Path(__file__).resolve().parents[1] / "sources" / "catalog.json"
        document = next(doc for doc in load_document_profiles(catalog) if doc.parser_profile is not None)
        row, = plan_pdf_batch((replace(document, edition_id="synthetic-other-edition"),))
        self.assertIn("trusted_parser_binding", row.missing_metadata)

    def test_case_inventory_distinguishes_pending_gold_and_covers_all_topics(self):
        self.assertEqual(len(APPROVED_LOCATION_SEEDS), 6)
        self.assertEqual(len({case.case_id for case in MEDICAL_CASES}), len(MEDICAL_CASES))
        self.assertEqual({case.topic for case in MEDICAL_CASES},
                         {"diet", "exercise", "glucose", "blood_pressure", "hypoglycemia", "medication", "older_adult"})
        self.assertTrue(any(case.style == "stt" for case in MEDICAL_CASES))
        self.assertTrue(any(case.style == "compound" for case in MEDICAL_CASES))
        self.assertFalse(any(case.required for case in MEDICAL_CASES if case.expected == "pending_gold"))

    def test_eval_reuses_gated_search_and_checks_real_provenance_on_synthetic_data(self):
        document = _with_embed(_fixture("synthetic", terms="Sync settings"))
        review, = document.reviews
        context = MedicalContext(applicability=ApplicabilityRules(frozenset({"settings"}), True))
        document = replace(document, reviews=(replace(review, medical_context=context),))
        corpus = ReviewedCorpus()
        corpus.rebuild([document])
        search = HybridMedicalSearch(corpus, SyntheticEmbedder(), minimum_similarity=0.82)
        search.rebuild_vectors()
        source = EvidenceAnchor("synthetic", document.source_file_sha256, 1, 0, review.source_range.end)
        questions = (EvidenceQuestion("설정 동기화", "settings"),)
        cases = (
            MedicalCase("yes", "diet", questions, PatientContext(), "source_seed", (frozenset({"ref"}),)),
            MedicalCase("no", "diet", (EvidenceQuestion("설정 동기화", "other"),), PatientContext(), "insufficient_evidence"),
            MedicalCase("pending", "diet", questions, PatientContext(), "pending_gold"),
        )
        report = evaluate_medical_cases(search, corpus.approval_for, cases=cases, anchors={"ref": source})
        self.assertEqual(report["cases"], {"source_seed": 1, "insufficient_evidence": 1, "pending_gold": 1})
        for name in ("source_group_recall_at_5_per_clause", "evidence_sufficiency_accuracy",
                     "audited_source_location_accuracy", "structured_applicability_pass_rate"):
            self.assertEqual(report[name], 1)
        bad = replace(source, page=2)
        failed = evaluate_medical_cases(search, corpus.approval_for, cases=cases[:1], anchors={"ref": bad})
        self.assertEqual(failed["audited_source_location_accuracy"], 0)
        self.assertEqual(failed["source_group_recall_at_5_per_clause"], 0)

    def test_pending_gold_does_not_make_search_request(self):
        search = Mock()
        cases = tuple(case for case in MEDICAL_CASES if case.expected == "pending_gold")
        result = evaluate_medical_cases(search, Mock(), cases=cases)
        search.search_for_patient.assert_not_called()
        self.assertIsNone(result["evidence_sufficiency_accuracy"])
