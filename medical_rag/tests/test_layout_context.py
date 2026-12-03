import unittest
from dataclasses import replace
from hashlib import sha256

from medical_rag.ingestion.medical_context import EvidenceRef, MedicalContext
from medical_rag.ingestion.pdf_layout import build_layout_preview
from medical_rag.ingestion.review_gate import TextRange, UsageOperation, UsageRange
from medical_rag.retrieval.corpus import ReviewedCorpus
from medical_rag.retrieval.pipeline import ReviewedSearchPipeline
from medical_rag.tests.test_reviewed_corpus import _fixture


def _ref(document):
    review, = document.reviews
    return EvidenceRef(document.parsed.document_id, document.version, document.source_file_sha256,
                       review.pdf_page, review.source_range.start, review.source_range.end,
                       review.source_sha256)


def _requires(document, *refs):
    review, = document.reviews
    return replace(document, reviews=(replace(
        review, required_evidence=refs,
        medical_context=MedicalContext(age=("Synthetic age group",), limitations=("Synthetic limitation",)),
    ),))


class LayoutContextTests(unittest.TestCase):
    def test_layout_reorders_visual_bands_with_exact_original_offsets(self):
        raw = "Evidence footer\nRight row 1\nRight row 2\nTitle heading\nLeft row 1\nLeft row 2"
        layout = "Title heading\nLeft row 1       Right row 1\nLeft row 2       Right row 2\nEvidence footer"
        preview = build_layout_preview(raw, layout, "body")
        self.assertEqual(preview.text, "Title heading\nLeft row 1\nLeft row 2\nRight row 1\nRight row 2\nEvidence footer")
        self.assertEqual(preview.column_bands, 1)
        self.assertFalse(preview.unmapped_lines)
        self.assertEqual(preview.sha256, sha256(preview.text.encode()).hexdigest())
        self.assertNotEqual(preview.sha256, sha256(raw.encode()).hexdigest())
        for span in preview.spans:
            self.assertEqual(raw[span.raw_start:span.raw_end], preview.text[span.display_start:span.display_end])

    def test_ambiguous_matches_are_not_guessed_and_caption_stays_separate(self):
        preview = build_layout_preview(
            "Repeat\nOther\nRepeat\nAnother\nFigure 1 label", "Repeat\nFigure 1 label", "body",
        )
        self.assertEqual(preview.unmapped_lines, (1,))
        self.assertEqual(tuple(region.kind for region in preview.regions), ("body", "caption"))
        self.assertTrue(all(span.display_start >= 7 for span in preview.spans))
        self.assertEqual(preview.unmapped_raw_tokens, 4)

    def test_repeated_grade_uses_unique_adjacent_source_anchor(self):
        raw = "First advice\nGrade\nAnother advice\nGrade"
        preview = build_layout_preview(raw, "Another advice\nGrade\nFirst advice\nGrade", "body")
        self.assertFalse(preview.unmapped_lines)
        self.assertEqual([span.raw_start for span in preview.spans
                          if preview.text[span.display_start:span.display_end] == "Grade"],
                         [raw.rindex("Grade"), raw.index("Grade")])

    def test_search_returns_context_and_approved_companion_even_with_top_one(self):
        target = _fixture("target", terms="Companion disclaimer", isbn=True)
        root = _requires(_fixture("root", terms="Requested activity"), _ref(target))
        corpus = ReviewedCorpus()
        corpus.rebuild([target, root])
        hit, = corpus.search("Requested", top_k=1)
        self.assertEqual(hit.medical_context.age, ("Synthetic age group",))
        self.assertEqual(hit.medical_context.limitations, ("Synthetic limitation",))
        companion, = hit.related_evidence
        self.assertEqual(companion.document_id, "target")
        self.assertIsNotNone(corpus.approval_for(companion.chunk_id))

    def test_missing_unapproved_wrong_digest_or_revoked_companion_blocks_root(self):
        target = _fixture("target", terms="Companion disclaimer", isbn=True)
        ref = _ref(target)
        root = _requires(_fixture("root", terms="Requested activity"), ref)
        corpus = ReviewedCorpus()
        for documents in ([root], [root, replace(target, permission=None)],
                          [_requires(root, replace(ref, range_sha256="0" * 64)), target]):
            corpus.rebuild(documents)
            self.assertEqual(corpus.search("Requested"), ())
        corpus.rebuild([root, target])
        corpus.invalidate_document("target")
        self.assertEqual(corpus.search("Requested"), ())
        corpus.rebuild([root, target])
        self.assertEqual(corpus.search("Requested"), ())

    def test_transitive_companion_is_required_and_standalone_cannot_bypass(self):
        leaf = _fixture("leaf", terms="Leaf applicability")
        middle = _requires(_fixture("middle", terms="Middle description"), _ref(leaf))
        root = _requires(_fixture("root", terms="Requested activity"), _ref(middle))
        corpus = ReviewedCorpus()
        corpus.rebuild([root, middle])
        self.assertEqual(corpus.search("Requested"), ())
        corpus.rebuild([root, middle, leaf])
        hit, = corpus.search("Requested")
        self.assertEqual({chunk.document_id for chunk in hit.related_evidence}, {"middle", "leaf"})
        single = ReviewedSearchPipeline()
        single.rebuild(root.parsed, root.reviews, version=root.version, permission=root.permission,
                       source_file_sha256=root.source_file_sha256)
        self.assertEqual(single.search("Requested"), ())

    def test_malformed_context_is_rejected(self):
        document = _fixture("invalid")
        review, = document.reviews
        review = replace(review, medical_context=MedicalContext(age=(" ",)))
        with self.assertRaisesRegex(ValueError, "structured medical context"):
            ReviewedCorpus().rebuild([replace(document, reviews=(review,))])

    def test_partial_search_rights_do_not_satisfy_a_complete_companion(self):
        target = _fixture("target", terms=" ".join(["Companion activity."] * 330).rstrip("."))
        single = ReviewedSearchPipeline()
        single.rebuild(target.parsed, target.reviews, version=target.version,
                       permission=target.permission, source_file_sha256=target.source_file_sha256)
        approvals = single.approved_chunks()
        self.assertGreater(len(approvals), 1)
        first = approvals[0].chunk.source_ranges
        bounds = TextRange(first[0].start, first[-1].end)
        digest = sha256(target.parsed.pages[0].text[bounds.start:bounds.end].encode()).hexdigest()
        original, = target.permission.ranges
        restricted = replace(target.permission, ranges=(
            replace(original, allowed_operations=frozenset({UsageOperation.CHUNK_LOCAL})),
            UsageRange(1, bounds, digest, frozenset({UsageOperation.SEARCH_BM25_LOCAL})),
        ))
        root = _requires(_fixture("root", terms="Requested activity"), _ref(target))
        corpus = ReviewedCorpus()
        corpus.rebuild([root, replace(target, permission=restricted)])
        self.assertTrue(corpus.search("Companion"))
        self.assertEqual(corpus.search("Requested"), ())
