from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from medical_rag.evaluation.applicability_benchmark import scope
from medical_rag.evaluation.step09g_policy_evaluation import POLICIES, calibration_cases, independent_cases
from medical_rag.evaluation.step09h_final_evaluation import band_text, final_cases
from medical_rag.ingestion.medical_context import ContextRequirement, EvidenceRole
from medical_rag.retrieval.applicability import PatientContext
from medical_rag.retrieval.corpus import ReviewedCorpus
from medical_rag.retrieval.hybrid_search import EvidenceQuestion, HybridMedicalSearch
from medical_rag.tests.test_hybrid_search import SyntheticEmbedder, _with_embed
from medical_rag.tests.test_layout_context import _ref, _requires
from medical_rag.tests.test_reviewed_corpus import _fixture


def _contextual(doc, context):
    review, = doc.reviews
    return replace(doc, reviews=(replace(review, medical_context=context),))


class FinalPolicyTests(TestCase):
    def setUp(self):
        self.corpus = ReviewedCorpus()
        self.search = HybridMedicalSearch(self.corpus, SyntheticEmbedder(), minimum_similarity=0)

    def _build(self, *documents):
        self.corpus.rebuild(documents)
        self.search.rebuild_vectors()

    def _request(self, intent, patient=PatientContext(), policy="rank_rrf"):
        with patch.object(self.search._embedder, "embed_query", return_value=(1, 0)):
            return self.search.search_for_patient((EvidenceQuestion("sync", intent),), patient,
                                                  policy=POLICIES[policy])

    def test_supporting_and_limitation_roles_cannot_supply_primary_evidence(self):
        for role in (EvidenceRole.SUPPORTING, EvidenceRole.LIMITATION):
            with self.subTest(role=role):
                doc = _with_embed(_fixture("support", terms="Sync settings"))
                self._build(_contextual(doc, replace(scope("settings"), evidence_role=role)))
                self.assertTrue(self.corpus.search("sync"))
                self.assertEqual(self._request("settings").status, "insufficient_evidence")

    def test_hypo_shape_requires_primary_and_compatible_companion(self):
        intent = "review_request"
        fact = ContextRequirement("comorbidities", "confirmed_condition")
        base_context = scope(intent)
        companion_context = replace(base_context, evidence_role=EvidenceRole.STUDY_RESULT,
                                    applicability=replace(base_context.applicability,
                                                          intents=frozenset({intent, "study_scope"})),
                                    supplemental_intents=frozenset({intent}))
        companion = _fixture("context-source", isbn=True, terms="Sync support")
        companion = _with_embed(_contextual(companion, companion_context))
        root_context = replace(scope(intent, requirements=(fact,)),
                               evidence_role=EvidenceRole.DIRECT_RECOMMENDATION)
        document = _with_embed(_fixture("root-source", terms="Sync settings"))
        root = _contextual(_requires(document, _ref(companion)), root_context)
        self._build(root, companion)
        for policy in ("rrf_074", "rank_rrf"):
            denied = self._request(intent, policy=policy)
            self.assertEqual((denied.status, denied.hits), ("insufficient_evidence", ()))
            self.assertIn("comorbidities.confirmed_condition", denied.missing_fields)
            positive = self._request(intent, PatientContext(facts=(fact,)), policy)
            hit, = positive.hits
            self.assertEqual((hit.chunk.document_id, hit.related_evidence[0].document_id),
                             ("root-source", "context-source"))
        self.corpus.invalidate_document("root-source")
        self.assertEqual(self._request(intent, PatientContext(facts=(fact,))).hits, ())
        self.assertEqual(self._request("study_scope").status, "evidence_found")

    def test_methodology_answers_methods_without_qualifying_for_recommendation(self):
        doc = _with_embed(_fixture("methods", terms="Sync methods"))
        self._build(_contextual(doc, replace(scope("methods"), evidence_role=EvidenceRole.METHODOLOGY)))
        self.assertEqual(self._request("methods").status, "evidence_found")
        self.assertEqual(self._request("recommendation").status, "insufficient_evidence")

    def test_band_separates_title_footnote_and_other_column(self):
        fragments = [(57, 100, "footnote"), (57, 630, "second"), (310, 640, "right"),
                     (57, 640, "first "), (57, 640, "first continuation "), (57, 720, "title")]
        self.assertEqual(band_text(fragments, 625, 650), "first first continuation second")

    def test_final_cases_are_frozen_separately_from_previous_cohorts(self):
        previous = {q.text for case in calibration_cases() + independent_cases() for q in case.questions}
        new = final_cases()
        self.assertEqual(len(new), 10)
        self.assertFalse(previous & {q.text for case in new for q in case.questions})
