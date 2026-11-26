"""Bind authorized local PDF intake to the exact bytes passed to the parser."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from .document_profiles import DocumentProfile, _url
from .parser_profiles import ParserProfile, resolve_parser_profile
from .pdf_parser import (
    DOCUMENT_ID, DOI, ParsedPdf, _normalize_identifier, _parse_pdf_stream,
    _selected_pages, parse_pdf_stream,
)
from .review_gate import UsageOperation, _is_sha256


VERSION = "Diabetologia version of record (2026-10-02)"
SOURCE_URL = "https://link.springer.com/article/10.1007/s00125-026-06855-7"
MAX_SOURCE_BYTES = 32 * 1024 * 1024


class ExtractionScope(StrEnum):
    FULL_DOCUMENT = "full_document"
    SELECTED_PAGES = "selected_pages"
    SELECTED_PASSAGES = "selected_passages"


@dataclass(frozen=True)
class ExtractionApproval:
    """A trusted operator's decision, whose underlying rights are verified externally."""

    document_id: str
    doi: str
    version: str
    source_url: str
    evidence_reference: str
    approved_by: str
    approved_at: datetime
    expires_at: datetime
    source_file_sha256: str
    approved: bool = False
    revoked: bool = False
    allowed_operations: frozenset[UsageOperation] = frozenset()
    extraction_scope: ExtractionScope | None = None


@dataclass(frozen=True)
class IntakeResult:
    """Evidence from intake. Manual construction does not prove byte provenance."""

    parsed: ParsedPdf
    source_file_sha256: str
    document_id: str
    doi: str
    version: str
    source_url: str
    extraction_evidence_reference: str


@dataclass(frozen=True)
class ProfileExtractionApproval:
    """An explicit extraction decision from the trusted approval workflow."""

    document_id: str
    edition_id: str
    identifier_kind: str
    identifier: str
    source_url: str
    evidence_reference: str
    approved_by: str
    approved_at: datetime
    expires_at: datetime
    source_file_sha256: str
    approved: bool = False
    revoked: bool = False
    allowed_operations: frozenset[UsageOperation] = frozenset()
    extraction_scope: ExtractionScope | None = None
    allowed_pages: tuple[int, ...] = ()


@dataclass(frozen=True)
class ProfileIntakeResult:
    parsed: ParsedPdf
    document_id: str
    edition_id: str
    identifier_kind: str
    identifier: str
    source_url: str
    source_file_sha256: str
    extraction_evidence_reference: str
    physical_pages: tuple[int, ...]


def _has_extraction_grant(approval: ExtractionApproval | ProfileExtractionApproval) -> bool:
    return (
        approval.approved is True
        and approval.revoked is False
        and all(
            isinstance(value, str) and value.strip()
            for value in (approval.evidence_reference, approval.approved_by)
        )
        and isinstance(approval.allowed_operations, frozenset)
        and all(isinstance(operation, UsageOperation) for operation in approval.allowed_operations)
        and UsageOperation.EXTRACT_LOCAL in approval.allowed_operations
        and _is_sha256(approval.source_file_sha256)
    )


def _require_valid_time(approval: ExtractionApproval | ProfileExtractionApproval) -> None:
    times = (approval.approved_at, approval.expires_at)
    if any(not isinstance(value, datetime) or value.utcoffset() is None for value in times):
        raise PermissionError("Extraction approval requires timezone-aware timestamps")
    approved_at, expires_at = (value.astimezone(timezone.utc) for value in times)
    if not approved_at <= datetime.now(timezone.utc) < expires_at:
        raise PermissionError("Extraction approval is outside its validity period")


def _require_extraction_approval(approval: ExtractionApproval | None) -> str:
    if not isinstance(approval, ExtractionApproval):
        raise PermissionError("An explicit extraction approval is required")
    if (
        not _has_extraction_grant(approval)
        or (approval.document_id, approval.doi, approval.version, approval.source_url)
        != (DOCUMENT_ID, DOI, VERSION, SOURCE_URL)
        or approval.extraction_scope is not ExtractionScope.FULL_DOCUMENT
    ):
        raise PermissionError("Extraction approval does not cover the supported document")

    _require_valid_time(approval)
    return approval.source_file_sha256.lower()


def _read_snapshot(path: str | Path, max_bytes: int, expected_hash: str) -> tuple[bytes, str]:
    if type(max_bytes) is not int or not 0 < max_bytes <= MAX_SOURCE_BYTES:
        raise ValueError("Invalid PDF snapshot size limit")
    if not isinstance(path, (str, Path)):
        raise TypeError("A local PDF path is required")
    path_text = str(path).replace("\\", "/")
    if "://" in path_text or path_text.startswith("//"):
        raise ValueError("A local PDF path is required")

    with Path(path).open("rb") as source:
        snapshot = source.read(max_bytes + 1)
    if not snapshot:
        raise ValueError("PDF source is empty")
    if len(snapshot) > max_bytes:
        raise ValueError("PDF source exceeds the snapshot size limit")

    source_file_sha256 = sha256(snapshot).hexdigest()
    if source_file_sha256 != expected_hash:
        raise PermissionError("PDF source SHA-256 does not match the approval")
    return snapshot, source_file_sha256


