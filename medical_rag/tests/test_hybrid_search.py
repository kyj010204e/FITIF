import unittest
from dataclasses import replace

from medical_rag.ingestion.review_gate import UsageOperation
from medical_rag.retrieval.corpus import ReviewedCorpus
from medical_rag.retrieval.embeddings import EmbeddingInputError, LocalVectorIndex
from medical_rag.retrieval.evidence_policy import INITIAL_E5_POLICY
from medical_rag.retrieval.hybrid_search import EvidenceSearchPolicy, HybridMedicalSearch, reciprocal_rank_fusion
from medical_rag.tests.test_layout_context import _ref, _requires
from medical_rag.tests.test_reviewed_corpus import _fixture


def _with_embed(document):
    grant, = document.permission.ranges
    return replace(document, permission=replace(document.permission, ranges=(
        replace(grant, allowed_operations=grant.allowed_operations | {UsageOperation.EMBED}),
    )))


class SyntheticEmbedder:
    dimension = 2

    def __init__(self):
        self.passages = []
        self.queries = []

    def embed_passage(self, text):
        self.passages.append(text)
        return (1, 0)

    def embed_query(self, text):
        self.queries.append(text)
        return (1, 0) if text in {"설정 동기화", "sync preferences"} else (0, 1)


class HybridSearchTests(unittest.TestCase):
    def setUp(self):
        self.corpus = ReviewedCorpus()
        self.embedder = SyntheticEmbedder()
        self.hybrid = HybridMedicalSearch(self.corpus, self.embedder, minimum_similarity=0.5)
        self.document = _with_embed(_fixture("app", terms="Sync settings"))

    def test_korean_and_english_dense_search_and_unrelated_query(self):
        self.corpus.rebuild([self.document])
        self.hybrid.rebuild_vectors()
        for query in ("설정 동기화", "sync preferences"):
            with self.subTest(query=query):
                hit, = self.hybrid.search(query)
                self.assertEqual(hit.chunk.text, "Sync settings.")
                self.assertEqual(hit.chunk.source_ranges[0].pdf_page, 1)
        self.assertEqual(self.embedder.queries, ["설정 동기화", "sync preferences"])
        self.assertEqual(self.hybrid.search("spaceship"), ())

    def test_lexical_permission_does_not_allow_embedding_or_caption_indexing(self):
        lexical = _fixture("lexical", terms="Offline menus")
        self.corpus.rebuild([lexical, self.document])
        self.hybrid.rebuild_vectors()
        self.assertEqual(self.embedder.passages, ["Sync settings."])
        self.assertEqual(self.hybrid.search("menus")[0].chunk.document_id, "lexical")
        self.assertEqual(self.hybrid.search("Figure"), ())

    def test_wrong_embed_hash_does_not_disable_lexical_search(self):
        base = _fixture("app", terms="Sync settings")
        grant, = base.permission.ranges
        embed = replace(grant, source_sha256="0" * 64,
                        allowed_operations=frozenset({UsageOperation.EMBED}))
        self.corpus.rebuild([replace(base, permission=replace(base.permission, ranges=(grant, embed)))])
        self.hybrid.rebuild_vectors()
        self.assertEqual(self.embedder.passages, [])
        self.assertEqual(len(self.hybrid.search("settings")), 1)

    def test_context_and_dependency_survive_fusion_and_revocation_blocks_result(self):
        companion = _fixture("companion", isbn=True, terms="Synthetic disclaimer")
        root = _requires(self.document, _ref(companion))
        self.corpus.rebuild([root, companion])
        self.hybrid.rebuild_vectors()
        hit, = self.hybrid.search("설정 동기화")
        self.assertEqual(hit.medical_context.age, ("Synthetic age group",))
        self.assertEqual([chunk.document_id for chunk in hit.related_evidence], ["companion"])
        self.assertEqual(self.embedder.passages, ["Sync settings."])
        self.corpus.invalidate_document("companion")
        self.assertEqual(self.hybrid.search("설정 동기화"), ())

    def test_corpus_rebuild_does_not_reuse_vectors_by_chunk_id(self):
        self.corpus.rebuild([self.document])
        self.hybrid.rebuild_vectors()
        self.corpus.rebuild([self.document])
        self.assertEqual(self.hybrid.search("설정 동기화"), ())
        self.hybrid.rebuild_vectors()
        self.assertEqual(len(self.hybrid.search("설정 동기화")), 1)

    def test_rrf_combines_rankings_and_counts_duplicates_once(self):
        self.assertEqual(reciprocal_rank_fusion(["a", "a", "b"], ["c", "b"]),
                         (("b", 2 / 62), ("a", 1 / 61), ("c", 1 / 61)))

    def test_exact_cosine_threshold_and_invalid_vector_rejection(self):
        index = LocalVectorIndex(2, minimum_similarity=0.5)
        index.replace({"match": (5, 5), "orthogonal": (-1, 1)})
        self.assertAlmostEqual(index.search((2, 2), 2)[0][1], 1)
        self.assertEqual(len(index.search((2, 2), 2)), 1)
        for vector in ((1,), (0, 0), (float("nan"), 1)):
            with self.subTest(vector=vector), self.assertRaises(ValueError):
                index.replace({"invalid": vector})
            self.assertFalse(index)

    def test_weighted_rrf_and_explicit_lexical_only_gate(self):
        sparse = (("lexical", 5.0), ("shared", 4.0), ("weak", 0.2))
        dense = (("shared", 0.82), ("dense", 0.81), ("weak", 0.7))
        self.assertEqual([key for key, _ in INITIAL_E5_POLICY.rank(sparse, dense)], ["shared"])
        policy = EvidenceSearchPolicy("rrf", 0.81, lexical_only_minimum=5.0, vector_weight=2.0)
        self.assertEqual([key for key, _ in policy.rank(sparse, dense)], ["shared", "dense", "lexical"])
        with self.assertRaises(ValueError):
            reciprocal_rank_fusion(("a",), ("b",), weights=(1.0, float("nan")))

    def test_insufficient_clause_withholds_all_evidence(self):
        self.corpus.rebuild([self.document])
        self.hybrid.rebuild_vectors()
        supported = self.hybrid.search_for_generation(
            ("설정 동기화",), policy=INITIAL_E5_POLICY, is_applicable=lambda _, hit: hit.chunk.document_id == "app",
        )
        self.assertEqual(supported.status, "evidence_found")
        self.assertTrue(supported.hits[0].chunk.source_offsets_known)
        for clauses in (("설정 동기화", "lunar map"), ("settings",), ("",), "settings"):
            with self.subTest(clauses=clauses):
                response = self.hybrid.search_for_generation(
                    clauses, policy=INITIAL_E5_POLICY, is_applicable=lambda *_: True,
                )
                self.assertEqual((response.status, response.hits), ("insufficient_evidence", ()))

    def test_applicability_must_be_explicit_even_for_high_scoring_hit(self):
        self.corpus.rebuild([self.document])
        self.hybrid.rebuild_vectors()
        for decision in (False, None, 1, "yes"):
            with self.subTest(decision=decision):
                response = self.hybrid.search_for_generation(
                    ("설정 동기화",), policy=INITIAL_E5_POLICY, is_applicable=lambda *_: decision,
                )
                self.assertEqual((response.status, response.hits), ("insufficient_evidence", ()))

    def test_applicability_receives_context_and_live_dependency_is_rechecked(self):
        companion = _fixture("companion", isbn=True, terms="Synthetic eligibility disclaimer")
        root = _requires(self.document, _ref(companion))
        self.corpus.rebuild([root, companion])
        self.hybrid.rebuild_vectors()

        def revoke_after_check(clause, hit):
            self.assertEqual(clause, "설정 동기화")
            self.assertEqual(hit.medical_context.age, ("Synthetic age group",))
            self.assertEqual(hit.related_evidence[0].document_id, "companion")
            self.corpus.invalidate_document("companion")
            return True

        response = self.hybrid.search_for_generation(
            ("설정 동기화",), policy=INITIAL_E5_POLICY, is_applicable=revoke_after_check,
        )
        self.assertEqual((response.status, response.hits), ("insufficient_evidence", ()))

    def test_rejected_embedding_input_withholds_lexical_fallback(self):
        self.corpus.rebuild([self.document])
        self.hybrid.rebuild_vectors()

        def reject(_):
            raise EmbeddingInputError("Token budget exceeded")

        self.embedder.embed_query = reject
        response = self.hybrid.search_for_generation(
            ("settings",), policy=EvidenceSearchPolicy("rrf", 0.82, lexical_only_minimum=0.01),
            is_applicable=lambda *_: True,
        )
        self.assertEqual((response.status, response.hits), ("insufficient_evidence", ()))

    def test_multiclause_evidence_deduplicates_shared_chunk(self):
        self.corpus.rebuild([self.document])
        self.hybrid.rebuild_vectors()
        response = self.hybrid.search_for_generation(
            ("설정 동기화", "sync preferences"), policy=INITIAL_E5_POLICY, is_applicable=lambda *_: True,
        )
        self.assertEqual(response.status, "evidence_found")
        self.assertEqual(len(response.hits), 1)
