import os
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from medical_rag.evaluation.applicability_benchmark import fact, previous_false_returns, scope, wrong_context_cases
from medical_rag.ingestion.medical_context import MedicalContext
from medical_rag.retrieval.applicability import PatientContext, assess_applicability
from medical_rag.retrieval.corpus import ReviewedCorpus
from medical_rag.retrieval.e5_embedder import E5SmallEmbedder
from medical_rag.retrieval.evidence_policy import INITIAL_E5_POLICY
from medical_rag.retrieval.hybrid_search import EvidenceQuestion, HybridMedicalSearch
from medical_rag.tests.test_hybrid_search import SyntheticEmbedder, _with_embed
from medical_rag.tests.test_layout_context import _ref, _requires
from medical_rag.tests.test_reviewed_corpus import _fixture


class ApplicabilityTests(unittest.TestCase):
    def test_inclusive_age_and_diabetes_type(self):
        rules = scope("example", min_age=65, max_age=75, diabetes_types=frozenset({"type_2"}))
        for age, kind, expected in ((65, "type_2", "applicable"), (75, "type_2", "applicable"),
                                    (76, "type_2", "incompatible"), (65, "type_1", "incompatible")):
            with self.subTest(age=age, kind=kind):
                self.assertEqual(assess_applicability(PatientContext(age, kind), rules, "example").status, expected)
        decision = assess_applicability(PatientContext(), rules, "example")
        self.assertEqual((decision.status, decision.missing), ("unknown", ("age", "diabetes_type")))

    def test_all_domains_require_explicit_matching_facts(self):
        for domain in ("comorbidities", "treatment", "contraindications", "study_population", "limitations"):
            with self.subTest(domain=domain):
                required = fact(domain, "example", domain != "contraindications")
                evidence = scope("example", requirements=(required,))
                missing = assess_applicability(PatientContext(), evidence, "example")
                self.assertEqual((missing.status, missing.missing), ("unknown", (domain + ".example",)))
                self.assertEqual(assess_applicability(
                    PatientContext(facts=(required,)), evidence, "example",
                ).status, "applicable")
                self.assertEqual(assess_applicability(
                    PatientContext(facts=(replace(required, present=not required.present),)), evidence, "example",
                ).status, "incompatible")

    def test_unverified_text_and_conflicting_rules_or_facts_default_to_unknown(self):
        condition = fact("treatment", "plan")
        conflict = replace(condition, present=False)
        verified = scope("example", requirements=(condition,))
        for evidence in (
            MedicalContext(limitations=("Free text alone",)),
            replace(verified, applicability=replace(verified.applicability, coverage_verified=False)),
            scope("example", requirements=(condition, conflict)),
            scope("example", min_age=70, max_age=60),
        ):
            with self.subTest(evidence=evidence):
                self.assertEqual(assess_applicability(PatientContext(), evidence, "example").status, "unknown")
        decision = assess_applicability(PatientContext(facts=(condition, conflict)), verified, "example")
        self.assertEqual((decision.status, decision.reason), ("unknown", "conflicting_patient_facts"))
        self.assertEqual(assess_applicability(PatientContext(age=True), verified, "example").status, "unknown")
        self.assertEqual(assess_applicability(PatientContext(), verified, None).missing, ("intent",))


class PatientSearchTests(unittest.TestCase):
    def setUp(self):
        self.corpus = ReviewedCorpus()
        self.search = HybridMedicalSearch(self.corpus, SyntheticEmbedder(), minimum_similarity=0.82)
        self.document = _with_embed(_fixture("synthetic", terms="Sync settings"))

    def _set_context(self, document, context):
        review, = document.reviews
        return replace(document, reviews=(replace(review, medical_context=context),))

    def _index(self, *documents):
        self.corpus.rebuild(documents)
        self.search.rebuild_vectors()

    def _query(self, patient, *intents):
        phrases = ("설정 동기화", "sync preferences")
        questions = tuple(EvidenceQuestion(text, intent) for text, intent in zip(phrases, intents))
        return self.search.search_for_patient(questions, patient, policy=INITIAL_E5_POLICY)

    def test_compound_requires_applicable_evidence_for_every_clause_and_keeps_sources(self):
        self._index(self._set_context(self.document, scope("settings", min_age=65)))
        valid = self._query(PatientContext(70), "settings", "settings")
        self.assertEqual(valid.status, "evidence_found")
        hit, = valid.hits
        self.assertTrue(hit.chunk.source_offsets_known)
        self.assertEqual(hit.medical_context.applicability.min_age, 65)
        unsupported = self._query(PatientContext(70), "settings", "unrelated")
        self.assertEqual((unsupported.status, unsupported.hits), ("insufficient_evidence", ()))
        missing = self._query(PatientContext(), "settings")
        self.assertEqual((missing.status, missing.hits, missing.missing_fields),
                         ("insufficient_evidence", (), ("age",)))

    def test_required_companion_scope_and_exclusive_permission_expiry(self):
        start = datetime(2026, 11, 1, tzinfo=timezone.utc)
        end = start + timedelta(days=1)
        companion = _fixture("companion", isbn=True, terms="Synthetic companion")
        companion = replace(companion, permission=replace(companion.permission, valid_from=start, expires_at=end))
        companion = self._set_context(companion, scope("settings", min_age=65))
        root = self._set_context(_requires(self.document, _ref(companion)), scope("settings"))
        with patch("medical_rag.ingestion.review_gate._utc_now", return_value=start) as now:
            self._index(root, companion)
            self.assertEqual(self._query(PatientContext(63), "settings").hits, ())
            supported = self._query(PatientContext(70), "settings")
            self.assertEqual(supported.hits[0].related_evidence[0].document_id, "companion")
            now.return_value = end
            expired = self._query(PatientContext(70), "settings")
            self.assertEqual((expired.status, expired.hits), ("insufficient_evidence", ()))

    def test_six_prior_wrong_context_queries_with_synthetic_ranked_candidates(self):
        previous_scopes = ("adult_walking_enrollment", "exhibit_information", "meal_booking",
                           "adult_walking_enrollment", "exhibit_information", "device_return")
        for (query, requested), reviewed in zip(wrong_context_cases(), previous_scopes, strict=True):
            with self.subTest(query=query):
                self._index(self._set_context(self.document, scope(reviewed)))
                with patch.object(self.search._embedder, "embed_query", return_value=(1, 0)):
                    self.assertTrue(self.search.search(query))
                    result = self.search.search_for_patient(
                        (EvidenceQuestion(query, requested),), PatientContext(), policy=INITIAL_E5_POLICY,
                    )
                self.assertEqual((result.status, result.hits), ("insufficient_evidence", ()))

    @unittest.skipUnless(os.environ.get("FITIF_APPROVED_E5_TEST_DIR"), "Requires an approved local E5 snapshot")
    def test_six_prior_wrong_context_queries_with_actual_e5(self):
        with (
            patch("socket.socket.connect", side_effect=AssertionError("Unexpected network connection")),
            patch("socket.getaddrinfo", side_effect=AssertionError("Unexpected DNS lookup")),
        ):
            model = E5SmallEmbedder(Path(os.environ["FITIF_APPROVED_E5_TEST_DIR"]))
            self.assertEqual(previous_false_returns(model), [(True, False)] * 6)
