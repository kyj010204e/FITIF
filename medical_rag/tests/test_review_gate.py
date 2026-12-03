"""Regression tests for review and rights checks using invented text only."""

import hashlib
import unittest
from dataclasses import replace
from datetime import datetime, timezone

from medical_rag.ingestion.chunker import TextBlock, chunk_text
from medical_rag.ingestion.pdf_parser import ParsedPdf, PdfPage, PdfSection
from medical_rag.ingestion.review_gate import (
    TextRange,
    TextReview,
    UsagePermission,
    approved_text_blocks,
)


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ReviewGateTests(unittest.TestCase):
    def setUp(self):
        self.first = "A paper lantern hangs."
        self.unreviewed = "Private bridge notes remain."
        self.last = "A wooden bench stands."
        text = " ".join((self.first, self.unreviewed, self.last))
        section = ("Synthetic garden", "Paths")
        self.page = PdfPage(
            page_number=4,
            text=text,
            text_length=len("".join(text.split())),
            extraction_failed=False,
            section_paths=(section,),
            content_kind="body",
            review_reasons=("reading_order_unverified",),
        )
        self.parsed = ParsedPdf(
            "synthetic-garden",
            "10.0000/synthetic-garden",
            (self.page,),
            (PdfSection("Paths", section, 4),),
        )
        self.permission = UsagePermission(
            document_id=self.parsed.document_id,
            doi=self.parsed.doi,
            version="fixture-v1",
            evidence_reference="synthetic-rights-fixture",
            copyright_cleared=True,
            tdm_cleared=True,
            ml_cleared=True,
        )
        self.first_review = self.review_range(0, len(self.first))
        self.last_review = self.review_range(text.index(self.last), len(text))

    def review_range(self, start, end):
        return TextReview(
            document_id=self.parsed.document_id,
            doi=self.parsed.doi,
            pdf_page=self.page.page_number,
            section_path=self.page.section_paths[0],
            reviewer_id="synthetic-reviewer",
            reviewed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            source_range=TextRange(start, end),
            source_sha256=digest(self.page.text[start:end]),
            page_text_sha256=digest(self.page.text),
            approved=True,
            page_reading_order_verified=True,
        )

    def blocks(self, *reviews):
        return approved_text_blocks(
            self.parsed, reviews, version=self.permission.version, permission=self.permission
        )

    def test_valid_permission_and_review_return_only_the_exact_range(self):
        (block,) = self.blocks(self.first_review)
        self.assertEqual(block.text, self.first)

    def test_no_review_returns_no_blocks(self):
        self.assertEqual(self.blocks(), ())
        self.assertEqual(approved_text_blocks(self.parsed, (), version="fixture-v1"), ())

    def test_missing_permission_blocks_an_approved_review(self):
        with self.assertRaises(ValueError):
            approved_text_blocks(self.parsed, (self.first_review,), version="fixture-v1")

    def test_review_document_id_mismatch_is_rejected(self):
        with self.assertRaises(ValueError):
            self.blocks(replace(self.first_review, document_id="synthetic-other"))

    def test_review_doi_or_permission_version_mismatch_is_rejected(self):
        with self.assertRaises(ValueError):
            self.blocks(replace(self.first_review, doi="10.0000/wrong-doi"))
        with self.assertRaises(ValueError):
            approved_text_blocks(
                self.parsed, (self.first_review,), version="fixture-v2", permission=self.permission
            )

    def test_whole_page_sha256_mismatch_is_rejected(self):
        with self.assertRaises(ValueError):
            self.blocks(replace(self.first_review, page_text_sha256="0" * 64))

    def test_range_sha256_mismatch_is_rejected(self):
        with self.assertRaises(ValueError):
            self.blocks(replace(self.first_review, source_sha256="0" * 64))

    def test_empty_whitespace_and_out_of_bounds_ranges_are_rejected(self):
        for start, end in (
            (0, 0), (len(self.first), len(self.first) + 1), (-1, 5), (0, len(self.page.text) + 1)
        ):
            with self.subTest(start=start, end=end):
                with self.assertRaises(ValueError):
                    self.blocks(self.review_range(start, end))

    def test_duplicate_and_overlapping_ranges_are_rejected(self):
        overlapping = self.review_range(1, len(self.first) + 1)
        for extra in (self.first_review, overlapping):
            with self.subTest(source_range=extra.source_range):
                with self.assertRaises(ValueError):
                    self.blocks(extra, self.first_review)

    def test_unapproved_gap_between_ranges_is_excluded_in_source_order(self):
        blocks = self.blocks(self.last_review, self.first_review)
        self.assertEqual([block.text for block in blocks], [self.first, self.last])
        self.assertTrue(all(self.unreviewed not in block.text for block in blocks))

    def test_non_body_flagged_and_failed_pages_are_rejected(self):
        variants = (
            {"content_kind": "visual_review", "review_reasons": ("rotated_table_1",)},
            {"content_kind": "visual_review", "review_reasons": ("image_dominant",)},
            {"content_kind": "references"},
            {"review_reasons": ("mixed_figure_and_body",)},
            {"extraction_failed": True},
        )
        for changes in variants:
            with self.subTest(changes=changes):
                parsed = replace(self.parsed, pages=(replace(self.page, **changes),))
                with self.assertRaises(ValueError):
                    approved_text_blocks(
                        parsed, (self.first_review,), version="fixture-v1", permission=self.permission
                    )

    def test_missing_reading_order_confirmation_is_rejected(self):
        with self.assertRaises(ValueError):
            self.blocks(replace(self.first_review, page_reading_order_verified=False))

    def test_blank_reviewer_identifier_is_rejected(self):
        with self.assertRaises(ValueError):
            self.blocks(replace(self.first_review, reviewer_id="  "))

    def test_missing_review_timestamp_is_rejected_as_invalid_record(self):
        with self.assertRaises(ValueError):
            self.blocks(replace(self.first_review, reviewed_at=None))

    def test_timezone_naive_review_timestamp_is_rejected(self):
        with self.assertRaises(ValueError):
            self.blocks(replace(self.first_review, reviewed_at=datetime(2026, 1, 1)))

    def test_source_metadata_is_preserved(self):
        (block,) = self.blocks(self.first_review)
        self.assertEqual(
            (block.document_id, block.doi, block.version, block.pdf_page, block.section_path),
            (self.parsed.document_id, self.parsed.doi, self.permission.version, 4, self.page.section_paths[0]),
        )

    def test_chunker_receives_only_approved_body_blocks(self):
        blocks = self.blocks(self.first_review, self.last_review)
        self.assertTrue(
            all(isinstance(block, TextBlock) and block.review_approved and block.content_kind == "body"
                for block in blocks)
        )
        self.assertEqual([chunk.text for chunk in chunk_text(blocks)], [f"{self.first}\n\n{self.last}"])

    def test_mixed_validity_batch_is_rejected_instead_of_returning_partial_results(self):
        invalid = replace(self.last_review, approved=False)
        with self.assertRaises(ValueError):
            self.blocks(self.first_review, invalid)

    def test_changed_text_cannot_be_approved_with_an_old_hash(self):
        for old_text, new_text, refresh_page_hash in (
            (self.unreviewed, "The gap was edited.", False),
            ("paper", "glass", True),
        ):
            with self.subTest(changed_range=refresh_page_hash):
                text = self.page.text.replace(old_text, new_text)
                parsed = replace(
                    self.parsed, pages=(replace(self.page, text=text, text_length=len("".join(text.split()))),)
                )
                review = (
                    replace(self.first_review, page_text_sha256=digest(text))
                    if refresh_page_hash else self.first_review
                )
                with self.assertRaises(ValueError):
                    approved_text_blocks(
                        parsed, (review,), version="fixture-v1", permission=self.permission
                    )

    def test_existing_review_cannot_be_reused_for_another_document_or_page(self):
        other_doc = "synthetic-courtyard"
        variants = (
            (
                replace(self.parsed, document_id=other_doc),
                replace(self.permission, document_id=other_doc),
            ),
            (
                replace(self.parsed, pages=(replace(self.page, page_number=5),)),
                self.permission,
            ),
        )
        for parsed, permission in variants:
            with self.subTest(document=parsed.document_id, page=parsed.pages[0].page_number):
                with self.assertRaises(ValueError):
                    approved_text_blocks(
                        parsed, (self.first_review,), version="fixture-v1", permission=permission
                    )

    def test_rights_are_not_inferred_from_text_review_or_evidence_reference(self):
        for changes in (
            {"copyright_cleared": False}, {"tdm_cleared": False},
            {"ml_cleared": False}, {"evidence_reference": " "},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    approved_text_blocks(
                        self.parsed, (self.first_review,), version="fixture-v1",
                        permission=replace(self.permission, **changes),
                    )
