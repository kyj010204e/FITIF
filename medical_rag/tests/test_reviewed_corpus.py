import unittest
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256

from medical_rag.ingestion.chunker import IsbnEdition
from medical_rag.ingestion.pdf_layout import PdfRegion
from medical_rag.ingestion.pdf_parser import ParsedPdf, PdfPage
from medical_rag.ingestion.review_gate import (
    ScopedUsagePermission, TextRange, TextReview, UsageOperation, UsageRange,
)
from medical_rag.retrieval.corpus import ReviewedCorpus, ReviewedDocument


def _digest(value):
    return sha256(value.encode()).hexdigest()


def _fixture(document_id, *, isbn=False, terms="Example routine", version="v1"):
    text = terms + ". Figure label."
    bounds = TextRange(0, len(terms) + 1)
    path = ("Synthetic section",)
    edition = IsbnEdition(f"{document_id}:{version}", "electronic_isbn", "978-1-4028-9462-6") if isbn else None
    doi = None if isbn else "10.1234/example"
    page = PdfPage(
        1, text, len(text), False, () if isbn else (path,), "visual_review" if isbn else "body",
        ("reading_order_unverified", "region_boundaries_unverified") if isbn else ("reading_order_unverified",),
        regions=(PdfRegion("body", 0, bounds.end), PdfRegion("caption", bounds.end, len(text))),
    )
    parsed = ParsedPdf(document_id, doi, (page,), (), edition_id=edition.edition_id if isbn else None,
                       identifier_kind=edition.identifier_kind if isbn else "doi",
                       identifier=edition.identifier if isbn else doi)
    review = TextReview(
        document_id, doi, 1, path, "synthetic reviewer", datetime.now(timezone.utc),
        bounds, _digest(text[:bounds.end]), _digest(text), approved=True,
        page_reading_order_verified=True, isbn_edition=edition, body_region_verified=isbn,
        application_conditions=("Synthetic audience",),
    )
    file_hash = _digest(document_id + version)
    permission = ScopedUsagePermission(
        document_id, doi, version, "synthetic evidence", file_hash,
        (UsageRange(1, bounds, review.source_sha256, frozenset({
            UsageOperation.CHUNK_LOCAL, UsageOperation.SEARCH_BM25_LOCAL,
        })),), isbn_edition=edition,
    )
    return ReviewedDocument(parsed, (review,), version, file_hash, permission)


class ReviewedCorpusTests(unittest.TestCase):
    def setUp(self):
        self.corpus = ReviewedCorpus()
        self.doi = _fixture("doi")
        self.isbn = _fixture("isbn", isbn=True)

    def test_unified_results_preserve_identity_conditions_and_approvals(self):
        self.corpus.rebuild([self.doi, self.isbn, self.isbn])
        hits = {hit.chunk.document_id: hit for hit in self.corpus.search("routine")}
        self.assertEqual(set(hits), {"doi", "isbn"})
        self.assertEqual(hits["doi"].score, hits["isbn"].score)
        chunk = hits["isbn"].chunk
        self.assertIsNone(chunk.doi)
        self.assertEqual(chunk.isbn_edition, self.isbn.permission.isbn_edition)
        self.assertEqual(chunk.application_conditions, ("Synthetic audience",))
        self.assertEqual(self.corpus.approval_for(chunk.chunk_id).permission, self.isbn.permission)
        self.assertEqual(self.corpus.search("Figure"), ())

    def test_no_permission_wrong_isbn_and_missing_search_grant_are_excluded(self):
        grant, = self.isbn.permission.ranges
        for permission in (
            None,
            replace(self.isbn.permission, isbn_edition=None),
            replace(self.isbn.permission, isbn_edition=replace(self.isbn.permission.isbn_edition, edition_id="other")),
            replace(self.isbn.permission, ranges=(replace(grant, allowed_operations=frozenset({UsageOperation.CHUNK_LOCAL})),)),
        ):
            with self.subTest(permission=permission):
                self.corpus.rebuild([self.doi, replace(self.isbn, permission=permission)])
                self.assertEqual([h.chunk.document_id for h in self.corpus.search("routine")], ["doi"])

    def test_mixed_page_needs_reading_order_body_attestation_and_safe_boundaries(self):
        review, = self.isbn.reviews
        for change in ({"body_region_verified": False}, {"page_reading_order_verified": False},
                       {"source_range": TextRange(0, len(self.isbn.parsed.pages[0].text))}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.corpus.rebuild([self.doi, replace(self.isbn, reviews=(replace(review, **change),))])
            self.assertEqual(self.corpus.search("routine"), ())

    def test_full_page_and_slice_hashes_remain_required(self):
        review, = self.isbn.reviews
        for field in ("page_text_sha256", "source_sha256"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.corpus.rebuild([replace(self.isbn, reviews=(replace(review, **{field: "a" * 64}),))])

    def test_attestation_cannot_override_non_body_regions_or_hard_page_flags(self):
        page, = self.isbn.parsed.pages
        for kind in ("table", "figure", "caption", "footnote", "references", "unknown"):
            non_body = replace(page, regions=(*page.regions, PdfRegion(kind, 1, 3)))
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, "non-body"):
                self.corpus.rebuild([replace(self.isbn, parsed=replace(self.isbn.parsed, pages=(non_body,)))])
        rotated = replace(page, review_reasons=("rotated_table",))
        with self.assertRaisesRegex(ValueError, "flagged"):
            self.corpus.rebuild([replace(self.isbn, parsed=replace(self.isbn.parsed, pages=(rotated,)))])

    def test_revocation_removes_all_editions_and_recomputes_scores(self):
        second = _fixture("isbn", isbn=True, version="v2", terms="Different routine")
        self.corpus.rebuild([self.doi, self.isbn, second])
        self.assertEqual(len(self.corpus.search("routine")), 3)
        revoked = [h.chunk.chunk_id for h in self.corpus.search("routine") if h.chunk.document_id == "isbn"]
        self.corpus.invalidate_document("isbn")
        isolated = ReviewedCorpus()
        isolated.rebuild([self.doi])
        self.assertEqual(self.corpus.search("routine"), isolated.search("routine"))
        self.assertTrue(all(self.corpus.approval_for(key) is None for key in revoked))
        self.corpus.rebuild([self.doi, self.isbn, second])
        self.assertEqual(self.corpus.search("routine"), isolated.search("routine"))

    def test_conflicting_duplicate_and_reentrant_invalidation_fail_closed(self):
        self.corpus.rebuild([self.doi])
        with self.assertRaisesRegex(ValueError, "Duplicate document edition"):
            self.corpus.rebuild([self.doi, replace(self.doi, permission=None)])
        self.assertEqual(self.corpus.search("routine"), ())

        def documents():
            yield self.doi
            self.corpus.invalidate_document("doi")
            yield self.isbn

        self.corpus.rebuild(documents())
        self.assertEqual(self.corpus.search("routine"), ())
