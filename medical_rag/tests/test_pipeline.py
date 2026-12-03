"""Regression tests for the in-memory search pipeline using invented app text."""

import hashlib
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from medical_rag.ingestion.chunker import SourceRange, chunk_text
from medical_rag.ingestion.pdf_parser import ParsedPdf, PdfPage, PdfSection
from medical_rag.ingestion.review_gate import (
    ScopedUsagePermission, TextRange, TextReview, UsageOperation, UsagePermission, UsageRange,
)
from medical_rag.ingestion.source_intake import intake_pdf
from medical_rag.retrieval.keyword_search import KeywordRetriever
from medical_rag.retrieval.pipeline import ReviewedSearchPipeline
from medical_rag.tests.test_source_intake import synthetic_extraction_approval, synthetic_pdf


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ReviewedSearchPipelineTests(unittest.TestCase):
    VERSION = "fixture-v1"
    SECTION = ("App", "Settings")
    SOURCE_HASH = hashlib.sha256(b"synthetic source file bytes").hexdigest()
    BOTH = frozenset({UsageOperation.CHUNK_LOCAL, UsageOperation.SEARCH_BM25_LOCAL})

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
        self.reviews = tuple(
            self.make_review(page, approved_text)
            for page, approved_text in zip(self.pages, (self.sync_text, self.backup_text))
        )
        self.permission = ScopedUsagePermission(
            document_id=self.document.document_id,
            doi=self.document.doi,
            version=self.VERSION,
            evidence_reference="synthetic-rights-record",
            source_file_sha256=self.SOURCE_HASH,
            ranges=tuple(
                UsageRange(r.pdf_page, r.source_range, r.source_sha256, self.BOTH)
                for r in self.reviews
            ),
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

    def rebuild(self, **changes):
        inputs = dict(
            parsed=self.document, reviews=self.reviews, version=self.VERSION,
            permission=self.permission, source_file_sha256=self.SOURCE_HASH,
        )
        return self.pipeline.rebuild(**(inputs | changes))

    def indexed_chunk(self):
        self.rebuild()
        (hit,) = self.pipeline.search("sync")
        return hit.chunk

    def permission_with_operations(self, *operations):
        return replace(self.permission, ranges=tuple(
            replace(grant, allowed_operations=frozenset(operations))
            for grant in self.permission.ranges
        ))

    def test_rebuild_succeeds_with_valid_permission_and_reviews(self):
        self.assertIsNone(self.rebuild(reviews=reversed(self.reviews)))
        self.assertTrue(self.pipeline.search("sync"))

    def test_search_returns_hits_for_approved_sentences(self):
        chunk = self.indexed_chunk()
        (hit,) = self.pipeline.search("설정 SYNC", top_k=1)
        self.assertIs(hit.chunk, chunk)
        self.assertEqual(chunk.text, self.sync_text)
        self.assertGreater(hit.score, 0)
        self.assertEqual(self.pipeline.search("Backup")[0].chunk.text, self.backup_text)

    def test_unreviewed_sentence_is_unsearchable(self):
        chunk = self.indexed_chunk()
        self.assertNotIn(self.hidden_text, chunk.text)
        self.assertEqual(self.pipeline.search("wallpaper"), ())

    def test_rebuild_without_reviews_leaves_search_empty(self):
        self.rebuild()
        self.rebuild(reviews=())
        self.assertEqual(self.pipeline.search("sync"), ())

    def test_rebuild_without_permission_leaves_search_empty(self):
        self.rebuild()
        self.rebuild(permission=None)
        self.assertEqual(self.pipeline.search("sync"), ())

    def test_changed_page_hash_blocks_indexing_even_if_the_slice_is_unchanged(self):
        changed_page = replace(self.pages[0], text=self.pages[0].text.replace("wallpaper", "background"))
        changed_document = replace(self.document, pages=(changed_page, self.pages[1]))
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.rebuild(parsed=changed_document)
        self.assertEqual(self.pipeline.search("sync"), ())

    def test_changed_slice_is_rejected_even_with_the_current_page_hash(self):
        changed_page = replace(self.pages[0], text=self.pages[0].text.replace("Sync", "Link"))
        changed_document = replace(self.document, pages=(changed_page, self.pages[1]))
        review = replace(self.reviews[0], page_text_sha256=digest(changed_page.text))
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.rebuild(parsed=changed_document, reviews=(review, self.reviews[1]))
        self.assertEqual(self.pipeline.search("Link"), ())
        self.assertEqual(self.pipeline.search("Backup"), ())

    def test_approval_for_returns_exact_chunk_permission_and_span_reviews(self):
        chunk = self.indexed_chunk()
        approval = self.pipeline.approval_for(chunk.chunk_id)
        self.assertIsNotNone(approval)
        self.assertIs(approval.chunk, chunk)
        self.assertEqual(approval.permission, self.permission)
        self.assertEqual(approval.span_reviews, ((chunk.source_ranges[0], self.reviews[0]),))
        self.assertEqual(approval.chunking_range, self.reviews[0].source_range)
        self.assertEqual(frozenset(approval.operations), self.BOTH)
        self.assertEqual(approval.permission.evidence_reference, "synthetic-rights-record")

    def test_unknown_chunk_id_has_no_approval(self):
        self.rebuild()
        self.assertIsNone(self.pipeline.approval_for("unregistered-fixture"))

    def test_search_retains_document_metadata_and_exact_offsets_for_both_pages(self):
        self.rebuild()
        chunks = []
        for query, page, text in (("sync", 4, self.sync_text), ("backup", 5, self.backup_text)):
            with self.subTest(page=page):
                (hit,) = self.pipeline.search(query)
                chunk = hit.chunk
                chunks.append(chunk)
                self.assertEqual(
                    (chunk.document_id, chunk.doi, chunk.version, chunk.section_path),
                    (self.document.document_id, self.document.doi, self.VERSION, self.SECTION),
                )
                self.assertEqual((chunk.pdf_page_start, chunk.pdf_page_end), (page, page))
                start = len(self.prefix)
                self.assertEqual(chunk.source_ranges, (
                    SourceRange(page, start, start + len(text), 0, len(text)),
                ))
                self.assertTrue(chunk.matches_source({p.page_number: p.text for p in self.pages}))
        self.assertNotEqual(chunks[0].chunk_id, chunks[1].chunk_id)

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
        self.rebuild(reviews=self.reviews[1:])
        self.assertEqual(self.pipeline.search("sync"), ())
        (hit,) = self.pipeline.search("Backup")
        self.assertEqual(hit.chunk.text, self.backup_text)
        self.assertNotEqual(hit.chunk.chunk_id, old.chunk_id)
        self.assertIsNone(self.pipeline.approval_for(old.chunk_id))

    def test_failed_rebuild_leaves_no_previous_search_results(self):
        self.indexed_chunk()
        unapproved = replace(self.reviews[0], approved=False)
        with self.assertRaises(ValueError):
            self.rebuild(reviews=(unapproved,))
        self.assertEqual(self.pipeline.search("sync"), ())
        self.assertEqual(self.pipeline.search("Backup"), ())

    def test_failed_rebuild_leaves_no_previous_approval_record(self):
        old = self.indexed_chunk()
        with patch("medical_rag.retrieval.pipeline.KeywordRetriever", side_effect=RuntimeError("index")):
            with self.assertRaisesRegex(RuntimeError, "index"):
                self.rebuild()
        self.assertIsNone(self.pipeline.approval_for(old.chunk_id))
        self.assertEqual(self.pipeline.search("sync backup"), ())

    def test_unregistered_external_chunks_fail_the_search_approval_check(self):
        old = self.indexed_chunk()
        external = replace(old, chunk_id="external-fixture", text="Outsider sync instructions.")

        def mixed_retriever(chunks, *, is_approved):
            genuine, backup = tuple(chunks)
            self.assertTrue(is_approved(genuine))
            self.assertFalse(is_approved(external))
            self.assertFalse(is_approved(replace(genuine)))
            return KeywordRetriever((genuine, backup, external), is_approved=is_approved)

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
        revoked = self.permission_with_operations(UsageOperation.CHUNK_LOCAL)
        # The new external permission record has not been supplied to the pipeline yet.
        self.assertEqual([hit.chunk for hit in self.pipeline.search("sync")], [old])
        self.pipeline.invalidate()
        self.assertEqual(self.pipeline.search("sync"), ())
        self.rebuild(permission=revoked)
        self.assertEqual(self.pipeline.search("sync"), ())
        self.assertIsNone(self.pipeline.approval_for(old.chunk_id))

    def test_operation_permissions_are_independent_before_chunking_and_indexing(self):
        for operations, expected_calls in (
            ((UsageOperation.CHUNK_LOCAL,), 2),
            ((UsageOperation.SEARCH_BM25_LOCAL,), 0),
            ((), 0),
            ((UsageOperation.CITE_WITH_ATTRIBUTION, UsageOperation.TRAIN_MODEL), 0),
        ):
            with self.subTest(operations=operations):
                old = self.indexed_chunk()
                with (
                    patch("medical_rag.retrieval.pipeline.chunk_text", wraps=chunk_text) as split,
                    patch("medical_rag.retrieval.pipeline.KeywordRetriever") as retriever,
                ):
                    self.rebuild(permission=self.permission_with_operations(*operations))
                self.assertEqual(split.call_count, expected_calls)
                retriever.assert_not_called()
                self.assertEqual(self.pipeline.search("sync backup"), ())
                self.assertIsNone(self.pipeline.approval_for(old.chunk_id))

    def test_bad_permission_metadata_never_reaches_the_chunker(self):
        legacy = UsagePermission(
            self.document.document_id, self.document.doi, self.VERSION, "fixture", True, True, True,
        )
        grant = self.permission.ranges[0]
        for changes in (
            {"permission": legacy},
            {"permission": object()},
            {"source_file_sha256": None},
            {"source_file_sha256": True},
            {"source_file_sha256": digest("other source")},
            {"permission": replace(self.permission, document_id="other")},
            {"permission": replace(self.permission, doi="other")},
            {"permission": replace(self.permission, version="other")},
            {"permission": replace(self.permission, evidence_reference=" ")},
            {"permission": replace(self.permission, ranges=(replace(grant, pdf_page=6),))},
        ):
            with self.subTest(changes=changes):
                old = self.indexed_chunk()
                with patch("medical_rag.retrieval.pipeline.chunk_text") as split:
                    self.rebuild(**changes)
                split.assert_not_called()
                self.assertEqual(self.pipeline.search("sync backup"), ())
                self.assertIsNone(self.pipeline.approval_for(old.chunk_id))

    def test_entire_grant_hash_is_checked_even_outside_requested_block(self):
        page = self.pages[0]
        review = self.reviews[0]
        grant = UsageRange(4, TextRange(0, len(page.text)), digest(page.text), self.BOTH)
        permission = replace(self.permission, ranges=(grant,))
        self.rebuild(reviews=(review,), permission=permission)
        old = self.pipeline.search("sync")[0].chunk
        changed = replace(page, text=page.text.replace("wallpaper", "background"))
        self.rebuild(
            parsed=replace(self.document, pages=(changed,)),
            reviews=(replace(review, page_text_sha256=digest(changed.text)),),
            permission=permission,
        )
        self.assertEqual(self.pipeline.search("sync"), ())
        self.assertIsNone(self.pipeline.approval_for(old.chunk_id))

    def test_undersized_or_adjacent_grants_cannot_authorize_a_whole_block(self):
        old = self.indexed_chunk()
        bounds = self.reviews[0].source_range
        midpoint = (bounds.start + bounds.end) // 2
        left, right = (
            UsageRange(4, TextRange(start, end), digest(self.pages[0].text[start:end]), self.BOTH)
            for start, end in ((bounds.start, midpoint), (midpoint, bounds.end))
        )
        for grants in ((left,), (left, right)):
            with self.subTest(grants=grants):
                with patch("medical_rag.retrieval.pipeline.chunk_text") as split:
                    self.rebuild(permission=replace(self.permission, ranges=grants))
                split.assert_not_called()
                self.assertEqual(self.pipeline.search("sync"), ())
                self.assertIsNone(self.pipeline.approval_for(old.chunk_id))

    def test_block_local_overlaps_and_ids_in_same_page(self):
        sentence = "동기화 " * 20 + "sync."
        text = " ".join([sentence] * 18)
        gap = " hidden "
        page = self.make_page(4, text + gap + text)
        reviews = tuple(
            replace(
                self.reviews[0], source_range=TextRange(start, start + len(text)),
                source_sha256=digest(text), page_text_sha256=digest(page.text),
            )
            for start in (0, len(text) + len(gap))
        )
        permission = replace(self.permission, ranges=tuple(
            UsageRange(4, r.source_range, r.source_sha256, self.BOTH) for r in reviews
        ))
        self.rebuild(parsed=replace(self.document, pages=(page,)), reviews=reviews, permission=permission)
        hits = self.pipeline.search("sync", top_k=50)
        self.assertEqual(len({hit.chunk.chunk_id for hit in hits}), len(hits))
        for review in reviews:
            covered = sorted(
                (span.start, span.end)
                for hit in hits
                if self.pipeline.approval_for(hit.chunk.chunk_id).chunking_range == review.source_range
                for span in hit.chunk.source_ranges
            )
            self.assertGreater(len(covered), 1)
            self.assertTrue(all(
                review.source_range.start <= start < end <= review.source_range.end
                for start, end in covered
            ))
            self.assertTrue(any(end > next_start for (_, end), (next_start, _) in zip(covered, covered[1:])))
        self.assertEqual(self.pipeline.search("hidden"), ())

    def test_source_matching_is_not_enough_for_out_of_review_text(self):
        old = self.indexed_chunk()
        text = self.hidden_text
        start = self.pages[0].text.index(text)
        forged = replace(old, text=text, source_ranges=(
            SourceRange(4, start, start + len(text), 0, len(text)),
        ))
        self.assertTrue(forged.matches_source({4: self.pages[0].text}))
        with patch("medical_rag.retrieval.pipeline.chunk_text", return_value=(forged,)):
            with self.assertRaisesRegex(ValueError, "outside its reviewed range"):
                self.rebuild()
        self.assertEqual(self.pipeline.search("sync wallpaper"), ())
        self.assertIsNone(self.pipeline.approval_for(old.chunk_id))

    def test_invalid_unmapped_whitespace_cannot_reach_index(self):
        old = self.indexed_chunk()
        forged = replace(old, text=old.text + "\t")
        self.assertTrue(forged.matches_source({4: self.pages[0].text}))
        with patch("medical_rag.retrieval.pipeline.chunk_text", return_value=(forged,)):
            with self.assertRaisesRegex(ValueError, "cannot be verified against its source"):
                self.rebuild()
        self.assertEqual(self.pipeline.search("sync"), ())
        self.assertIsNone(self.pipeline.approval_for(old.chunk_id))

    def test_duplicate_chunk_id_aborts_build_even_if_search_denied(self):
        old = self.indexed_chunk()
        chunk_only = self.permission_with_operations(UsageOperation.CHUNK_LOCAL)
        with patch("medical_rag.retrieval.pipeline.chunk_text", return_value=(old, old)):
            with self.assertRaisesRegex(ValueError, "duplicated"):
                self.rebuild(permission=chunk_only)
        self.assertEqual(self.pipeline.search("sync"), ())
        self.assertIsNone(self.pipeline.approval_for(old.chunk_id))

    def test_search_denied_chunks_do_not_change_bm25_rank_or_score(self):
        third_text = "Backup runs after Sync Sync."
        third_page = self.make_page(6, self.prefix + third_text)
        third_review = self.make_review(third_page, third_text)
        third = UsageRange(6, third_review.source_range, third_review.source_sha256, self.BOTH)
        document = replace(self.document, pages=(*self.pages, third_page))
        first, second = self.permission.ranges
        self.rebuild(
            parsed=document, reviews=(self.reviews[0], third_review),
            permission=replace(self.permission, ranges=(first, third)),
        )
        expected = self.pipeline.search("sync backup")
        self.assertEqual(len(expected), 2)
        permission = replace(self.permission, ranges=(
            first, replace(second, allowed_operations=frozenset({UsageOperation.CHUNK_LOCAL})),
            third,
        ))
        self.rebuild(parsed=document, reviews=(*self.reviews, third_review), permission=permission)
        self.assertEqual(self.pipeline.search("sync backup"), expected)
        self.assertEqual([hit.chunk.text for hit in self.pipeline.search("backup")], [third_text])

    def test_search_denies_chunk_if_any_of_its_spans_lacks_permission(self):
        page = self.make_page(4, "Sync works.\tBackup runs.")
        end = len(page.text)
        review = replace(
            self.reviews[0], source_range=TextRange(0, end),
            source_sha256=digest(page.text), page_text_sha256=digest(page.text),
        )
        chunk_grant = UsageRange(
            4, review.source_range, review.source_sha256, frozenset({UsageOperation.CHUNK_LOCAL}),
        )
        search_grant = UsageRange(
            4, TextRange(0, 11), digest(page.text[:11]),
            frozenset({UsageOperation.SEARCH_BM25_LOCAL}),
        )
        inputs = dict(parsed=replace(self.document, pages=(page,)), reviews=(review,))
        self.rebuild(**inputs, permission=replace(self.permission, ranges=(
            replace(chunk_grant, allowed_operations=self.BOTH),
        )))
        (hit,) = self.pipeline.search("sync")
        self.assertEqual(len(hit.chunk.source_ranges), 2)
        self.rebuild(**inputs, permission=replace(self.permission, ranges=(chunk_grant, search_grant)))
        self.assertEqual(self.pipeline.search("sync backup"), ())
        self.assertIsNone(self.pipeline.approval_for(hit.chunk.chunk_id))

    def test_validator_exception_and_truthy_nonbool_fail_closed(self):
        old = self.indexed_chunk()
        target = "medical_rag.retrieval.pipeline.is_usage_allowed"
        with patch(target, side_effect=RuntimeError("rights validation")):
            with self.assertRaisesRegex(RuntimeError, "rights validation"):
                self.rebuild()
        self.assertEqual(self.pipeline.search("sync"), ())
        self.assertIsNone(self.pipeline.approval_for(old.chunk_id))
        self.rebuild()
        with patch(target, return_value="approved"):
            with patch("medical_rag.retrieval.pipeline.chunk_text") as split:
                self.rebuild()
        split.assert_not_called()
        self.assertEqual(self.pipeline.search("sync"), ())
        self.assertIsNone(self.pipeline.approval_for(old.chunk_id))

    def test_invalidation_during_search_discards_hits(self):
        old = self.indexed_chunk()
        original_search = KeywordRetriever.search

        def invalidate_after_search(retriever, query, top_k):
            hits = original_search(retriever, query, top_k)
            self.assertTrue(hits)
            self.pipeline.invalidate()
            return hits

        with patch.object(KeywordRetriever, "search", new=invalidate_after_search):
            self.assertEqual(self.pipeline.search("sync"), ())
        self.assertIsNone(self.pipeline.approval_for(old.chunk_id))

    def assert_snapshot_empty(self, chunk):
        self.assertEqual(self.pipeline.search("sync backup"), ())
        self.assertIsNone(self.pipeline.approval_for(chunk.chunk_id))

    def test_invalidation_while_iterating_reviews_cancels_rebuild(self):
        old = self.indexed_chunk()

        def invalidating_reviews():
            yield self.reviews[0]
            self.pipeline.invalidate()
            yield self.reviews[1]

        with patch("medical_rag.retrieval.pipeline.chunk_text") as split:
            self.rebuild(reviews=invalidating_reviews())
        split.assert_not_called()
        self.assert_snapshot_empty(old)

    def test_invalidation_during_chunking_cancels_rebuild(self):
        old = self.indexed_chunk()

        def invalidating_chunker(blocks):
            self.pipeline.invalidate()
            return chunk_text(blocks)

        with (
            patch("medical_rag.retrieval.pipeline.chunk_text", side_effect=invalidating_chunker) as split,
            patch("medical_rag.retrieval.pipeline.KeywordRetriever") as index,
        ):
            self.rebuild()
        split.assert_called_once()
        index.assert_not_called()
        self.assert_snapshot_empty(old)

    def test_invalidation_during_index_construction_discards_built_snapshot(self):
        old = self.indexed_chunk()

        def invalidating_index(chunks, *, is_approved):
            index = KeywordRetriever(chunks, is_approved=is_approved)
            self.assertTrue(index.search("sync"))
            self.pipeline.invalidate()
            return index

        with patch("medical_rag.retrieval.pipeline.KeywordRetriever", side_effect=invalidating_index):
            self.rebuild()
        self.assert_snapshot_empty(old)

    def test_newer_successful_rebuild_wins_over_an_older_rebuild(self):
        old = self.indexed_chunk()
        backups = []

        def rebuilding_reviews():
            self.rebuild(reviews=self.reviews[1:])
            backups.append(self.pipeline.search("backup")[0].chunk)
            yield self.reviews[0]

        self.rebuild(reviews=rebuilding_reviews())
        (backup,) = backups
        (hit,) = self.pipeline.search("backup")
        self.assertIs(hit.chunk, backup)
        self.assertIs(self.pipeline.approval_for(backup.chunk_id).chunk, backup)
        self.assertEqual(self.pipeline.search("sync"), ())
        self.assertIsNone(self.pipeline.approval_for(old.chunk_id))

    def test_newer_failed_or_invalidated_rebuild_cannot_revive_older_snapshot(self):
        for scenario in ("failure", "invalidation"):
            with self.subTest(scenario=scenario):
                old = self.indexed_chunk()
                backups = []

                def rebuilding_reviews():
                    if scenario == "failure":
                        with self.assertRaises(ValueError):
                            self.rebuild(reviews=(replace(self.reviews[1], approved=False),))
                    else:
                        self.rebuild(reviews=self.reviews[1:])
                        backups.append(self.pipeline.search("backup")[0].chunk)
                        self.pipeline.invalidate()
                    yield self.reviews[0]

                self.rebuild(reviews=rebuilding_reviews())
                self.assert_snapshot_empty(old)
                for backup in backups:
                    self.assertIsNone(self.pipeline.approval_for(backup.chunk_id))

    def test_older_rebuild_exception_preserves_newer_snapshot(self):
        old = self.indexed_chunk()

        def failing_reviews():
            yield self.reviews[0]
            self.rebuild(reviews=self.reviews[1:])
            raise RuntimeError("older iteration failed")

        with self.assertRaisesRegex(RuntimeError, "older iteration failed"):
            self.rebuild(reviews=failing_reviews())
        (hit,) = self.pipeline.search("backup")
        self.assertIs(self.pipeline.approval_for(hit.chunk.chunk_id).chunk, hit.chunk)
        self.assertEqual(self.pipeline.search("sync"), ())
        self.assertIsNone(self.pipeline.approval_for(old.chunk_id))

    def single_page_inputs(self, text):
        page = self.make_page(4, text)
        bounds = TextRange(0, len(text))
        review = replace(
            self.reviews[0], source_range=bounds,
            source_sha256=digest(text), page_text_sha256=digest(text),
        )
        return dict(
            parsed=replace(self.document, pages=(page,)),
            reviews=(review,),
            permission=replace(self.permission, ranges=(UsageRange(4, bounds, digest(text), self.BOTH),)),
        )

    def test_normal_renderer_preserves_and_normalizes_structural_whitespace(self):
        text = "Sync works.\tBackup runs.\n \nSettings open."
        self.rebuild(**self.single_page_inputs(text))
        (hit,) = self.pipeline.search("sync")
        self.assertEqual(hit.chunk.text, "Sync works. Backup runs.\n\nSettings open.")
        self.assertEqual(len(hit.chunk.source_ranges), 3)
        self.assertTrue(hit.chunk.matches_source({4: text}))
        self.assertIs(self.pipeline.approval_for(hit.chunk.chunk_id).chunk, hit.chunk)

    def test_forged_source_connections_abort_rebuild(self):
        for text, split, separator in (
            ("Sync works.", (4, 5), ""),
            ("Sync works.", (4, 5), "\n\n"),
            ("Sync works.", (4, 5), "  "),
            ("Sync works.", (4, 5), " injected "),
            ("Sync works.", (2, 2), " "),
            ("Sync never works.", (4, 11), " "),
            ("Sync works.", (5, 0), " "),
        ):
            with self.subTest(text=text, split=split, separator=separator):
                old = self.indexed_chunk()
                inputs = self.single_page_inputs(text)
                self.rebuild(**inputs)
                (hit,) = self.pipeline.search("sync")
                end, start = split
                second_offset = end + len(separator)
                forged_text = text[:end] + separator + text[start:]
                forged = replace(hit.chunk, text=forged_text, source_ranges=(
                    SourceRange(4, 0, end, 0, end),
                    SourceRange(4, start, len(text), second_offset, len(forged_text)),
                ))
                with patch("medical_rag.retrieval.pipeline.chunk_text", return_value=(forged,)):
                    with self.assertRaises(ValueError):
                        self.rebuild(**inputs)
                self.assert_snapshot_empty(old)
                self.assertIsNone(self.pipeline.approval_for(hit.chunk.chunk_id))
                self.assertEqual(self.pipeline.search("syncworks injected"), ())


class SourceIntakePipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = Path(cls.enterClassContext(TemporaryDirectory()))
        text = "Sync is enabled. Private backup note."
        cls.documents = []
        for name, prefix in (("first", ""), ("second", " ")):
            path = folder / f"{name}.pdf"
            # Different PDF bytes, while extracted page text and review can match.
            data = synthetic_pdf(text) + prefix.encode("ascii")
            path.write_bytes(data)
            cls.documents.append(intake_pdf(path, approval=synthetic_extraction_approval(data)))
        cls.first, cls.second = cls.documents
        page = cls.first.parsed.pages[0]
        selection = "Sync is enabled."
        assert page.text.startswith(selection)
        bounds = TextRange(0, len(selection))
        cls.review = TextReview(
            document_id=cls.first.document_id, doi=cls.first.doi, pdf_page=1,
            section_path=page.section_paths[0], reviewer_id="synthetic-reviewer",
            reviewed_at=datetime(2026, 1, 1, tzinfo=timezone.utc), source_range=bounds,
            source_sha256=digest(selection), page_text_sha256=digest(page.text),
            approved=True, page_reading_order_verified=True,
        )
        cls.permission = ScopedUsagePermission(
            document_id=cls.first.document_id, doi=cls.first.doi, version=cls.first.version,
            evidence_reference="synthetic-scoped-evidence",
            source_file_sha256=cls.first.source_file_sha256,
            ranges=(UsageRange(1, bounds, digest(selection), frozenset({
                UsageOperation.CHUNK_LOCAL, UsageOperation.SEARCH_BM25_LOCAL,
            })),),
        )

    def setUp(self):
        self.pipeline = ReviewedSearchPipeline()

    def rebuild(self, intake, permission, review=None):
        self.pipeline.rebuild(
            intake.parsed, (review if review is not None else self.review,),
            version=intake.version, source_file_sha256=intake.source_file_sha256,
            permission=permission,
        )

    def test_intake_result_builds_search_with_verified_provenance(self):
        self.rebuild(self.first, self.permission)
        (hit,) = self.pipeline.search("sync")
        (span,) = hit.chunk.source_ranges
        self.assertEqual((span.pdf_page, span.start, span.end), (1, 0, len("Sync is enabled.")))
        self.assertEqual(hit.chunk.text, "Sync is enabled.")
        self.assertEqual(hit.chunk.section_path, self.review.section_path)
        self.assertTrue(hit.chunk.matches_source({1: self.first.parsed.pages[0].text}))
        approval = self.pipeline.approval_for(hit.chunk.chunk_id)
        self.assertIs(approval.chunk, hit.chunk)
        self.assertEqual(approval.span_reviews, ((span, self.review),))
        self.assertEqual(approval.permission.source_file_sha256, self.first.source_file_sha256)
        self.assertEqual(self.pipeline.search("private"), ())

    def test_scoped_approval_cannot_be_reused_for_a_different_snapshot(self):
        self.assertEqual(self.first.parsed, self.second.parsed)
        self.assertNotEqual(self.first.source_file_sha256, self.second.source_file_sha256)
        self.rebuild(self.first, self.permission)
        old = self.pipeline.search("sync")[0].chunk
        self.rebuild(self.second, self.permission)
        self.assertEqual(self.pipeline.search("sync"), ())
        self.assertIsNone(self.pipeline.approval_for(old.chunk_id))

    def test_extraction_approval_does_not_grant_chunking_or_search(self):
        for operations in (None, {UsageOperation.EXTRACT_LOCAL},
                           {UsageOperation.CHUNK_LOCAL}, {UsageOperation.SEARCH_BM25_LOCAL}):
            with self.subTest(operations=operations):
                grant = self.permission.ranges[0]
                permission = None if operations is None else replace(self.permission, ranges=(
                    replace(grant, allowed_operations=frozenset(operations)),
                ))
                self.rebuild(self.first, permission)
                self.assertEqual(self.pipeline.search("sync"), ())

    def test_intake_result_does_not_bypass_quality_or_review_hash_checks(self):
        for review in (replace(self.review, approved=False),
                       replace(self.review, source_sha256="0" * 64)):
            with self.subTest(review=review):
                self.rebuild(self.first, self.permission)
                old = self.pipeline.search("sync")[0].chunk
                with self.assertRaises(ValueError):
                    self.rebuild(self.first, self.permission, review=review)
                self.assertEqual(self.pipeline.search("sync"), ())
                self.assertIsNone(self.pipeline.approval_for(old.chunk_id))
