"""Exercise the common parser on generated, non-medical PDFs."""

import unittest
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from unittest.mock import patch

from pypdf import PageObject, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from pypdf.xmp import XmpInformation

from medical_rag.ingestion.parser_profiles import ParserProfile
from medical_rag.ingestion.pdf_parser import parse_pdf_stream


def _stream(data: bytes) -> DecodedStreamObject:
    result = DecodedStreamObject()
    result.set_data(data)
    return result


def _pdf(*contents, metadata=None, xmp_id=None, bookmarks=(), korean=False):
    output = BytesIO()
    with PdfWriter() as writer:
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        if korean:
            font[NameObject("/ToUnicode")] = writer._add_object(_stream(
                b"begincmap\n1 begincodespacerange\n<00> <FF>\nendcodespacerange\n"
                b"2 beginbfchar\n<41> <D55C>\n<42> <AE00>\nendbfchar\nendcmap"
            ))
        for content in contents:
            page = writer.add_blank_page(width=500, height=600)
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
            })
            page.replace_contents(_stream(content))
        if metadata:
            writer.add_metadata(metadata)
        if xmp_id:
            xmp = XmpInformation.create()
            xmp.dc_identifier = xmp_id
            writer.xmp_metadata = xmp
        for title, number in bookmarks:
            writer.add_outline_item(title, number - 1)
        writer.write(output)
    output.seek(0)
    return output


_FIRST = b"BT /F1 12 Tf 20 550 Td (First page) Tj ET"
_SECOND = b"BT /F1 12 Tf 20 550 Td (Second page) Tj ET"
_THIRD = b"BT /F1 12 Tf 20 550 Td (Third page) Tj ET"


