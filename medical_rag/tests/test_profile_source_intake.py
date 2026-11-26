"""Check profile intake with generated PDFs and synthetic approval records."""

import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pypdf import PageObject

from medical_rag.ingestion import parser_profiles, source_intake
from medical_rag.ingestion.document_profiles import _profile
from medical_rag.ingestion.parser_profiles import ADA_EASD_PROFILE
from medical_rag.ingestion.review_gate import UsageOperation
from medical_rag.ingestion.source_intake import (
    ExtractionScope, ProfileExtractionApproval, intake_profile_pdf,
)
from medical_rag.tests.test_profile_pdf_parser import _FIRST, _SECOND, _pdf
from medical_rag.tests.test_source_intake import synthetic_pdf


class ProfileSourceIntakeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = synthetic_pdf()

    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "synthetic.pdf"
        self.path.write_bytes(self.data)
        profile = ADA_EASD_PROFILE
        self.document = _profile({
            "document_id": profile.document_id, "edition_id": profile.edition_id,
            "title": "Synthetic fixture", "publisher": "Example Publisher",
            "language": "en", "source_kind": "pdf", "doi": profile.identifier,
            "source_url": "https://example.org/fixture", "topics": ["Synthetic topic"],
            "license_status": "CC BY 4.0", "parser_profile": profile.profile_id,
            "parser_config_version": profile.config_version,
            "source_file_sha256": sha256(self.data).hexdigest(),
        })
        now = datetime.now(timezone.utc)
        self.approval = ProfileExtractionApproval(
            document_id=profile.document_id, edition_id=profile.edition_id,
            identifier_kind=profile.identifier_kind, identifier=profile.identifier,
            source_url=self.document.source_url, evidence_reference="synthetic evidence",
            approved_by="synthetic reviewer", approved_at=now - timedelta(hours=1),
            expires_at=now + timedelta(hours=1), source_file_sha256=self.document.source_file_sha256,
            approved=True, allowed_operations=frozenset({UsageOperation.EXTRACT_LOCAL}),
            extraction_scope=ExtractionScope.FULL_DOCUMENT,
        )

    def intake(self, **changes):
        options = {"document": self.document, "approval": self.approval}
        return intake_profile_pdf(self.path, **(options | changes))

    def assert_denied_before_open(self, error=PermissionError, **changes):
        with patch.object(Path, "open") as opened, patch.object(source_intake, "parse_pdf_stream") as parser:
            with self.assertRaises(error):
                self.intake(**changes)
            opened.assert_not_called()
            parser.assert_not_called()

    def test_missing_unapproved_revoked_and_wrong_operation_are_denied(self):
        approvals = (
            None, replace(self.approval, approved=False), replace(self.approval, revoked=True),
            replace(self.approval, approved="True"), replace(self.approval, allowed_operations=frozenset()),
            replace(self.approval, evidence_reference=" "), replace(self.approval, approved_by=""),
        )
        for approval in approvals:
            with self.subTest(approval=approval):
                self.assert_denied_before_open(approval=approval)

    def test_expired_future_and_naive_approvals_are_denied(self):
        now = datetime.now(timezone.utc)
        for change in (dict(expires_at=now), dict(approved_at=now + timedelta(minutes=1)),
                       dict(approved_at=now.replace(tzinfo=None))):
            with self.subTest(change=change):
                self.assert_denied_before_open(approval=replace(self.approval, **change))

    def test_approval_is_bound_to_document_edition_identity_source_and_hash(self):
        for change in (dict(document_id="other"), dict(edition_id="other:edition"),
                       dict(identifier="10.1234/other"), dict(identifier_kind="electronic_isbn"),
                       dict(source_url="https://example.org/other"), dict(source_file_sha256="a" * 64),
                       dict(source_file_sha256="not a digest")):
            with self.subTest(change=change):
                self.assert_denied_before_open(approval=replace(self.approval, **change))
        self.assert_denied_before_open(document=replace(self.document, source_url=None))

    def test_unregistered_parser_is_denied_before_file_access(self):
        self.assert_denied_before_open(
            ValueError, document=replace(self.document, parser_config_version="unregistered"),
        )

    def test_file_hash_mismatch_and_read_limit_prevent_parsing(self):
        with patch.object(source_intake, "parse_pdf_stream") as parser:
            with self.assertRaisesRegex(ValueError, "size limit"):
                self.intake(max_bytes=len(self.data) - 1)
            self.path.write_bytes(self.data + b"diff")
            with self.assertRaisesRegex(PermissionError, "SHA-256"):
                self.intake()
            parser.assert_not_called()

    def test_catalog_size_is_checked_against_the_hashed_snapshot(self):
        self.assert_denied_before_open(ValueError, document=replace(self.document, source_file_size_bytes=True))
        with patch.object(source_intake, "parse_pdf_stream") as parser:
            with self.assertRaisesRegex(ValueError, "size does not match"):
                self.intake(document=replace(self.document, source_file_size_bytes=len(self.data) + 1))
            parser.assert_not_called()
        self.assertEqual(self.intake(
            document=replace(self.document, source_file_size_bytes=len(self.data)), page_numbers=(1,),
        ).physical_pages, (1,))

    def test_replaced_path_during_hashing_does_not_change_the_parser_input(self):
        def replace_source(snapshot):
            self.path.write_bytes(b"replacement")
            return sha256(snapshot)

        with patch.object(source_intake, "sha256", side_effect=replace_source):
            result = self.intake(page_numbers=(1,))
        self.assertEqual(result.source_file_sha256, sha256(self.data).hexdigest())
        self.assertIn("Synthetic sync guide.", result.parsed.pages[0].text)
        self.assertEqual(self.path.read_bytes(), b"replacement")

    def test_full_intake_keeps_evidence_and_uses_one_snapshot(self):
        original_open = Path.open
        opened = []
        real_parse = source_intake.parse_pdf_stream

        def observe_open(path, *args, **kwargs):
            opened.append(path)
            return original_open(path, *args, **kwargs)

        def observe_parse(stream, **kwargs):
            self.assertEqual(stream.getvalue(), self.data)
            return real_parse(stream, **kwargs)

        with patch.object(Path, "open", new=observe_open), patch.object(
            source_intake, "parse_pdf_stream", side_effect=observe_parse,
        ):
            result = self.intake()
        self.assertEqual(opened, [self.path])
        self.assertEqual(result.physical_pages, tuple(range(1, 58)))
        self.assertEqual(result.source_file_sha256, sha256(self.data).hexdigest())
        self.assertEqual((result.document_id, result.edition_id, result.identifier_kind,
                          result.identifier, result.source_url, result.extraction_evidence_reference),
                         (self.approval.document_id, self.approval.edition_id, self.approval.identifier_kind,
                          self.approval.identifier, self.approval.source_url, self.approval.evidence_reference))

    def test_partial_grant_only_extracts_selected_physical_pages(self):
        approval = replace(self.approval, extraction_scope=ExtractionScope.SELECTED_PAGES,
                           allowed_pages=(39, 3, 1))
        actual = []

        def observe(page):
            actual.append(page.page_number)
            return "Synthetic selected page"

        for request, expected in ((None, (1, 3, 39)), ((39, 1), (1, 39))):
            with self.subTest(request=request), patch.object(PageObject, "extract_text", new=observe):
                actual.clear()
                result = self.intake(approval=approval, page_numbers=request)
                self.assertEqual(result.physical_pages, expected)
                self.assertEqual(actual, [number - 1 for number in expected])

    def test_partial_violation_and_malformed_grants_are_denied_before_open(self):
        approval = replace(self.approval, extraction_scope=ExtractionScope.SELECTED_PAGES,
                           allowed_pages=(1, 3))
        self.assert_denied_before_open(approval=approval, page_numbers=(1, 2))
        for request in ((1, 58), (1, 1), (True,), (), "1"):
            with self.subTest(request=request):
                self.assert_denied_before_open(ValueError, approval=approval, page_numbers=request)
        for pages in ((), (1, 58), (1, 1), (True,), [1]):
            with self.subTest(pages=pages):
                self.assert_denied_before_open(approval=replace(approval, allowed_pages=pages))
        self.assert_denied_before_open(approval=replace(self.approval, allowed_pages=(1,)))
        self.assert_denied_before_open(approval=replace(approval, extraction_scope=ExtractionScope.SELECTED_PASSAGES))

    def test_expiry_after_snapshot_is_rechecked_before_parser(self):
        class Clock(datetime):
            ticks = iter((self.approval.approved_at, self.approval.expires_at))

            @classmethod
            def now(cls, tz=None):
                return next(cls.ticks)

        approval = replace(
            self.approval,
            approved_at=Clock.fromtimestamp(self.approval.approved_at.timestamp(), timezone.utc),
            expires_at=Clock.fromtimestamp(self.approval.expires_at.timestamp(), timezone.utc),
        )
        with patch.object(source_intake, "datetime", Clock), patch.object(
            source_intake, "_read_snapshot", wraps=source_intake._read_snapshot,
        ) as read, patch.object(source_intake, "parse_pdf_stream") as parser:
            with self.assertRaisesRegex(PermissionError, "validity period"):
                self.intake(approval=approval)
            read.assert_called_once()
            parser.assert_not_called()

    def test_registered_synthetic_isbn_document_does_not_require_doi(self):
        data = _pdf(_FIRST, _SECOND, metadata={"/ElectronicISBN": "9781402894626"}).getvalue()
        self.path.write_bytes(data)
        profile = replace(
            ADA_EASD_PROFILE, profile_id="synthetic-isbn", document_id="synthetic-isbn",
            edition_id="synthetic-isbn:1", identifier_kind="electronic_isbn",
            identifier="978-1-4028-9462-6", physical_page_count=2,
            required_references_bookmark=None, page_review_reasons=(), page_region_kinds=(), columns=1,
        )
        digest = sha256(data).hexdigest()
        document = replace(self.document, document_id=profile.document_id, edition_id=profile.edition_id,
                           doi=None, electronic_isbn=profile.identifier, parser_profile=profile.profile_id,
                           source_file_sha256=digest)
        approval = replace(self.approval, document_id=profile.document_id, edition_id=profile.edition_id,
                           identifier_kind=profile.identifier_kind, identifier="9781402894626",
                           source_file_sha256=digest)
        registry = {(profile.profile_id, profile.config_version): profile}
        with patch.object(parser_profiles, "_PROFILES", registry):
            result = self.intake(document=document, approval=approval, page_numbers=(2,))
        self.assertEqual((result.identifier_kind, result.identifier, result.physical_pages),
                         ("electronic_isbn", profile.identifier, (2,)))
        self.assertIsNone(result.parsed.doi)
