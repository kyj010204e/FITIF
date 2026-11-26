"""Regression tests for the in-memory search pipeline using invented app text."""

import hashlib
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from unittest.mock import patch

from medical_rag.ingestion.chunker import SourceRange
from medical_rag.ingestion.pdf_parser import ParsedPdf, PdfPage, PdfSection
from medical_rag.ingestion.review_gate import TextRange, TextReview, UsagePermission
from medical_rag.retrieval.keyword_search import KeywordRetriever
from medical_rag.retrieval.pipeline import ReviewedSearchPipeline


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ReviewedSearchPipelineTests(unittest.TestCase):
    VERSION = "fixture-v1"
    SECTION = ("App", "Settings")

    def setUp(self):
        self.pipeline = ReviewedSearchPipeline()
        self.sync_text = "설정 메뉴에서 Sync 버튼을 누릅니다."
        self.backup_text = "Backup 폴더를 엽니다."
        self.hidden_text = "wallpaper 미리보기를 닫습니다."
        self.prefix = "도움말. "
        self.pages = (
            self.make_page(4, f"{self.prefix}{self.sync_text} {self.hidden_text}"),
            self.make_page(5, self.prefix + self.backup_text),
        )
        self.document = ParsedPdf(
            "synthetic-app-guide",
            "10.0000/synthetic-app-guide",
            self.pages,
            (PdfSection("Settings", self.SECTION, 4),),
        )
        self.permission = UsagePermission(
            document_id=self.document.document_id,
            doi=self.document.doi,
            version=self.VERSION,
            evidence_reference="synthetic-rights-record",
            copyright_cleared=True,
            tdm_cleared=True,
            ml_cleared=True,
        )
        self.reviews = tuple(
            self.make_review(page, approved_text)
            for page, approved_text in zip(self.pages, (self.sync_text, self.backup_text))
        )

    def make_page(self, number, text):
        return PdfPage(
            page_number=number,
            text=text,
            text_length=len("".join(text.split())),
            extraction_failed=False,
            section_paths=(self.SECTION,),
            content_kind="body",
            review_reasons=("reading_order_unverified",),
        )

    def make_review(self, page, approved_text):
        start = len(self.prefix)
        end = start + len(approved_text)
        self.assertEqual(page.text[start:end], approved_text)
        return TextReview(
            document_id=self.document.document_id,
            doi=self.document.doi,
            pdf_page=page.page_number,
            section_path=self.SECTION,
            reviewer_id="synthetic-reviewer",
            reviewed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            source_range=TextRange(start, end),
            source_sha256=digest(approved_text),
            page_text_sha256=digest(page.text),
            approved=True,
            page_reading_order_verified=True,
        )

    def rebuild(self):
        self.pipeline.rebuild(
            self.document, self.reviews, version=self.VERSION, permission=self.permission
        )

    def indexed_chunk(self):
        self.rebuild()
        (hit,) = self.pipeline.search("sync")
        return hit.chunk

    def test_rebuild_succeeds_with_valid_permission_and_reviews(self):
        self.assertIsNone(self.pipeline.rebuild(
            self.document, reversed(self.reviews), version=self.VERSION, permission=self.permission
        ))
        self.assertTrue(self.pipeline.search("sync"))

    def test_search_returns_hits_for_approved_sentences(self):
        chunk = self.indexed_chunk()
        (hit,) = self.pipeline.search("설정 SYNC", top_k=1)
        self.assertIs(hit.chunk, chunk)
        self.assertEqual(chunk.text, f"{self.sync_text}\n\n{self.backup_text}")
        self.assertGreater(hit.score, 0)
        self.assertEqual(self.pipeline.search("Backup")[0].chunk, chunk)

    def test_unreviewed_sentence_is_unsearchable(self):
        chunk = self.indexed_chunk()
        self.assertNotIn(self.hidden_text, chunk.text)
        self.assertEqual(self.pipeline.search("wallpaper"), ())

    def test_rebuild_without_reviews_leaves_search_empty(self):
        self.rebuild()
        self.pipeline.rebuild(self.document, (), version=self.VERSION, permission=self.permission)
        self.assertEqual(self.pipeline.search("sync"), ())

    def test_rebuild_without_permission_leaves_search_empty(self):
        self.rebuild()
        self.pipeline.rebuild(self.document, self.reviews, version=self.VERSION)
        self.assertEqual(self.pipeline.search("sync"), ())

    def test_changed_page_hash_blocks_indexing_even_if_the_slice_is_unchanged(self):
        changed_page = replace(self.pages[0], text=self.pages[0].text.replace("wallpaper", "background"))
        changed_document = replace(self.document, pages=(changed_page, self.pages[1]))
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.pipeline.rebuild(
                changed_document, self.reviews, version=self.VERSION, permission=self.permission
            )
        self.assertEqual(self.pipeline.search("sync"), ())

    def test_changed_slice_is_rejected_even_with_the_current_page_hash(self):
        changed_page = replace(self.pages[0], text=self.pages[0].text.replace("Sync", "Link"))
        changed_document = replace(self.document, pages=(changed_page, self.pages[1]))
        review = replace(self.reviews[0], page_text_sha256=digest(changed_page.text))
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.pipeline.rebuild(
                changed_document, (review, self.reviews[1]), version=self.VERSION,
                permission=self.permission,
            )
        self.assertEqual(self.pipeline.search("Link"), ())
        self.assertEqual(self.pipeline.search("Backup"), ())

    def test_approval_for_returns_exact_chunk_permission_and_span_reviews(self):
        chunk = self.indexed_chunk()
        approval = self.pipeline.approval_for(chunk.chunk_id)
        self.assertIsNotNone(approval)
        self.assertIs(approval.chunk, chunk)
        self.assertEqual(approval.permission, self.permission)
        self.assertEqual(approval.span_reviews, tuple(zip(chunk.source_ranges, self.reviews)))

    def test_unknown_chunk_id_has_no_approval(self):
        self.rebuild()
        self.assertIsNone(self.pipeline.approval_for("unregistered-fixture"))

    def test_search_retains_document_metadata_and_exact_offsets_for_both_pages(self):
        chunk = self.indexed_chunk()
        self.assertEqual(
            (chunk.document_id, chunk.doi, chunk.version, chunk.section_path),
            (self.document.document_id, self.document.doi, self.VERSION, self.SECTION),
        )
        self.assertEqual((chunk.pdf_page_start, chunk.pdf_page_end), (4, 5))
        start = len(self.prefix)
        boundary = len(self.sync_text) + 2
        self.assertEqual(
            chunk.source_ranges,
            (
                SourceRange(4, start, start + len(self.sync_text), 0, len(self.sync_text)),
                SourceRange(5, start, start + len(self.backup_text), boundary,
                            boundary + len(self.backup_text)),
            ),
        )
        self.assertTrue(chunk.matches_source({page.page_number: page.text for page in self.pages}))

    def test_chunk_that_does_not_match_source_is_never_indexed(self):
        original = self.indexed_chunk()
        forged = replace(original, text=original.text.replace("Sync", "Link"))
        with patch("medical_rag.retrieval.pipeline.chunk_text", return_value=(forged,)):
            with self.assertRaisesRegex(ValueError, "cannot be verified against its source"):
                self.rebuild()
        self.assertEqual(self.pipeline.search("Link"), ())
        self.assertEqual(self.pipeline.search("sync"), ())
        self.assertIsNone(self.pipeline.approval_for(original.chunk_id))

    def test_invalidate_removes_existing_search_hits(self):
        self.indexed_chunk()
        self.pipeline.invalidate()
        self.assertEqual(self.pipeline.search("sync"), ())

    def test_invalidate_removes_existing_approval_records(self):
        chunk = self.indexed_chunk()
        self.assertIsNotNone(self.pipeline.approval_for(chunk.chunk_id))
        self.pipeline.invalidate()
        self.assertIsNone(self.pipeline.approval_for(chunk.chunk_id))

    def test_successful_rebuild_replaces_the_search_snapshot(self):
        old = self.indexed_chunk()
        self.pipeline.rebuild(
            self.document, self.reviews[1:], version=self.VERSION, permission=self.permission
        )
        self.assertEqual(self.pipeline.search("sync"), ())
        (hit,) = self.pipeline.search("Backup")
        self.assertEqual(hit.chunk.text, self.backup_text)
        self.assertNotEqual(hit.chunk.chunk_id, old.chunk_id)
        self.assertIsNone(self.pipeline.approval_for(old.chunk_id))

    def test_failed_rebuild_leaves_no_previous_search_results(self):
        self.indexed_chunk()
        unapproved = replace(self.reviews[0], approved=False)
        with self.assertRaises(ValueError):
            self.pipeline.rebuild(
                self.document, (unapproved,), version=self.VERSION, permission=self.permission
            )
        self.assertEqual(self.pipeline.search("sync"), ())
        self.assertEqual(self.pipeline.search("Backup"), ())

    def test_failed_rebuild_leaves_no_previous_approval_record(self):
        old = self.indexed_chunk()
        revoked = replace(self.permission, ml_cleared=False)
        with self.assertRaisesRegex(ValueError, "Document usage permission"):
            self.pipeline.rebuild(
                self.document, self.reviews, version=self.VERSION, permission=revoked
            )
        self.assertIsNone(self.pipeline.approval_for(old.chunk_id))

    def test_unregistered_external_chunks_fail_the_search_approval_check(self):
        old = self.indexed_chunk()
        external = replace(old, chunk_id="external-fixture", text="Outsider sync instructions.")

        def mixed_retriever(chunks, *, is_approved):
            (genuine,) = tuple(chunks)
            self.assertTrue(is_approved(genuine))
            self.assertFalse(is_approved(external))
            self.assertFalse(is_approved(replace(genuine)))
            return KeywordRetriever((genuine, external), is_approved=is_approved)

        with patch("medical_rag.retrieval.pipeline.KeywordRetriever", side_effect=mixed_retriever):
            self.rebuild()

        self.assertEqual(self.pipeline.search("outsider"), ())
        self.assertEqual([hit.chunk for hit in self.pipeline.search("sync")], [old])
        self.assertIsNone(self.pipeline.approval_for(external.chunk_id))

    def test_empty_questions_return_no_hits_in_an_active_snapshot(self):
        self.rebuild()
        for query in ("", " \t\n "):
            with self.subTest(query=query):
                self.assertEqual(self.pipeline.search(query), ())

    def test_rebuilding_from_same_input_reproduces_hits_and_approval(self):
        chunk = self.indexed_chunk()
        hits = self.pipeline.search("설정 sync")
        approval = self.pipeline.approval_for(chunk.chunk_id)
        self.rebuild()
        self.assertEqual(self.pipeline.search("설정 sync"), hits)
        self.assertEqual(self.pipeline.approval_for(chunk.chunk_id), approval)

    def test_external_revocation_requires_explicit_rebuild_or_invalidation(self):
        old = self.indexed_chunk()
        revoked = replace(self.permission, tdm_cleared=False)
        # The new external permission record has not been supplied to the pipeline yet.
        self.assertEqual([hit.chunk for hit in self.pipeline.search("sync")], [old])
        with self.assertRaisesRegex(ValueError, "Document usage permission"):
            self.pipeline.rebuild(
                self.document, self.reviews, version=self.VERSION, permission=revoked
            )
        self.assertEqual(self.pipeline.search("sync"), ())
        self.assertIsNone(self.pipeline.approval_for(old.chunk_id))
