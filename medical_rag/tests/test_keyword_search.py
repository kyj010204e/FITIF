"""BM25 and approval regression tests using invented app instructions."""

import math
import unittest
from dataclasses import asdict, replace

from medical_rag.ingestion.chunker import Chunk, SourceRange
from medical_rag.retrieval.keyword_search import KeywordRetriever


def app_chunk(chunk_id, text, page=4):
    return Chunk(
        chunk_id=chunk_id,
        document_id="synthetic-app-guide",
        doi="10.0000/synthetic-app-guide",
        version="fixture-v1",
        section_path=("App", chunk_id),
        pdf_page_start=page,
        pdf_page_end=page,
        text=text,
        token_count_estimated=len(text.split()),
        source_ranges=(SourceRange(page, 3, 3 + len(text), 0, len(text)),),
        source_offsets_known=True,
    )


class KeywordSearchTests(unittest.TestCase):
    def setUp(self):
        self.sync = app_chunk("sync", "설정 Sync sync 버튼")
        self.menu = app_chunk("menu", "설정 sync 메뉴 화면", 5)
        self.backup = app_chunk("backup", "Backup opens a folder", 6)
        self.approved = (self.sync, self.menu, self.backup)
        self.retriever = KeywordRetriever(self.approved, is_approved=self.approved.__contains__)

    def test_korean_query_finds_matching_chunks(self):
        self.assertEqual([hit.chunk for hit in self.retriever.search("메뉴")], [self.menu])

    def test_english_query_finds_matching_chunks(self):
        self.assertEqual([hit.chunk for hit in self.retriever.search("backup")], [self.backup])

    def test_mixed_query_can_match_hangul_and_latin_in_the_same_chunk(self):
        hits = self.retriever.search("메뉴 ＳＹＮＣ")
        self.assertEqual([hit.chunk for hit in hits], [self.menu, self.sync])
        self.assertGreater(hits[0].score, hits[1].score)

    def test_english_matching_is_case_insensitive(self):
        lower = self.retriever.search("sync")
        self.assertTrue(lower)
        self.assertEqual(self.retriever.search("SYNC"), lower)
        self.assertEqual(self.retriever.search("SyNc"), lower)

    def test_bm25_scores_rank_repeated_term_higher_when_lengths_match(self):
        first, second = self.retriever.search("sync")
        self.assertEqual((first.chunk, second.chunk), (self.sync, self.menu))
        # The term occurs in two of three documents. All three have equal lengths.
        idf = math.log1p((3 - 2 + 0.5) / (2 + 0.5))
        self.assertAlmostEqual(second.score, idf)
        self.assertAlmostEqual(first.score, idf * 2 * 2.2 / (2 + 1.2))
        self.assertGreater(first.score, second.score)

    def test_score_ties_use_chunk_id_regardless_of_input_order(self):
        for chunks in (self.approved, tuple(reversed(self.approved))):
            with self.subTest(order=[chunk.chunk_id for chunk in chunks]):
                retriever = KeywordRetriever(chunks, is_approved=self.approved.__contains__)
                first, second = retriever.search("설정")
                self.assertEqual(first.score, second.score)
                self.assertEqual([first.chunk.chunk_id, second.chunk.chunk_id], ["menu", "sync"])

    def test_top_k_limits_results_without_changing_rank(self):
        all_hits = self.retriever.search("설정 sync")
        self.assertEqual(len(all_hits), 2)
        self.assertEqual(self.retriever.search("설정 sync", top_k=1), all_hits[:1])
        self.assertEqual(self.retriever.search("설정 sync", top_k=10), all_hits)

    def test_zero_negative_and_invalid_top_k(self):
        for limit in (0, -1):
            with self.subTest(limit=limit):
                self.assertEqual(self.retriever.search("sync", top_k=limit), ())
        for limit in ("1", 1.5, None):
            with self.subTest(limit=limit):
                with self.assertRaises(TypeError):
                    self.retriever.search("sync", top_k=limit)

    def test_empty_or_whitespace_query_produces_no_hits(self):
        for query in ("", " \n\t "):
            with self.subTest(query=query):
                self.assertEqual(self.retriever.search(query), ())

    def test_empty_corpus_produces_no_hits(self):
        self.assertEqual(KeywordRetriever([], is_approved=self.approved.__contains__).search("sync"), ())

    def test_queries_with_no_matching_terms_produce_no_hits(self):
        self.assertEqual(self.retriever.search("새소식 wallpaper"), ())

    def test_duplicate_chunk_ids_do_not_duplicate_hits_or_change_scores(self):
        repeated = KeywordRetriever(
            [self.sync, *self.approved, replace(self.sync)],
            is_approved=self.approved.__contains__,
        )
        self.assertEqual(repeated.search("sync"), self.retriever.search("sync"))

    def test_conflicting_text_for_the_same_chunk_id_excludes_that_id(self):
        conflict = replace(self.sync, text="설정 sync tiles 색상")
        approved = (*self.approved, conflict)
        for chunks in ([self.sync, conflict, self.menu, self.sync], [conflict, self.sync, self.menu]):
            with self.subTest(order=[chunk.text for chunk in chunks]):
                retriever = KeywordRetriever(chunks, is_approved=approved.__contains__)
                self.assertEqual([hit.chunk for hit in retriever.search("sync")], [self.menu])

    def test_hit_retains_document_and_multi_page_source_metadata(self):
        text = "Open tiles.\n\nChoose a color."
        chunk = replace(
            self.sync,
            text=text,
            pdf_page_start=7,
            pdf_page_end=8,
            source_ranges=(SourceRange(7, 3, 14, 0, 11), SourceRange(8, 5, 20, 13, 28)),
        )
        (hit,) = KeywordRetriever([chunk], is_approved=(chunk,).__contains__).search("tiles")
        self.assertEqual(
            (hit.chunk.document_id, hit.chunk.doi, hit.chunk.version, hit.chunk.section_path,
             hit.chunk.pdf_page_start, hit.chunk.pdf_page_end, hit.chunk.source_ranges),
            ("synthetic-app-guide", "10.0000/synthetic-app-guide", "fixture-v1", ("App", "sync"),
             7, 8, chunk.source_ranges),
        )

    def test_missing_approval_callback_indexes_nothing(self):
        self.assertEqual(KeywordRetriever(self.approved).search("sync"), ())

    def test_false_approval_excludes_the_chunk_even_with_source_offsets(self):
        retriever = KeywordRetriever(self.approved, is_approved=(self.menu,).__contains__)
        self.assertEqual([hit.chunk for hit in retriever.search("sync")], [self.menu])

    def test_denied_chunks_do_not_participate_in_bm25_statistics(self):
        denied = app_chunk("denied", "설정 sync " * 50)
        with_denied = KeywordRetriever([*self.approved, denied], is_approved=self.approved.__contains__)
        self.assertEqual(with_denied.search("설정 sync"), self.retriever.search("설정 sync"))

    def test_approval_exceptions_abort_construction_and_invalid_results_are_denied(self):
        for verdict in (None, 1, "yes"):
            with self.subTest(verdict=verdict):
                retriever = KeywordRetriever([self.sync], is_approved=lambda _: verdict)
                self.assertEqual(retriever.search("sync"), ())

        def check_approval(chunk):
            if chunk == self.menu:
                raise RuntimeError("Synthetic approval lookup failed")
            return True

        with self.assertRaisesRegex(RuntimeError, "Synthetic approval lookup failed"):
            KeywordRetriever([self.sync, self.menu], is_approved=check_approval)

    def test_search_returns_the_original_chunk_without_mutating_it(self):
        before = asdict(self.sync)
        (hit,) = KeywordRetriever([self.sync], is_approved=self.approved.__contains__).search("SYNC")
        self.assertIs(hit.chunk, self.sync)
        self.assertEqual(asdict(self.sync), before)

    def test_identical_input_produces_reproducible_rank_and_scores(self):
        expected = self.retriever.search("설정 sync")
        other = KeywordRetriever(self.approved, is_approved=self.approved.__contains__)
        self.assertEqual(len(expected), 2)
        self.assertEqual(self.retriever.search("설정 sync"), expected)
        self.assertEqual(other.search("설정 sync"), expected)
