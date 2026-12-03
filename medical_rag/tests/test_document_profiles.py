import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from medical_rag.ingestion.document_profiles import RightsStatus, load_document_profiles
from medical_rag.ingestion.review_gate import UsageOperation


class DocumentProfileTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.path = Path(folder) / "catalog.json"
        self.entry = {
            "document_id": "synthetic-guide",
            "edition_id": "synthetic-guide:2026",
            "title": "Synthetic Guide",
            "publisher": "Example Publisher",
            "language": "en",
            "source_kind": "pdf",
            "source_url": "https://example.org/guide",
            "topics": ["Synthetic topic"],
            "license_status": "unverified",
        }

    def load(self, *entries):
        self.path.write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")
        return load_document_profiles(self.path)

    def test_isbn_can_identify_edition_without_doi_or_url(self):
        profile, = self.load(dict(self.entry, source_url=None, electronic_isbn="978-1-4028-9462-6"))
        self.assertIsNone(profile.doi)
        self.assertEqual(profile.electronic_isbn, "978-1-4028-9462-6")
        self.assertIsNone(profile.publication_date)
        self.assertIsNone(profile.source_file_sha256)
        self.assertIsNone(profile.parser_profile)

    def test_korean_web_record_and_exact_date(self):
        profile, = self.load(dict(self.entry, source_kind="web", language="ko",
                                  title="합성 안내", publication_date="2026-01-02"))
        self.assertEqual(profile.title, "합성 안내")
        self.assertEqual(profile.year, 2026)

    def test_metadata_does_not_grant_any_operation(self):
        profile, = self.load(dict(self.entry, license_status="CC BY 4.0"))
        for operation in UsageOperation:
            self.assertIs(profile.rights_status(operation), RightsStatus.UNVERIFIED)

    def test_review_status_is_independent_for_each_operation(self):
        profile, = self.load(dict(self.entry, operation_rights={"extract_local": "pending", "embed": "denied"}))
        self.assertIs(profile.rights_status(UsageOperation.EXTRACT_LOCAL), RightsStatus.PENDING)
        self.assertIs(profile.rights_status(UsageOperation.EMBED), RightsStatus.DENIED)
        self.assertIs(profile.rights_status(UsageOperation.SEARCH_BM25_LOCAL), RightsStatus.UNVERIFIED)

    def test_rejects_approval_values_and_unknown_operations(self):
        for rights in ({"extract_local": "approved"}, {"extract_local": True}, {"unknown": "pending"}, []):
            with self.subTest(rights=rights), self.assertRaises(ValueError):
                self.load(dict(self.entry, operation_rights=rights))

    def test_duplicate_document_and_edition_ids_are_rejected(self):
        for changed in ({"edition_id": "another:2026"}, {"document_id": "another"}):
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, "Duplicate"):
                self.load(self.entry, dict(self.entry, **changed))

    def test_required_fields_and_types(self):
        for key in self.entry:
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.load({name: value for name, value in self.entry.items() if name != key})
        for changed in ({"title": 42}, {"year": True}, {"topics": "topic"}, {"language": []},
                        {"publication_date": "2026-02-30"}, {"source_url": "file:///tmp/example"}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.load(dict(self.entry, **changed))

    def test_invalid_hash_isbn_and_unpaired_parser_version(self):
        for changed in ({"source_file_sha256": "g" * 64}, {"source_file_sha256": "a" * 63},
                        {"electronic_isbn": "978-1-4028-9462-7"}, {"parser_profile": "example"}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.load(dict(self.entry, **changed))

    def test_preserves_version_correction_and_processing_profile(self):
        profile, = self.load(dict(self.entry, doi="10.1234/example", correction_doi="10.1234/correction",
                                  edition="Example edition", source_file_sha256="A" * 64,
                                  parser_profile="synthetic", parser_config_version="1"))
        self.assertEqual(profile.edition, "Example edition")
        self.assertEqual(profile.correction_doi, "10.1234/correction")
        self.assertEqual(profile.source_file_sha256, "a" * 64)
        self.assertEqual(profile.parser_config_version, "1")

    def test_duplicate_json_fields_are_rejected(self):
        self.path.write_text('[{"document_id":"one","document_id":"two"}]', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Duplicate JSON field"):
            load_document_profiles(self.path)

    def test_optional_counts_require_positive_integers(self):
        for field in ("physical_page_count", "source_file_size_bytes"):
            for value in (False, True, -1, 0, "40", 40.0):
                with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, field):
                    self.load(dict(self.entry, **{field: value}))
        profile, = self.load(dict(self.entry, physical_page_count=40, source_file_size_bytes=655558))
        self.assertEqual((profile.physical_page_count, profile.source_file_size_bytes), (40, 655558))

    def test_missing_and_null_metadata_remain_unknown(self):
        fields = ("physical_page_count", "source_file_size_bytes", "review_status", "ingestion_status")
        for row in (self.entry, dict(self.entry, **dict.fromkeys(fields))):
            profile, = self.load(row)
            self.assertTrue(all(getattr(profile, field) is None for field in fields))

    def test_review_and_ingestion_only_accept_workflow_statuses(self):
        for field in ("review_status", "ingestion_status"):
            for value in ([], True, "approved", "unknown"):
                with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, field):
                    self.load(dict(self.entry, **{field: value}))
        profile, = self.load(dict(self.entry, review_status="reviewed", ingestion_status="completed"))
        self.assertEqual((profile.review_status, profile.ingestion_status), ("reviewed", "completed"))
        self.assertIs(profile.rights_status(UsageOperation.EXTRACT_LOCAL), RightsStatus.UNVERIFIED)

    def test_version_and_edition_are_independently_validated(self):
        for version, edition in (("valid", 42), (42, "valid"), ("different", "valid")):
            with self.subTest(version=version, edition=edition), self.assertRaisesRegex(ValueError, "version|edition"):
                self.load(dict(self.entry, version=version, edition=edition))
        profile, = self.load(dict(self.entry, version="edition one", edition="edition one"))
        self.assertEqual(profile.edition, "edition one")

    def test_official_urls_require_valid_https_authority(self):
        for url in (
            "https://example.org:notaport", "https://example.org:65536", "https://example.org:0",
            "https://example.org:", "https://-example.org", "https://example..org",
            "https://127.0.0.1", "https://[v1.example]", "https://user@example.org",
            "https://example.org\\path", "https://example.org/a%ZZ", "https://example.org/\x00",
        ):
            for field in ("source_url", "license_url"):
                with self.subTest(url=url, field=field), self.assertRaisesRegex(ValueError, field):
                    self.load(dict(self.entry, **{field: url}))
        url = "https://EXAMPLE.org:443/a%20b?x=1#license"
        profile, = self.load(dict(self.entry, source_url=url))
        self.assertEqual(profile.source_url, url)

    def test_catalog_keeps_who_editions_distinct_and_unapproved(self):
        path = Path(__file__).resolve().parents[1] / "sources" / "catalog.json"
        profiles = load_document_profiles(path)
        self.assertEqual(len(profiles), 26)
        self.assertEqual(sum(profile.source_kind == "pdf" for profile in profiles), 23)
        self.assertEqual(
            {profile.document_id for profile in profiles if profile.source_kind == "web"},
            {"kdca-healthinfo-5305", "kdca-healthinfo-6900", "kdca-healthinfo-3388"},
        )
        by_id = {profile.document_id: profile for profile in profiles}
        guideline = by_id["who-physical-activity-sedentary-behaviour-2020"]
        toolkit = by_id["who-physical-activity-older-people-toolkit-2023"]
        self.assertNotEqual(guideline.edition_id, toolkit.edition_id)
        self.assertEqual((guideline.year, toolkit.year), (2020, 2023))
        self.assertEqual((toolkit.electronic_isbn, toolkit.print_isbn),
                         ("978-92-4-007664-8", "978-92-4-007665-5"))
        self.assertEqual(toolkit.priority, "high")
        self.assertEqual(toolkit.source_file_sha256,
                         "1972c6b2c97a13571d8512e2dc20d412bed3f6dd947a692c5d328df6a25885dd")
        for profile in (guideline, toolkit):
            for operation in UsageOperation:
                self.assertIs(profile.rights_status(operation), RightsStatus.UNVERIFIED)
        rows = {row["document_id"]: row for row in json.loads(path.read_text(encoding="utf-8"))}
        self.assertNotEqual(rows[guideline.document_id]["evidence_role"],
                            rows[toolkit.document_id]["evidence_role"])
        self.assertEqual(rows[toolkit.document_id]["physical_page_count"], 40)
        self.assertEqual(rows[toolkit.document_id]["source_file_size_bytes"], 655558)
