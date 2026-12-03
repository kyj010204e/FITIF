"""In-memory integration tests for approved text and its source ranges."""

import hashlib
import unittest
from dataclasses import replace
from datetime import datetime, timezone

from medical_rag.ingestion.chunker import chunk_text
from medical_rag.ingestion.pdf_parser import ParsedPdf, PdfPage, PdfSection
from medical_rag.ingestion.review_gate import (
    TextRange,
    TextReview,
    UsagePermission,
    approved_text_blocks,
)


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class SourceTraceabilityTests(unittest.TestCase):
    VERSION = "fixture-v1"
    SECTION = ("Garden", "Paths")

    def setUp(self):
        self.first = "A paper lantern hangs."
        self.middle = "A bridge note lacks approval."
        self.last = "A wooden bench stands."
        self.page = self.make_page(4, " ".join(("Intro.", self.first, self.middle, self.last)))
        self.document = self.make_document(self.page)
        self.permission = self.make_permission(self.document)
        self.first_review = self.review(self.document, self.page, 7, 7 + len(self.first))
        last_start = len(self.page.text) - len(self.last)
        self.last_review = self.review(self.document, self.page, last_start, len(self.page.text))

    def make_page(self, number, text, section_paths=None):
        return PdfPage(
            page_number=number,
            text=text,
            text_length=len("".join(text.split())),
            extraction_failed=False,
            section_paths=section_paths or (self.SECTION,),
            content_kind="body",
            review_reasons=("reading_order_unverified",),
        )

    def make_document(self, *pages, document_id="synthetic-garden", doi="10.0000/synthetic-garden"):
        bookmarks = {}
        for page in pages:
            for path in page.section_paths:
                bookmarks.setdefault(path, PdfSection(path[-1], path, page.page_number))
        return ParsedPdf(document_id, doi, pages, tuple(bookmarks.values()))

    def make_permission(self, document):
        return UsagePermission(
            document_id=document.document_id,
            doi=document.doi,
            version=self.VERSION,
            evidence_reference="synthetic-clearance",
            copyright_cleared=True,
            tdm_cleared=True,
            ml_cleared=True,
        )

    def review(self, document, page, start, end, section=None):
        return TextReview(
            document_id=document.document_id,
            doi=document.doi,
            pdf_page=page.page_number,
            section_path=section or self.SECTION,
            reviewer_id="synthetic-reviewer",
            reviewed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            source_range=TextRange(start, end),
            source_sha256=digest(page.text[start:end]),
            page_text_sha256=digest(page.text),
            approved=True,
            page_reading_order_verified=True,
        )

    def blocks(self, document, *reviews):
        return approved_text_blocks(
            document, reviews, version=self.VERSION, permission=self.make_permission(document)
        )

    def test_only_reviewed_text_with_permission_reaches_chunker(self):
        blocks = self.blocks(self.document, self.first_review)
        self.assertEqual([(block.text, block.review_approved) for block in blocks], [(self.first, True)])
        (chunk,) = chunk_text(blocks)
        self.assertEqual(chunk.text, self.first)

    def test_approved_text_block_preserves_nonzero_page_offsets(self):
        (block,) = self.blocks(self.document, self.first_review)
        self.assertEqual((block.source_start, block.source_end), (7, 7 + len(self.first)))
        self.assertEqual(block.text, self.page.text[block.source_start:block.source_end])
        self.assertEqual(len(block.text), block.source_end - block.source_start)

    def test_source_ranges_point_to_exact_source_and_chunk_slices(self):
        text = "Start. A lantern hangs.  \n A bell rings."
        page = self.make_page(4, text)
        document = self.make_document(page)
        (chunk,) = chunk_text(self.blocks(document, self.review(document, page, 7, len(text))))
        self.assertEqual(chunk.text, "A lantern hangs. A bell rings.")
        self.assertEqual(len(chunk.source_ranges), 2)
        self.assertEqual(
            [text[span.start:span.end] for span in chunk.source_ranges],
            ["A lantern hangs.", "A bell rings."],
        )
        for span in chunk.source_ranges:
            self.assertEqual(span.pdf_page, page.page_number)
            self.assertEqual(text[span.start:span.end], chunk.text[span.chunk_start:span.chunk_end])

    def test_matches_source_accepts_the_same_page_text(self):
        (chunk,) = chunk_text(self.blocks(self.document, self.first_review))
        self.assertTrue(chunk.source_offsets_known)
        self.assertTrue(chunk.matches_source({4: self.page.text}))

    def test_matches_source_rejects_changed_text_in_a_mapped_span(self):
        (chunk,) = chunk_text(self.blocks(self.document, self.first_review))
        self.assertFalse(chunk.matches_source({4: self.page.text.replace("paper", "glass")}))

    def test_unreviewed_gap_stays_out_of_the_chunk_and_its_ranges(self):
        blocks = self.blocks(self.document, self.last_review, self.first_review)
        self.assertEqual([block.text for block in blocks], [self.first, self.last])
        (chunk,) = chunk_text(blocks)
        self.assertEqual(chunk.text, f"{self.first}\n\n{self.last}")
        self.assertNotIn(self.middle, chunk.text)
        self.assertEqual(
            [(span.start, span.end) for span in chunk.source_ranges],
            [(r.source_range.start, r.source_range.end) for r in (self.first_review, self.last_review)],
        )
        self.assertTrue(chunk.matches_source({4: self.page.text}))

    def test_repeated_sentences_keep_distinct_positions_on_one_page(self):
        first_start = 7
        prefix = f"Intro. {self.first} Hidden note. "
        page = self.make_page(4, prefix + self.first)
        document = self.make_document(page)
        reviews = (
            self.review(document, page, first_start, first_start + len(self.first)),
            self.review(document, page, len(prefix), len(page.text)),
        )
        (chunk,) = chunk_text(self.blocks(document, *reviews))
        self.assertEqual(chunk.text, f"{self.first}\n\n{self.first}")
        self.assertEqual([span.start for span in chunk.source_ranges], [first_start, len(prefix)])
        self.assertTrue(chunk.matches_source({4: page.text}))

    def test_overlap_in_adjacent_chunks_maps_to_the_same_source_positions(self):
        sentence = "A paper lantern hangs above the garden gate."
        prefix = "Intro. "
        page = self.make_page(4, prefix + " ".join([sentence] * 140))
        document = self.make_document(page)
        review = self.review(document, page, len(prefix), len(page.text))
        chunks = chunk_text(self.blocks(document, review))
        self.assertGreater(len(chunks), 2)
        for previous, current in zip(chunks, chunks[1:]):
            with self.subTest(chunk=current.chunk_id):
                self.assertTrue(previous.matches_source({4: page.text}))
                self.assertTrue(current.matches_source({4: page.text}))
                (left,) = previous.source_ranges
                (right,) = current.source_ranges
                self.assertEqual((left.pdf_page, right.pdf_page), (4, 4))
                self.assertLess(left.start, right.start)
                self.assertLess(right.start, left.end)
                self.assertLess(left.end, right.end)
                overlap = page.text[right.start:left.end]
                self.assertEqual(previous.text[-len(overlap):], overlap)
                self.assertEqual(current.text[:len(overlap)], overlap)

    def test_reviewed_blocks_keep_their_own_page_numbers_and_offsets(self):
        page2 = self.make_page(5, "Preface. A small clock ticks.")
        document = self.make_document(self.page, page2)
        review2 = self.review(document, page2, 9, len(page2.text))
        blocks = self.blocks(document, review2, self.first_review)
        self.assertEqual(
            [(b.pdf_page, b.source_start, b.source_end) for b in blocks],
            [(4, 7, 7 + len(self.first)), (5, 9, len(page2.text))],
        )

    def test_multi_page_chunk_retains_each_page_source_range(self):
        page2 = self.make_page(5, "Preface. A small clock ticks.")
        document = self.make_document(self.page, page2)
        review2 = self.review(document, page2, 9, len(page2.text))
        (chunk,) = chunk_text(self.blocks(document, self.first_review, review2))
        self.assertEqual((chunk.pdf_page_start, chunk.pdf_page_end), (4, 5))
        self.assertEqual(
            [(s.pdf_page, s.start, s.end) for s in chunk.source_ranges],
            [(4, 7, 7 + len(self.first)), (5, 9, len(page2.text))],
        )
        self.assertTrue(chunk.matches_source({4: self.page.text, 5: page2.text}))
        self.assertFalse(chunk.matches_source({4: self.page.text}))

    def test_separate_sections_and_documents_never_share_a_chunk(self):
        other_section = ("Garden", "Pond")
        page = replace(self.page, section_paths=(self.SECTION, other_section))
        document = self.make_document(page)
        review2 = self.review(
            document, page, self.last_review.source_range.start, len(page.text), other_section
        )
        other_page = self.make_page(4, "A different garden has no path.")
        other_document = self.make_document(
            other_page, document_id="synthetic-other", doi="10.0000/synthetic-other"
        )
        blocks = self.blocks(document, self.first_review, review2)
        blocks += self.blocks(
            other_document, self.review(other_document, other_page, 0, len(other_page.text))
        )
        chunks = chunk_text(blocks)
        self.assertEqual(
            [(c.document_id, c.section_path, c.text) for c in chunks],
            [
                (document.document_id, self.SECTION, self.first),
                (document.document_id, other_section, self.last),
                (other_document.document_id, self.SECTION, other_page.text),
            ],
        )

    def test_missing_permission_or_review_cannot_produce_chunks(self):
        with self.assertRaisesRegex(ValueError, "Document usage permission"):
            chunk_text(approved_text_blocks(self.document, (self.first_review,), version=self.VERSION))
        self.assertEqual(chunk_text(self.blocks(self.document)), ())

    def test_duplicate_or_overlapping_reviews_are_rejected_before_chunking(self):
        overlapping = self.review(self.document, self.page, 8, 8 + len(self.first))
        for extra in (self.first_review, overlapping):
            with self.subTest(source_range=extra.source_range):
                with self.assertRaisesRegex(ValueError, "Review ranges overlap"):
                    chunk_text(self.blocks(self.document, self.first_review, extra))

    def test_document_id_doi_version_and_section_reach_the_final_chunk(self):
        (chunk,) = chunk_text(self.blocks(self.document, self.first_review))
        self.assertEqual(
            (chunk.document_id, chunk.doi, chunk.version, chunk.section_path),
            (self.document.document_id, self.document.doi, self.permission.version, self.SECTION),
        )

    def test_stale_range_hash_prevents_chunking_even_with_current_page_hash(self):
        page = replace(self.page, text=self.page.text.replace("paper", "glass"))
        document = self.make_document(page)
        stale_review = replace(self.first_review, page_text_sha256=digest(page.text))
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            chunk_text(self.blocks(document, stale_review))
