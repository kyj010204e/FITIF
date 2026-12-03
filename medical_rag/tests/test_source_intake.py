"""Test the intake trust boundary with locally generated synthetic PDFs."""

import unittest
from dataclasses import fields, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import call, mock_open, patch

from pypdf import PdfWriter
from pypdf.errors import PdfReadError
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from pypdf.xmp import XmpInformation

from medical_rag.ingestion import source_intake
from medical_rag.ingestion.pdf_parser import DOCUMENT_ID, DOI, parse_pdf
from medical_rag.ingestion.review_gate import UsageOperation, UsagePermission
from medical_rag.ingestion.source_intake import (
    SOURCE_URL, VERSION, ExtractionApproval, ExtractionScope, intake_pdf,
)


def synthetic_pdf(text="Synthetic sync guide.", *, doi=DOI, pages=57, references=True):
    """Build a small in-memory fixture with the edition-specific structure."""
    with PdfWriter() as writer, BytesIO() as buffer:
        first = writer.add_blank_page(width=200, height=200)
        for _ in range(pages - 1):
            writer.add_blank_page(width=200, height=200)
        first[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({
                NameObject("/F1"): DictionaryObject({
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                }),
            }),
        })
        contents = DecodedStreamObject()
        contents.set_data(b"BT /F1 12 Tf 10 100 Td (" + text.encode("ascii") + b") Tj ET")
        first.replace_contents(contents)
        xmp = XmpInformation.create()
        xmp.dc_identifier = f"https://doi.org/{doi}"
        writer.xmp_metadata = xmp
        writer.add_outline_item("Synthetic introduction", 0)
        if references:
            writer.add_outline_item("References", 38)
        writer.write(buffer)
        return buffer.getvalue()


def synthetic_extraction_approval(data):
    now = datetime.now(timezone.utc)
    return ExtractionApproval(
        document_id=DOCUMENT_ID, doi=DOI, version=VERSION, source_url=SOURCE_URL,
        evidence_reference="synthetic-extraction-evidence", approved_by="synthetic-reviewer",
        approved_at=now - timedelta(hours=1), expires_at=now + timedelta(hours=1),
        source_file_sha256=sha256(data).hexdigest(),
        approved=True, allowed_operations=frozenset({UsageOperation.EXTRACT_LOCAL}),
        extraction_scope=ExtractionScope.FULL_DOCUMENT,
    )


class SourceIntakeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = synthetic_pdf()

    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.path = folder / "synthetic.pdf"
        self.path.write_bytes(self.data)
        self.approval = synthetic_extraction_approval(self.data)

    def test_intake_preserves_parsing_and_binds_the_independent_hash(self):
        result = intake_pdf(self.path, approval=self.approval, max_bytes=len(self.data))
        self.assertEqual(result.source_file_sha256, sha256(self.data).hexdigest())
        self.assertEqual(result.parsed, parse_pdf(self.path))
        self.assertEqual((result.document_id, result.doi, result.version, result.source_url),
                         (DOCUMENT_ID, DOI, VERSION, SOURCE_URL))
        self.assertEqual(result.extraction_evidence_reference, self.approval.evidence_reference)
        self.assertEqual(len(result.parsed.pages), 57)
        self.assertEqual(result.parsed.pages[0].text, "Synthetic sync guide.")
        self.assertEqual(result.parsed.pages[0].section_paths, (("Synthetic introduction",),))
        self.assertEqual(result.parsed.sections[-1].start_page, 39)
        self.assertEqual({f.name for f in fields(result)}, {
            "parsed", "source_file_sha256", "document_id", "doi", "version", "source_url",
            "extraction_evidence_reference",
        })

    def assert_denied_before_open(self, approval):
        with (
            patch.object(Path, "open") as open_file,
            patch.object(source_intake, "_parse_pdf_stream") as parse,
        ):
            with self.assertRaises(PermissionError):
                intake_pdf(self.path, approval=approval)
            open_file.assert_not_called()
            parse.assert_not_called()

    def test_unapproved_or_unsupported_records_are_denied_before_open(self):
        legacy = UsagePermission(DOCUMENT_ID, DOI, VERSION, "fixture", True, True, True)
        for record in (None, object(), legacy, replace(self.approval, approved=False),
                       replace(self.approval, approved="True"), replace(self.approval, revoked=True),
                       replace(self.approval, revoked=0)):
            with self.subTest(record_type=type(record).__name__):
                self.assert_denied_before_open(record)

    def test_missing_evidence_and_wrong_document_metadata_are_denied(self):
        for changes in (
            dict(approved_by=" "), dict(evidence_reference=""),
            dict(document_id="different"), dict(doi="different"), dict(version="different"),
            dict(source_url="https://example.invalid/other"),
            dict(source_file_sha256=None), dict(source_file_sha256="x" * 64),
        ):
            with self.subTest(changes=changes):
                self.assert_denied_before_open(replace(self.approval, **changes))

    def test_invalid_time_inputs_and_validity_windows_are_denied(self):
        now = datetime.now(timezone.utc)
        for changes in (
            dict(approved_at=now.replace(tzinfo=None)), dict(expires_at="tomorrow"),
            dict(approved_at=None), dict(expires_at=now - timedelta(minutes=1)),
            dict(approved_at=now + timedelta(minutes=1)),
            dict(expires_at=self.approval.approved_at),
        ):
            with self.subTest(changes=changes):
                self.assert_denied_before_open(replace(self.approval, **changes))

    def test_extraction_requires_explicit_operation_and_full_scope(self):
        for changes in (
            dict(allowed_operations=frozenset()),
            dict(allowed_operations=frozenset({UsageOperation.SEARCH_BM25_LOCAL})),
            dict(allowed_operations=frozenset({UsageOperation.CHUNK_LOCAL})),
            dict(allowed_operations=frozenset({"extract_local"})),
            dict(extraction_scope=None), dict(extraction_scope="full_document"),
            dict(extraction_scope=ExtractionScope.SELECTED_PAGES),
            dict(extraction_scope=ExtractionScope.SELECTED_PASSAGES),
        ):
            with self.subTest(changes=changes):
                self.assert_denied_before_open(replace(self.approval, **changes))

    def test_wrong_file_hash_and_empty_file_never_reach_parser(self):
        with patch.object(source_intake, "_parse_pdf_stream") as parse:
            with self.assertRaisesRegex(PermissionError, "SHA-256"):
                intake_pdf(self.path, approval=replace(self.approval, source_file_sha256="0" * 64))
            self.path.write_bytes(b"")
            with self.assertRaisesRegex(ValueError, "empty"):
                intake_pdf(self.path, approval=synthetic_extraction_approval(b""))
        parse.assert_not_called()

    def test_file_missing_and_read_failure_never_reach_parser(self):
        with patch.object(source_intake, "_parse_pdf_stream") as parse:
            with self.assertRaises(FileNotFoundError):
                intake_pdf(self.path.with_name("missing.pdf"), approval=self.approval)
            with patch.object(Path, "open") as open_file:
                open_file.return_value.__enter__.return_value.read.side_effect = OSError("fixture read")
                with self.assertRaisesRegex(OSError, "fixture read"):
                    intake_pdf(self.path, approval=self.approval)
        parse.assert_not_called()

    def test_size_limit_applies_to_read_itself(self):
        with (
            patch.object(Path, "open") as open_file,
            patch.object(source_intake, "_parse_pdf_stream") as parse,
        ):
            read = open_file.return_value.__enter__.return_value.read
            read.return_value = self.data[:9]
            with self.assertRaisesRegex(ValueError, "size limit"):
                intake_pdf(self.path, approval=self.approval, max_bytes=8)
            read.assert_called_once_with(9)
            parse.assert_not_called()

    def test_replaced_path_is_not_reopened_for_parsing(self):
        different = synthetic_pdf("Replacement content.")
        original_open = Path.open
        parser = source_intake._parse_pdf_stream
        modes = []

        def tracked_open(path, mode):
            modes.append(mode)
            return original_open(path, mode)

        def overwrite_then_parse(stream):
            with original_open(self.path, "wb") as file:
                file.write(different)
            self.assertEqual(stream.getvalue(), self.data)
            return parser(stream)

        with (
            patch.object(Path, "open", new=tracked_open),
            patch.object(source_intake, "_parse_pdf_stream", side_effect=overwrite_then_parse),
        ):
            result = intake_pdf(self.path, approval=self.approval)
        self.assertEqual(modes, ["rb"])
        self.assertEqual(self.path.read_bytes(), different)
        self.assertEqual(result.source_file_sha256, sha256(self.data).hexdigest())
        self.assertEqual(result.parsed.pages[0].text, "Synthetic sync guide.")

    def test_parse_error_and_wrong_edition_structure_are_rejected(self):
        for data, error, message in (
            (b"%PDF-1.4\nSynthetic truncated file\n", PdfReadError, ""),
            (synthetic_pdf(doi="10.0000/wrong"), ValueError, "supported"),
            (synthetic_pdf(pages=56), ValueError, "supported"),
            (synthetic_pdf(references=False), ValueError, "bookmark"),
        ):
            with self.subTest(error=error, message=message):
                self.path.write_bytes(data)
                with self.assertRaisesRegex(error, message):
                    intake_pdf(self.path, approval=synthetic_extraction_approval(data))

    def controlled_approval(self):
        class FixtureClock(datetime):
            pass

        start = FixtureClock(2026, 11, 26, 12, tzinfo=timezone.utc)
        approval = replace(self.approval, approved_at=start, expires_at=start + timedelta(seconds=2))
        self.enterContext(patch.object(source_intake, "datetime", FixtureClock))
        now = self.enterContext(patch.object(FixtureClock, "now", return_value=start))
        return approval, start, now

    def test_expiry_at_entry_prevents_open_and_parse(self):
        approval, _, now = self.controlled_approval()
        now.return_value = approval.expires_at
        self.assert_denied_before_open(approval)
        now.assert_called_once_with(timezone.utc)

    def test_expiry_during_read_prevents_parse_and_result(self):
        approval, _, now = self.controlled_approval()
        opened = mock_open()

        def read_and_expire(size):
            now.return_value = approval.expires_at + timedelta(microseconds=1)
            return self.data

        opened.return_value.read.side_effect = read_and_expire
        with (
            patch.object(Path, "open", opened),
            patch.object(source_intake, "_parse_pdf_stream", wraps=source_intake._parse_pdf_stream) as parse,
        ):
            with self.assertRaisesRegex(PermissionError, "validity period"):
                intake_pdf(self.path, approval=approval)
            parse.assert_not_called()
        opened.assert_called_once_with("rb")
        opened.return_value.read.assert_called_once_with(source_intake.MAX_SOURCE_BYTES + 1)
        self.assertEqual(now.call_args_list, [call(timezone.utc), call(timezone.utc)])

    def test_expiry_boundary_during_hashing_prevents_parse_and_result(self):
        approval, _, now = self.controlled_approval()

        def hash_and_expire(data):
            result = sha256(data)
            now.return_value = approval.expires_at
            return result

        with (
            patch.object(source_intake, "sha256", side_effect=hash_and_expire) as hash_bytes,
            patch.object(source_intake, "_parse_pdf_stream", wraps=source_intake._parse_pdf_stream) as parse,
        ):
            with self.assertRaisesRegex(PermissionError, "validity period"):
                intake_pdf(self.path, approval=approval)
            hash_bytes.assert_called_once_with(self.data)
            parse.assert_not_called()
        self.assertEqual(now.call_args_list, [call(timezone.utc), call(timezone.utc)])

    def test_valid_approval_uses_two_clock_readings_and_opens_source_once(self):
        approval, start, now = self.controlled_approval()
        original_open = Path.open
        parser = source_intake._parse_pdf_stream
        later = start + timedelta(seconds=1)
        reads = []

        def track_open(path, mode):
            self.assertEqual(now.call_count, 1)
            now.return_value = later
            reads.append((path, mode))
            return original_open(path, mode)

        def observe_parse(stream):
            self.assertEqual(now.call_args_list, [call(timezone.utc), call(timezone.utc)])
            return parser(stream)

        with (
            patch.object(Path, "open", new=track_open),
            patch.object(source_intake, "_parse_pdf_stream", side_effect=observe_parse) as parse,
        ):
            result = intake_pdf(self.path, approval=approval)
            parse.assert_called_once()
        self.assertEqual(reads, [(self.path, "rb")])
        self.assertEqual(result.source_file_sha256, sha256(self.data).hexdigest())
        self.assertEqual((result.document_id, result.doi, result.version, result.source_url),
                         (approval.document_id, approval.doi, approval.version, approval.source_url))
        self.assertEqual(result.extraction_evidence_reference, approval.evidence_reference)
        self.assertEqual(result.parsed.pages[0].text, "Synthetic sync guide.")
