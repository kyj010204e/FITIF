"""Regression tests using only generated, non-medical PDF fixtures."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pypdf import PageObject, PdfWriter
from pypdf.errors import PdfReadError
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from pypdf.xmp import XmpInformation

from medical_rag.ingestion.pdf_parser import parse_pdf


class PdfParserTests(unittest.TestCase):
    DOCUMENT_ID = "ada-easd-type2-diabetes-consensus-2026-diabetologia"
    DOI = "10.1007/s00125-026-06855-7"

    @classmethod
    def setUpClass(cls):
        directory = Path(cls.enterClassContext(TemporaryDirectory()))
        cls.pdf_path = directory / "synthetic.pdf"
        cls.missing_path = directory / "missing.pdf"
        cls.corrupt_path = directory / "corrupt.pdf"
        cls.corrupt_path.write_bytes(b"%PDF-1.4\nSynthetic truncated file\n")

        with PdfWriter() as writer:
            # Match the supported layout with one text page and blank placeholders.
            first_page = writer.add_blank_page(width=200, height=200)
            for _ in range(56):
                writer.add_blank_page(width=200, height=200)

            font = DictionaryObject({
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            })
            first_page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
            })
            contents = DecodedStreamObject()
            contents.set_data(b"BT /F1 12 Tf 10 100 Td (Synthetic sample) Tj ET")
            first_page.replace_contents(contents)

            xmp = XmpInformation.create()
            xmp.dc_identifier = f"https://doi.org/{cls.DOI}"
            writer.xmp_metadata = xmp
            root = writer.add_outline_item("Synthetic root", 0)
            writer.add_outline_item("Synthetic section", 1, parent=root)
            writer.add_outline_item("References", 38, parent=root)
            writer.write(cls.pdf_path)

        cls.result = parse_pdf(cls.pdf_path)

    def test_physical_pages_are_numbered_from_one(self):
        self.assertEqual([page.page_number for page in self.result.pages], list(range(1, 58)))

    def test_page_count_matches_synthetic_pdf(self):
        self.assertEqual(len(self.result.pages), 57)

    def test_bookmark_titles_start_pages_and_hierarchy_are_preserved(self):
        self.assertEqual(
            [(section.title, section.start_page, section.section_path)
             for section in self.result.sections],
            [
                ("Synthetic root", 1, ("Synthetic root",)),
                ("Synthetic section", 2, ("Synthetic root", "Synthetic section")),
                ("References", 39, ("Synthetic root", "References")),
            ],
        )
        self.assertIn(("Synthetic root", "Synthetic section"), self.result.pages[1].section_paths)

    def test_document_id_and_doi_are_preserved(self):
        self.assertEqual(self.result.document_id, self.DOCUMENT_ID)
        self.assertEqual(self.result.doi, self.DOI)

    def test_printed_page_numbers_remain_unknown(self):
        self.assertTrue(all(page.printed_page_number is None for page in self.result.pages))

    def test_text_page_succeeds_and_blank_page_is_flagged(self):
        text_page, blank_page = self.result.pages[:2]
        self.assertEqual(text_page.text.strip(), "Synthetic sample")
        self.assertEqual(text_page.text_length, len("Syntheticsample"))
        self.assertFalse(text_page.extraction_failed)
        self.assertEqual(blank_page.text_length, 0)
        self.assertTrue(blank_page.extraction_failed)
        self.assertIn("no_text_extracted", blank_page.review_reasons)

    def test_page_extraction_error_is_flagged_and_parsing_continues(self):
        extract_text = PageObject.extract_text

        def fail_first_page(page):
            if "Synthetic sample" in extract_text(page):
                raise PdfReadError("Synthetic extraction error")
            return ""

        with patch.object(PageObject, "extract_text", new=fail_first_page):
            result = parse_pdf(self.pdf_path)

        self.assertEqual(len(result.pages), 57)
        first = result.pages[0]
        self.assertTrue(first.extraction_failed)
        self.assertEqual(first.text, "")
        self.assertEqual(first.text_length, 0)
        self.assertIn("no_text_extracted", first.review_reasons)

    def test_unreviewed_pages_are_never_approved_for_embedding(self):
        self.assertFalse(self.result.reading_order_verified)
        self.assertFalse(any(page.embedding_approved for page in self.result.pages))
        self.assertEqual(self.result.pages[0].content_kind, "body")
        self.assertEqual(self.result.pages[2].content_kind, "visual_review")
        self.assertEqual(self.result.pages[38].content_kind, "references")

    def test_missing_path_raises_file_not_found(self):
        with self.assertRaises(FileNotFoundError):
            parse_pdf(self.missing_path)

    def test_corrupt_pdf_raises_pdf_read_error(self):
        with self.assertRaises(PdfReadError):
            parse_pdf(self.corrupt_path)
