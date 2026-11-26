"""Regression tests for chunking invented, in-memory source text."""

import unittest
from dataclasses import fields, replace

from medical_rag.ingestion.chunker import Chunk, TextBlock, chunk_text


class ChunkerTests(unittest.TestCase):
    def setUp(self):
        self.block = TextBlock(
            document_id="synthetic-garden",
            doi="10.0000/synthetic-garden",
            version="fixture-v1",
            section_path=("Garden", "Paths"),
            pdf_page=3,
            text="A paper lantern hangs above the garden gate.",
            review_approved=True,
        )
        # Each sentence has 11 short words or numbers plus a period.
        self.sentences = [
            f"Sample {index} has several simple words to mark this fictional sentence."
            for index in range(100)
        ]
        self.long_block = replace(self.block, text=" ".join(self.sentences))

    def test_empty_input_and_blank_text_produce_no_chunks(self):
        self.assertEqual(chunk_text([]), ())
        self.assertEqual(chunk_text([replace(self.block, text=" \n\t ")]), ())

    def test_short_single_section_forms_one_chunk(self):
        (chunk,) = chunk_text([self.block])
        self.assertEqual(chunk.text, self.block.text)
        self.assertEqual(chunk.section_path, self.block.section_path)

    def test_long_section_splits_into_multiple_chunks(self):
        chunks = chunk_text([self.long_block])
        self.assertGreater(len(chunks), 1)
        self.assertEqual(chunks[0].section_path, self.block.section_path)
        self.assertTrue(chunks[-1].text.endswith(self.sentences[-1]))

    def test_normal_sentences_are_not_cut_mid_sentence(self):
        chunks = chunk_text([self.long_block])
        for chunk in chunks:
            with self.subTest(chunk=chunk.chunk_id):
                self.assertTrue(chunk.text.endswith("."))
                for sentence in chunk.text.split(". ")[:-1]:
                    self.assertIn(sentence + ".", self.sentences)
                self.assertIn(chunk.text.split(". ")[-1], self.sentences)

    def test_adjacent_chunks_share_the_exact_expected_sentences(self):
        first, second, third = chunk_text([self.long_block])
        self.assertEqual(first.text, " ".join(self.sentences[:50]))
        self.assertEqual(second.text, " ".join(self.sentences[44:94]))
        self.assertEqual(third.text, " ".join(self.sentences[88:]))

    def test_overlap_does_not_cross_a_section_boundary(self):
        next_section = replace(
            self.block, section_path=("Garden", "Ponds"), text="A toy boat crosses the pond."
        )
        original = chunk_text([self.long_block])
        chunks = chunk_text([self.long_block, next_section])
        self.assertEqual(chunks[:-1], original)
        self.assertEqual(chunks[-1].text, next_section.text)
        self.assertEqual(chunks[-1].section_path, next_section.section_path)

    def test_documents_with_the_same_section_path_stay_separate(self):
        other = replace(self.block, document_id="synthetic-courtyard", text="The courtyard is quiet.")
        first, second = chunk_text([self.block, other])
        self.assertEqual((first.document_id, first.text), (self.block.document_id, self.block.text))
        self.assertEqual((second.document_id, second.text), (other.document_id, other.text))

    def test_document_metadata_is_preserved(self):
        (chunk,) = chunk_text([self.block])
        self.assertEqual(
            (chunk.document_id, chunk.doi, chunk.version, chunk.section_path),
            (self.block.document_id, self.block.doi, self.block.version, self.block.section_path),
        )

    def test_chunk_retains_start_and_end_pdf_pages(self):
        next_page = replace(self.block, pdf_page=4, text="A cardboard owl sits on a bench.")
        (chunk,) = chunk_text([self.block, next_page])
        self.assertEqual((chunk.pdf_page_start, chunk.pdf_page_end), (3, 4))
        self.assertEqual(chunk.text, f"{self.block.text}\n\n{next_page.text}")

    def test_unapproved_body_is_rejected(self):
        with self.assertRaises(ValueError):
            chunk_text([self.block, replace(self.block, review_approved=False)])

    def test_non_body_blocks_are_excluded_even_if_approved(self):
        for kind in ("table", "figure", "visual_review", "references"):
            with self.subTest(kind=kind):
                extra = replace(self.block, content_kind=kind, text="An excluded synthetic sample.")
                self.assertEqual(chunk_text([extra, self.block]), chunk_text([self.block]))

    def test_repeated_runs_produce_the_same_ids_and_content(self):
        first = chunk_text([self.long_block])
        second = chunk_text(iter([self.long_block]))
        self.assertEqual(first, second)

    def test_ids_distinguish_locations_documents_and_repeated_chunks(self):
        (original,) = chunk_text([self.block])
        for change in (
            {"pdf_page": 4},
            {"section_path": ("Garden", "Gates")},
            {"document_id": "synthetic-courtyard"},
        ):
            with self.subTest(change=change):
                (different,) = chunk_text([replace(self.block, **change)])
                self.assertNotEqual(original.chunk_id, different.chunk_id)
        chunks = chunk_text([self.long_block, replace(self.block, section_path=("Break",)), self.long_block])
        self.assertEqual(len({chunk.chunk_id for chunk in chunks}), len(chunks))

    def test_token_count_is_exposed_as_an_estimate(self):
        (chunk,) = chunk_text([replace(self.block, text="가나 lantern!")])
        self.assertEqual(chunk.token_count_estimated, 4)
        self.assertTrue(all(item.token_count_estimated >= 0 for item in chunk_text([self.long_block])))
        self.assertEqual(
            {field.name for field in fields(Chunk) if field.name.startswith("token_count")},
            {"token_count_estimated"},
        )

    def test_source_order_is_preserved_after_removing_overlap(self):
        first, second, third = chunk_text([self.long_block])
        overlap_text = " ".join(self.sentences[:6])
        overlap_length = len(overlap_text.split())
        reconstructed = first.text.split() + second.text.split()[overlap_length:]
        reconstructed += third.text.split()[overlap_length:]
        self.assertEqual(reconstructed, self.long_block.text.split())

    def test_size_and_overlap_targets_hold_when_paragraphs_allow_it(self):
        text = "\n\n".join(
            " ".join(self.sentences[start:end]) for start, end in ((0, 36), (36, 72), (72, 100))
        )
        chunks = chunk_text([replace(self.block, text=text)])
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(400 <= chunk.token_count_estimated <= 600 for chunk in chunks[:-1]))
        self.assertLessEqual(chunks[-1].token_count_estimated, 600)
        self.assertEqual(chunks[0].text, " ".join(self.sentences[:36]))
        self.assertTrue(chunks[1].text.startswith(" ".join(self.sentences[30:36]) + "\n\n"))
        for previous, current in zip(chunks, chunks[1:]):
            left = previous.text.split()
            right = current.text.split()
            shared_words = max(
                size for size in range(min(len(left), len(right)) + 1)
                if left[len(left) - size:] == right[:size]
            )
            self.assertEqual(shared_words % 11, 0)
            estimated_overlap = shared_words // 11 * 12
            self.assertGreaterEqual(estimated_overlap, 50)
            self.assertLessEqual(estimated_overlap, 80)
