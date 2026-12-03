import unittest
from dataclasses import replace

from medical_rag.ingestion.document_profiles import RightsStatus, _profile
from medical_rag.ingestion.parser_profiles import resolve_parser_profile
from medical_rag.ingestion.review_gate import UsageOperation


class ParserProfileTests(unittest.TestCase):
    def setUp(self):
        document_id = "ada-easd-type2-diabetes-consensus-2026-diabetologia"
        self.document = _profile({
            "document_id": document_id,
            "edition_id": f"{document_id}:vor-2026-10-02",
            "title": "Synthetic profile selection fixture",
            "publisher": "Example Publisher",
            "source_kind": "pdf",
            "language": "en",
            "doi": "10.1007/s00125-026-06855-7",
            "topics": ["Synthetic topic"],
            "license_status": "unverified",
            "parser_profile": "ada-easd-diabetologia-2026",
            "parser_config_version": "1",
        })

    def test_resolves_legacy_settings_without_granting_rights(self):
        settings = resolve_parser_profile(self.document)
        self.assertEqual((settings.identifier_kind, settings.identifier),
                         ("doi", "10.1007/s00125-026-06855-7"))
        self.assertEqual(settings.physical_page_count, 57)
        self.assertEqual(settings.required_references_bookmark, ("References", 39))
        self.assertIs(self.document.rights_status(UsageOperation.EXTRACT_LOCAL), RightsStatus.UNVERIFIED)

    def test_preserves_legacy_page_classification(self):
        settings = resolve_parser_profile(self.document)
        visual_pages = {3, 6, 7, 8, 9, 11, 12, 13, 21, 32, 35}
        self.assertEqual({n for n in range(1, 58) if settings.classify_page(n) == "visual_review"},
                         visual_pages)
        self.assertEqual({n for n in range(1, 58) if settings.classify_page(n) == "references"},
                         set(range(39, 58)))
        self.assertEqual(settings.classify_page(38), "body")
        self.assertEqual(dict(settings.page_review_reasons)[39], "references_boundary")
        for invalid in (0, 58, True, "10"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                settings.classify_page(invalid)

    def test_rejects_missing_unknown_and_malformed_registry_keys(self):
        for key in ((None, None), (self.document.parser_profile, None), ("unknown", "1"),
                    (self.document.parser_profile, "2"), (self.document.parser_profile, True),
                    ([], "1"), ("", "1")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                resolve_parser_profile(replace(self.document, parser_profile=key[0], parser_config_version=key[1]))

    def test_rejects_profile_reuse_for_a_different_document(self):
        for changes in (dict(document_id="other"), dict(edition_id="other:v1"), dict(language="ko"),
                        dict(doi=None, electronic_isbn="978-1-4028-9462-6"), dict(doi="10.1234/other"),
                        dict(physical_page_count=40), dict(physical_page_count=True), dict(source_kind="web")):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                resolve_parser_profile(replace(self.document, **changes))

    def test_allows_optional_page_count_when_it_matches(self):
        expected = resolve_parser_profile(self.document)
        self.assertIs(resolve_parser_profile(replace(self.document, physical_page_count=57)), expected)
