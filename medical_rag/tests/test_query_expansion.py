import unittest
from dataclasses import replace

from medical_rag.ingestion.medical_context import MedicalContext
from medical_rag.retrieval.corpus import ReviewedCorpus
from medical_rag.retrieval.query_expansion import KoreanMedicalSearch, expand_korean_query
from medical_rag.tests.test_layout_context import _ref, _requires
from medical_rag.tests.test_reviewed_corpus import _fixture


class KoreanMedicalSearchTests(unittest.TestCase):
    def test_longest_phrase_handles_particles_and_deduplicates_terms(self):
        plan = expand_korean_query("연속 혈당 측정은? 연속혈당측정도")
        self.assertEqual(plan.expansions, ("CGM", "continuous glucose monitoring"))
        self.assertTrue(plan.lexical_query.startswith(plan.original))

    def test_english_and_unmapped_korean_are_preserved(self):
        for query in ("Mediterranean diet", "우주선", "저혈당가나다"):
            with self.subTest(query=query):
                self.assertEqual(expand_korean_query(query).lexical_query, query)

    def test_mixed_queries_preserve_original_english_tokens(self):
        plan = expand_korean_query("diabetes 지중해 식단과 금연")
        self.assertEqual(plan.expansions, ("mediterranean", "smoking"))
        self.assertIn("diabetes", plan.lexical_query)

    def test_local_korean_query_returns_same_authorized_hit_as_english(self):
        corpus = ReviewedCorpus()
        document = _fixture("diet", terms="Mediterranean evidence")
        corpus.rebuild([document])
        search = KoreanMedicalSearch(corpus)
        self.assertFalse(corpus.search("지중해 식단"))
        self.assertEqual(search.search("지중해 식단"), corpus.search("Mediterranean"))
        self.assertEqual(search.search("우주선"), ())
        self.assertEqual(search.search("지중해 식단", top_k=0), ())

    def test_expansion_preserves_applicability_and_required_evidence(self):
        target = _fixture("support", terms="Synthetic companion", isbn=True)
        root = _requires(_fixture("diet", terms="Mediterranean evidence"), _ref(target))
        review, = root.reviews
        root = replace(root, reviews=(replace(
            review, medical_context=MedicalContext(conditions=("Synthetic condition",)),
        ),))
        corpus = ReviewedCorpus()
        search = KoreanMedicalSearch(corpus)
        corpus.rebuild([root])
        self.assertEqual(search.search("지중해 식단"), ())
        corpus.rebuild([root, target])
        hit, = search.search("지중해 식단", top_k=1)
        self.assertEqual(hit.medical_context.conditions, ("Synthetic condition",))
        self.assertEqual([chunk.document_id for chunk in hit.related_evidence], ["support"])
        corpus.invalidate_document("support")
        self.assertEqual(search.search("지중해 식단"), ())