class ProfilePdfParserTests(unittest.TestCase):
    def setUp(self):
        self.profile = ParserProfile(
            profile_id="synthetic", config_version="1", document_id="synthetic-guide",
            edition_id="synthetic-guide:1", language="en", identifier_kind="doi",
            identifier="10.1234/synthetic", physical_page_count=3,
            required_references_bookmark=None, page_review_reasons=(), columns=1,
        )

    def test_extracts_english_doi_document_with_raw_offsets(self):
        result = parse_pdf_stream(_pdf(_FIRST, _SECOND, _THIRD, xmp_id="https://doi.org/10.1234/Synthetic"),
                                  profile=self.profile)
        self.assertEqual((result.document_id, result.edition_id, result.identifier_kind, result.doi),
                         ("synthetic-guide", "synthetic-guide:1", "doi", "10.1234/synthetic"))
        self.assertEqual([p.page_number for p in result.pages], [1, 2, 3])
        page = result.pages[0]
        region, = page.regions
        self.assertEqual((region.kind, page.text[region.start:region.end]), ("body", "First page"))
        self.assertIn("reading_order_unverified", page.review_reasons)
        self.assertFalse(result.reading_order_verified)
        self.assertFalse(page.embedding_approved)

    def test_extracts_korean_unicode_with_isbn_and_no_doi(self):
        profile = replace(self.profile, language="ko", identifier_kind="electronic_isbn",
                          identifier="978-1-4028-9462-6", physical_page_count=1)
        result = parse_pdf_stream(_pdf(b"BT /F1 12 Tf 20 550 Td (AB) Tj ET",
                                       metadata={"/ElectronicISBN": "9781402894626"}, korean=True),
                                  profile=profile)
        self.assertIsNone(result.doi)
        self.assertEqual(result.identifier, "978-1-4028-9462-6")
        self.assertEqual(result.pages[0].text, "\ud55c\uae00")

    def test_missing_isbn_requires_the_exact_verified_snapshot(self):
        stream = _pdf(_FIRST)
        profile = replace(self.profile, identifier_kind="electronic_isbn",
                          identifier="978-1-4028-9462-6", physical_page_count=1,
                          verified_source_sha256=sha256(stream.getvalue()).hexdigest())
        result = parse_pdf_stream(stream, profile=profile)
        self.assertEqual(result.identifier, profile.identifier)
        for invalid_stream, settings in (
            (_pdf(_SECOND), profile),
            (_pdf(_FIRST), replace(profile, verified_source_sha256=None)),
        ):
            with patch.object(PageObject, "extract_text") as extract, self.assertRaises(ValueError):
                parse_pdf_stream(invalid_stream, profile=settings)
            extract.assert_not_called()

    def test_pinned_bytes_do_not_override_a_conflicting_embedded_isbn(self):
        stream = _pdf(_FIRST, metadata={"/ElectronicISBN": "9789240076648"})
        profile = replace(self.profile, identifier_kind="electronic_isbn",
                          identifier="978-1-4028-9462-6", physical_page_count=1,
                          verified_source_sha256=sha256(stream.getvalue()).hexdigest())
        with patch.object(PageObject, "extract_text") as extract:
            with self.assertRaises(ValueError):
                parse_pdf_stream(stream, profile=profile)
            extract.assert_not_called()

    def test_selected_pages_skip_text_extraction_and_keep_prior_section(self):
        stream = _pdf(_FIRST, _SECOND, _THIRD, xmp_id=self.profile.identifier,
                      bookmarks=(("Earlier section", 1),))
        original = PageObject.extract_text
        extracted = []

        def observe(page):
            text = original(page)
            extracted.append(text)
            return text

        with patch.object(PageObject, "extract_text", new=observe):
            result = parse_pdf_stream(stream, profile=self.profile, page_numbers=(3, 2))
        self.assertEqual(extracted, ["Second page", "Third page"])
        self.assertEqual([p.page_number for p in result.pages], [2, 3])
        self.assertEqual(result.pages[0].section_paths, (("Earlier section",),))

    def test_layout_preview_uses_only_selected_pages_and_preserves_raw_text(self):
        profile = replace(self.profile, layout_preview=True)
        original = PageObject.extract_text
        extracted = []

        def observe(page, **kwargs):
            text = original(page, **kwargs)
            extracted.append((page.page_number, kwargs.get("extraction_mode")))
            return text

        with patch.object(PageObject, "extract_text", new=observe):
            result = parse_pdf_stream(
                _pdf(_FIRST, _SECOND, _THIRD, xmp_id=profile.identifier),
                profile=profile, page_numbers=(2,),
            )
        self.assertEqual(extracted, [(1, None), (1, "layout")])
        page, = result.pages
        self.assertEqual(page.text, "Second page")
        self.assertEqual(page.layout_preview.text, "Second page")
        self.assertFalse(result.reading_order_verified)

    def test_invalid_entire_selection_is_rejected_before_extracting(self):
        for selection in ((1, 4), (1, 1), (), (1, True), (1, 2.0), "12", b"12"):
            with self.subTest(selection=selection), patch.object(PageObject, "extract_text") as extract:
                with self.assertRaises(ValueError):
                    parse_pdf_stream(_pdf(_FIRST, _SECOND, _THIRD, xmp_id=self.profile.identifier),
                                     profile=self.profile, page_numbers=selection)
                extract.assert_not_called()

    def test_page_count_and_bookmark_mismatches_are_rejected(self):
        profile = replace(self.profile, required_references_bookmark=("Sources", 3))
        for contents, bookmarks in (((_FIRST,), ()), ((_FIRST, _SECOND, _THIRD), (("Sources", 2),))):
            with self.subTest(bookmarks=bookmarks), patch.object(PageObject, "extract_text") as extract:
                with self.assertRaises(ValueError):
                    parse_pdf_stream(_pdf(*contents, xmp_id=self.profile.identifier, bookmarks=bookmarks),
                                     profile=profile)
                extract.assert_not_called()

    def test_missing_conflicting_and_wrong_identifier_type_are_rejected(self):
        for metadata, xmp_id in (({}, None), ({"/DOI": "10.1234/other"}, self.profile.identifier),
                                 ({"/ISBN": "978-1-4028-9462-6"}, None)):
            with self.subTest(metadata=metadata), patch.object(PageObject, "extract_text") as extract:
                with self.assertRaises(ValueError):
                    parse_pdf_stream(_pdf(_FIRST, _SECOND, _THIRD, metadata=metadata, xmp_id=xmp_id),
                                     profile=self.profile)
                extract.assert_not_called()

    def test_two_columns_are_held_for_review_without_reordering(self):
        profile = replace(self.profile, physical_page_count=1, columns=2)
        content = (b"BT /F1 12 Tf 1 0 0 1 270 550 Tm (Right column) Tj "
                   b"1 0 0 1 20 550 Tm (Left column) Tj ET")
        page, = parse_pdf_stream(_pdf(content, xmp_id=self.profile.identifier), profile=profile).pages
        self.assertLess(page.text.index("Right column"), page.text.index("Left column"))
        self.assertEqual(page.content_kind, "visual_review")
        self.assertIn("multi_column_or_unknown_layout", page.review_reasons)

    def test_region_hints_keep_mixed_content_and_offsets_for_review(self):
        mixed = (b"BT /F1 12 Tf 20 550 Td (Main content) Tj 0 -20 Td (Table 1 caption) Tj "
                 b"0 -20 Td (Uncertain continuation) Tj 0 -20 Td (Footnote: note) Tj ET")
        profile = replace(self.profile, physical_page_count=4, required_references_bookmark=("Sources", 4),
                          page_region_kinds=((2, "table"), (3, "figure")))
        pages = parse_pdf_stream(
            _pdf(mixed, _SECOND, _THIRD, _FIRST, xmp_id=self.profile.identifier, bookmarks=(("Sources", 4),)),
            profile=profile,
        ).pages
        self.assertEqual([region.kind for region in pages[0].regions], ["body", "caption", "unknown", "footnote"])
        self.assertEqual([page.regions[0].kind for page in pages[1:]], ["table", "figure", "references"])
        self.assertEqual([page.content_kind for page in pages], ["visual_review"] * 3 + ["references"])
        for page in pages:
            self.assertEqual("".join(page.text[region.start:region.end] for region in page.regions), page.text)
