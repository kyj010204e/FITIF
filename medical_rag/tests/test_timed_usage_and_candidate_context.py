import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from medical_rag.ingestion.medical_context import MedicalContext
from medical_rag.retrieval.corpus import ReviewedCorpus
from medical_rag.retrieval.pipeline import ReviewedSearchPipeline
from medical_rag.tests.test_layout_context import _ref, _requires
from medical_rag.tests.test_reviewed_corpus import _fixture


class TimedUsageAndCandidateContextTests(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.end = self.start + timedelta(days=30)
        self.clock = self.enterContext(patch("medical_rag.ingestion.review_gate._utc_now"))
        self.clock.return_value = self.start

    def with_grant(self, document, **dates):
        return replace(document, permission=replace(document.permission, **dates))

    def test_expired_timed_companion_disappears_and_scores_are_rebuilt(self):
        companion = self.with_grant(_fixture("isbn", isbn=True, terms="Companion guide"),
                                    valid_from=self.start, expires_at=self.end)
        dependent = _requires(_fixture("dependent", terms="Dependent guide"), _ref(companion))
        survivor = _fixture("survivor", terms="Independent guide")
        corpus = ReviewedCorpus()
        corpus.rebuild([companion, dependent, survivor])
        self.assertEqual(len(corpus.search("guide")), 3)
        expired_id, = (hit.chunk.chunk_id for hit in corpus.search("Companion"))
        self.clock.return_value = self.end
        self.assertIsNone(corpus.approval_for(expired_id))
        isolated = ReviewedCorpus()
        isolated.rebuild([survivor])
        self.assertEqual(corpus.search("guide"), isolated.search("guide"))

    def test_future_partial_naive_and_expired_grants_never_enter_a_snapshot(self):
        document = _fixture("isbn", isbn=True)
        corpus = ReviewedCorpus()
        for interval in (
            {"valid_from": self.end, "expires_at": self.end + timedelta(days=1)},
            {"valid_from": self.start}, {"expires_at": self.end},
            {"valid_from": self.start.replace(tzinfo=None), "expires_at": self.end},
            {"valid_from": self.start - timedelta(days=1), "expires_at": self.start},
        ):
            with self.subTest(interval=interval):
                corpus.rebuild([self.with_grant(document, **interval)])
                self.assertEqual(corpus.search("routine"), ())

    def test_single_document_does_not_return_approval_after_expiry(self):
        document = self.with_grant(_fixture("isbn", isbn=True),
                                   valid_from=self.start, expires_at=self.end)
        pipeline = ReviewedSearchPipeline()
        pipeline.rebuild(document.parsed, document.reviews, version=document.version,
                         permission=document.permission, source_file_sha256=document.source_file_sha256)
        hit, = pipeline.search("routine")
        self.clock.return_value = self.end
        self.assertIsNone(pipeline.approval_for(hit.chunk.chunk_id))
        self.assertEqual(pipeline.search("routine"), ())
        self.assertEqual(pipeline.approved_chunks(), ())

    def test_six_candidate_context_shapes_survive_in_synthetic_search_results(self):
        contexts = {
            "exercise": MedicalContext(conditions=("Type 2 diabetes",),
                                       treatment=("Gradual activity",), contraindications=("Screen risk",)),
            "monitoring": MedicalContext(conditions=("Type 2 diabetes",),
                                         treatment=("CGM and insulin",), limitations=("Short trials",)),
            "delivery": MedicalContext(treatment=("AID",), limitations=("No hypoglycaemia reduction claim",)),
            "frailty": MedicalContext(age=("Trial-specific age",), conditions=("Frailty",),
                                      comorbidities=("Heart failure subgroup",), limitations=("Limited evidence",)),
            "nutrition": MedicalContext(conditions=("Type 2 diabetes",),
                                         comorbidities=("MASLD or MASH",), limitations=("Individual variation",)),
            "medicine": MedicalContext(conditions=("Type 2 diabetes", "Frailty"),
                                        treatment=("Clinician review",), limitations=("No self-adjustment",)),
        }
        documents = []
        for term, context in contexts.items():
            document = _fixture(term, terms=f"Synthetic {term} evidence")
            review, = document.reviews
            documents.append(replace(document, reviews=(replace(review, medical_context=context),)))
        corpus = ReviewedCorpus()
        corpus.rebuild(documents)
        for term, expected in contexts.items():
            with self.subTest(term=term):
                hit, = corpus.search(term)
                self.assertEqual(hit.medical_context, expected)
                self.assertEqual(hit.chunk.medical_context, expected)
