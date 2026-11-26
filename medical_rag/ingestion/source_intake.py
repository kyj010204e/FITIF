"""Bind authorized local PDF intake to the exact bytes passed to the parser."""

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from .pdf_parser import DOCUMENT_ID, DOI, ParsedPdf, _parse_pdf_stream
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


def _require_extraction_approval(approval: ExtractionApproval | None) -> str:
    if not isinstance(approval, ExtractionApproval):
        raise PermissionError("An explicit extraction approval is required")
    if (
        approval.approved is not True
        or approval.revoked is not False
        or (approval.document_id, approval.doi, approval.version, approval.source_url)
        != (DOCUMENT_ID, DOI, VERSION, SOURCE_URL)
        or not all(
            isinstance(value, str) and value.strip()
            for value in (approval.evidence_reference, approval.approved_by)
        )
        or not isinstance(approval.allowed_operations, frozenset)
        or not all(isinstance(operation, UsageOperation) for operation in approval.allowed_operations)
        or UsageOperation.EXTRACT_LOCAL not in approval.allowed_operations
        or approval.extraction_scope is not ExtractionScope.FULL_DOCUMENT
        or not _is_sha256(approval.source_file_sha256)
    ):
        raise PermissionError("Extraction approval does not cover the supported document")

    times = (approval.approved_at, approval.expires_at)
    if any(not isinstance(value, datetime) or value.utcoffset() is None for value in times):
        raise PermissionError("Extraction approval requires timezone-aware timestamps")
    approved_at, expires_at = (value.astimezone(timezone.utc) for value in times)
    if not approved_at <= datetime.now(timezone.utc) < expires_at:
        raise PermissionError("Extraction approval is outside its validity period")
    return approval.source_file_sha256.lower()


def intake_pdf(
    path: str | Path, *, approval: ExtractionApproval | None = None,
    max_bytes: int = MAX_SOURCE_BYTES,
) -> IntakeResult:
    """Read a trusted local path once and parse the independently hashed snapshot.

    The existing parser extracts every page, so partial grants are refused.
    This entry point checks the supplied approval record, not its authenticity.
    """
    expected_hash = _require_extraction_approval(approval)
    assert approval is not None  # The approval check rejects missing records.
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