def intake_pdf(
    path: str | Path, *, approval: ExtractionApproval | None = None,
    max_bytes: int = MAX_SOURCE_BYTES,
) -> IntakeResult:
    """Read a trusted local path once and parse the independently hashed snapshot.

    The fixed-document entry point requires a full-document approval.
    This entry point checks the supplied approval record, not its authenticity.
    """
    expected_hash = _require_extraction_approval(approval)
    assert approval is not None  # The approval check rejects missing records.
    snapshot, source_file_sha256 = _read_snapshot(path, max_bytes, expected_hash)
    with BytesIO(snapshot) as stream:
        # Reading and hashing may have taken the approval past its expiry.
        _require_extraction_approval(approval)
        parsed = _parse_pdf_stream(stream)
    if (parsed.document_id, parsed.doi) != (approval.document_id, approval.doi):
        raise ValueError("Parsed PDF does not match the approved document")

    return IntakeResult(
        parsed=parsed,
        source_file_sha256=source_file_sha256,
        document_id=parsed.document_id,
        doi=parsed.doi,
        version=approval.version,
        source_url=approval.source_url,
        extraction_evidence_reference=approval.evidence_reference,
    )


def _require_profile_approval(
    approval: ProfileExtractionApproval | None, document: DocumentProfile, profile: ParserProfile,
) -> str:
    if not isinstance(approval, ProfileExtractionApproval) or not _has_extraction_grant(approval):
        raise PermissionError("An explicit profile extraction approval is required")
    try:
        official_url = _url({"source_url": document.source_url}, "source_url")
    except ValueError as exc:
        raise PermissionError("A valid official source URL is required") from exc
    identifier = _normalize_identifier(profile.identifier, profile.identifier_kind)
    expected_hash = approval.source_file_sha256.lower()
    catalog_hash = document.source_file_sha256
    if (
        not official_url
        or approval.source_url != official_url
        or (approval.document_id, approval.edition_id, approval.identifier_kind)
        != (profile.document_id, profile.edition_id, profile.identifier_kind)
        or identifier is None
        or _normalize_identifier(approval.identifier, profile.identifier_kind) != identifier
        or (catalog_hash is not None and (
            not _is_sha256(catalog_hash) or catalog_hash.lower() != expected_hash
        ))
    ):
        raise PermissionError("Extraction approval does not match the document edition or source")
    _require_valid_time(approval)
    return expected_hash


def _authorized_pages(
    approval: ProfileExtractionApproval, requested: set[int] | None, count: int,
) -> tuple[int, ...] | None:
    allowed = approval.allowed_pages
    if type(allowed) is not tuple:
        raise PermissionError("Approved pages must be an immutable tuple")
    if approval.extraction_scope is ExtractionScope.FULL_DOCUMENT and not allowed:
        return tuple(sorted(requested)) if requested is not None else None
    if approval.extraction_scope is not ExtractionScope.SELECTED_PAGES:
        raise PermissionError("Unsupported extraction approval scope")
    try:
        approved = _selected_pages(allowed, count)
    except ValueError as exc:
        raise PermissionError("Invalid approved page selection") from exc
    assert approved is not None  # A validated tuple cannot represent an unspecified scope.
    if requested is not None and not requested <= approved:
        raise PermissionError("Requested pages exceed the extraction approval")
    return tuple(sorted(approved if requested is None else requested))


def intake_profile_pdf(
    path: str | Path, *, document: DocumentProfile,
    approval: ProfileExtractionApproval | None = None,
    page_numbers: Sequence[int] | None = None, max_bytes: int = MAX_SOURCE_BYTES,
) -> ProfileIntakeResult:
    """Intake an explicitly approved PDF through a registered parser profile.

    Without an explicit page request, extract exactly the scope granted. The
    caller supplies trusted approval records and a trusted local source path.
    """
    profile = resolve_parser_profile(document)
    expected_hash = _require_profile_approval(approval, document, profile)
    assert approval is not None
    requested = _selected_pages(page_numbers, profile.physical_page_count)
    selected = _authorized_pages(approval, requested, profile.physical_page_count)
    expected_size = document.source_file_size_bytes
    if expected_size is not None and (type(expected_size) is not int or expected_size <= 0):
        raise ValueError("Invalid catalog PDF source size")
    snapshot, source_file_sha256 = _read_snapshot(path, max_bytes, expected_hash)
    if expected_size is not None and len(snapshot) != expected_size:
        raise ValueError("PDF source size does not match the catalog")
    with BytesIO(snapshot) as stream:
        if (
            _authorized_pages(approval, requested, profile.physical_page_count) != selected
            or _require_profile_approval(approval, document, profile) != expected_hash
        ):
            raise PermissionError("Extraction approval changed during intake")
        parsed = parse_pdf_stream(stream, profile=profile, page_numbers=selected)
    physical_pages = tuple(page.page_number for page in parsed.pages)
    expected_pages = selected or tuple(range(1, profile.physical_page_count + 1))
    if (
        (parsed.document_id, parsed.edition_id, parsed.identifier_kind, parsed.identifier)
        != (profile.document_id, profile.edition_id, profile.identifier_kind, profile.identifier)
        or physical_pages != expected_pages
    ):
        raise ValueError("Parsed PDF does not match the approved document or pages")
    return ProfileIntakeResult(
        parsed=parsed, document_id=profile.document_id, edition_id=profile.edition_id,
        identifier_kind=profile.identifier_kind, identifier=profile.identifier,
        source_url=approval.source_url, source_file_sha256=source_file_sha256,
        extraction_evidence_reference=approval.evidence_reference, physical_pages=physical_pages,
    )
