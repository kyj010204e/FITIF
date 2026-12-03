"""Convert explicitly reviewed PDF text ranges into in-memory chunker inputs.

Callers must supply review and permission records from a trusted workflow.
This module checks their consistency and scope, not the reviewer's identity
or the validity of the underlying permission evidence.
"""

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Iterable

from .chunker import IsbnEdition, TextBlock
from .medical_context import EvidenceRef, MedicalContext
from .pdf_parser import ParsedPdf, _normalize_identifier


@dataclass(frozen=True)
class TextRange:
    """Half-open Python character offsets into unchanged page text.

    PDF coordinates can later be attached to the range as separate metadata.
    """

    start: int
    end: int


@dataclass(frozen=True)
class TextReview:
    document_id: str
    doi: str | None
    pdf_page: int
    section_path: tuple[str, ...]
    reviewer_id: str
    reviewed_at: datetime
    source_range: TextRange
    source_sha256: str
    page_text_sha256: str
    approved: bool = False
    page_reading_order_verified: bool = False
    isbn_edition: IsbnEdition | None = None
    body_region_verified: bool = False
    application_conditions: tuple[str, ...] = ()
    medical_context: MedicalContext = field(default_factory=MedicalContext)
    required_evidence: tuple[EvidenceRef, ...] = ()


@dataclass(frozen=True)
class UsagePermission:
    """Explicit rights clearance for this edition and processing scope."""

    document_id: str
    doi: str
    version: str
    evidence_reference: str
    copyright_cleared: bool = False
    tdm_cleared: bool = False
    ml_cleared: bool = False


class UsageOperation(StrEnum):
    EXTRACT_LOCAL = "extract_local"
    CHUNK_LOCAL = "chunk_local"
    SEARCH_BM25_LOCAL = "search_bm25_local"
    CITE_WITH_ATTRIBUTION = "cite_with_attribution"
    EMBED = "embed"
    SEND_TO_EXTERNAL_API = "send_to_external_api"
    TRAIN_MODEL = "train_model"
    FINE_TUNE_LORA = "fine_tune_lora"
    FINE_TUNE_QLORA = "fine_tune_qlora"


@dataclass(frozen=True)
class UsageRange:
    """Operations granted for one exact slice of a physical PDF page."""

    pdf_page: int
    source_range: TextRange
    source_sha256: str
    allowed_operations: frozenset[UsageOperation] = frozenset()


@dataclass(frozen=True)
class ScopedUsagePermission:
    """A separate, explicit grant for the identified source file and edition."""

    document_id: str
    doi: str | None
    version: str
    evidence_reference: str
    source_file_sha256: str
    ranges: tuple[UsageRange, ...] = ()
    isbn_edition: IsbnEdition | None = None
    valid_from: datetime | None = None
    expires_at: datetime | None = None


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _permission_is_current(permission: ScopedUsagePermission) -> bool:
    start, end = permission.valid_from, permission.expires_at
    if start is None and end is None:
        return True  # Existing undated grants retain their original contract.
    if not all(isinstance(value, datetime) and value.utcoffset() is not None for value in (start, end)):
        return False
    return start.astimezone(timezone.utc) <= _utc_now() < end.astimezone(timezone.utc)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _is_sha256(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{64}", value) is not None


def _is_text_range(value: object) -> bool:
    return (
        isinstance(value, TextRange)
        and type(value.start) is int
        and type(value.end) is int
        and 0 <= value.start < value.end
    )


def _matches_scoped_source(
    permission: object, document_id: str, doi: str | None, version: str,
    source_file_sha256: str | None, isbn_edition: IsbnEdition | None = None,
) -> bool:
    return (
        isinstance(permission, ScopedUsagePermission)
        and _permission_is_current(permission)
        and all(isinstance(value, str) and value.strip()
                for value in (document_id, version, permission.evidence_reference))
        and (
            (isinstance(doi, str) and bool(doi.strip()) and isbn_edition is None)
            or (doi is None and _is_valid_isbn_edition(isbn_edition))
        )
        and isbn_edition == permission.isbn_edition
        and (document_id, doi, version) == (permission.document_id, permission.doi, permission.version)
        and isinstance(source_file_sha256, str)
        and _is_sha256(source_file_sha256)
        and _is_sha256(permission.source_file_sha256)
        and source_file_sha256.lower() == permission.source_file_sha256.lower()
    )


def _is_valid_isbn_edition(value: object) -> bool:
    return (
        isinstance(value, IsbnEdition)
        and isinstance(value.edition_id, str) and bool(value.edition_id.strip())
        and value.identifier_kind in ("electronic_isbn", "print_isbn")
        and _normalize_identifier(value.identifier, value.identifier_kind) is not None
    )


def _parsed_isbn_edition(parsed: ParsedPdf) -> IsbnEdition | None:
    if parsed.doi is not None:
        return None
    return IsbnEdition(parsed.edition_id, parsed.identifier_kind, parsed.identifier)


def is_usage_allowed(
    permission: ScopedUsagePermission | None,
    operation: UsageOperation | str,
    *,
    document_id: str,
    doi: str | None,
    version: str,
    source_file_sha256: str,
    pdf_page: int,
    source_range: TextRange,
    page_text: str | None = None,
    isbn_edition: IsbnEdition | None = None,
) -> bool:
    """Verify one operation and span against one containing grant.

    The trusted caller must supply a digest computed from the actual source
    file and the unchanged extracted page text. For a subrange, hash the full
    containing grant's slice, not the requested slice. Missing page text
    cannot establish that hash. This checks the supplied record and source
    data without authenticating the external permission evidence.
    """
    if not isinstance(operation, str):
        return False
    try:
        requested_operation = UsageOperation(operation)
    except ValueError:
        return False

    if (
        not isinstance(permission, ScopedUsagePermission)
        or not _matches_scoped_source(
            permission, document_id, doi, version, source_file_sha256, isbn_edition,
        )
        or type(pdf_page) is not int
        or pdf_page < 1
        or not _is_text_range(source_range)
        or not isinstance(page_text, str)
        or source_range.end > len(page_text)
        or not isinstance(permission.ranges, tuple)
    ):
        return False

    # Invalid entries cannot silently expand or amend a grant.
    for grant in permission.ranges:
        if (
            not isinstance(grant, UsageRange)
            or type(grant.pdf_page) is not int
            or grant.pdf_page < 1
            or not _is_text_range(grant.source_range)
            or not _is_sha256(grant.source_sha256)
            or not isinstance(grant.allowed_operations, frozenset)
            or not all(isinstance(item, UsageOperation) for item in grant.allowed_operations)
        ):
            return False

    for grant in permission.ranges:
        allowed = grant.source_range
        if (
            grant.pdf_page == pdf_page
            and requested_operation in grant.allowed_operations
            and allowed.start <= source_range.start < source_range.end <= allowed.end <= len(page_text)
        ):
            try:
                if _sha256(page_text[allowed.start:allowed.end]) == grant.source_sha256.lower():
                    return True
            except UnicodeEncodeError:
                return False
    return False


def approved_text_blocks(
    parsed: ParsedPdf,
    reviews: Iterable[TextReview],
    *,
    version: str,
    permission: UsagePermission | None = None,
) -> tuple[TextBlock, ...]:
    """Return only exact approved slices, ordered by physical page and offset.

    No reviews means no blocks. Any invalid, duplicate, or overlapping
    approval rejects the batch. Both SHA-256 values use UTF-8 without text
    normalization: one covers the entire page and the other covers the slice.
    Each block retains its own half-open offsets into that full page text.
    """
    records = tuple(reviews)
    if not records:
        return ()
    if (
        permission is None
        or parsed.doi is None
        or not version.strip()
        or (permission.document_id, permission.doi, permission.version)
        != (parsed.document_id, parsed.doi, version)
        or not permission.evidence_reference.strip()
        or not all(
            cleared is True
            for cleared in (
                permission.copyright_cleared,
                permission.tdm_cleared,
                permission.ml_cleared,
            )
        )
    ):
        raise ValueError("Document usage permission is incomplete or does not match")

    return _quality_reviewed_blocks(parsed, records, version=version)


def _quality_reviewed_blocks(
    parsed: ParsedPdf, records: tuple[TextReview, ...], *, version: str,
) -> tuple[TextBlock, ...]:
    """Validate quality and preserve source offsets without granting usage rights."""
    if not records:
        return ()
    pages = {page.page_number: page for page in parsed.pages}
    if len(pages) != len(parsed.pages):
        raise ValueError("Parser result contains duplicate physical pages")
    results: list[tuple[int, int, int, TextBlock]] = []
    isbn_edition = _parsed_isbn_edition(parsed)
    if parsed.doi is None and not _is_valid_isbn_edition(isbn_edition):
        raise ValueError("Invalid ISBN edition")
    for review in records:
        if (review.document_id, review.doi, review.isbn_edition) != (
            parsed.document_id, parsed.doi, isbn_edition,
        ):
            raise ValueError("Review document ID or DOI does not match")
        if (
            review.approved is not True
            or not isinstance(review.reviewer_id, str)
            or not review.reviewer_id.strip()
            or not isinstance(review.reviewed_at, datetime)
            or review.reviewed_at.utcoffset() is None
        ):
            raise ValueError("Explicit approval, reviewer, and timezone-aware timestamp required")

        page = pages.get(review.pdf_page)
        if page is None or review.pdf_page < 1:
            raise ValueError("Review physical page does not exist")
        manual_isbn_section = (
            isbn_edition is not None and not page.section_paths and review.body_region_verified is True
        )
        if (
            not isinstance(review.section_path, tuple)
            or not review.section_path
            or not all(isinstance(part, str) and part.strip() for part in review.section_path)
            or (review.section_path not in page.section_paths and not manual_isbn_section)
        ):
            raise ValueError("Review section is not a parser candidate for this page")
        if page.extraction_failed or page.content_kind not in ("body", "visual_review"):
            raise ValueError("Non-body, failed, or flagged pages are blocked")
        if review.page_reading_order_verified is not True:
            raise ValueError("Page reading order must be explicitly verified")

        start, end = review.source_range.start, review.source_range.end
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(page.text):
            raise ValueError("Review offsets must identify a non-empty range within the page")
        reasons = set(page.review_reasons) - {"reading_order_unverified"}
        overlaps = [region for region in page.regions if region.start < end and start < region.end]
        if any(region.kind != "body" for region in overlaps):
            raise ValueError("Review includes a non-body or uncertain region")
        if page.content_kind != "body" or reasons:
            if (
                reasons - {"multi_column_or_unknown_layout", "region_boundaries_unverified"}
                or review.body_region_verified is not True
                or not any(region.start <= start < end <= region.end for region in overlaps)
            ):
                raise ValueError("Non-body, failed, or flagged pages are blocked")
        if not isinstance(review.application_conditions, tuple) or any(
            not isinstance(condition, str) or not condition.strip()
            for condition in review.application_conditions
        ):
            raise ValueError("Invalid application conditions")
        if not isinstance(review.medical_context, MedicalContext) or not review.medical_context.is_valid():
            raise ValueError("Invalid structured medical context")
        if not isinstance(review.required_evidence, tuple) or any(
            not isinstance(ref, EvidenceRef)
            or not all(isinstance(value, str) and value.strip() for value in (ref.document_id, ref.version))
            or not _is_sha256(ref.source_file_sha256) or not _is_sha256(ref.range_sha256)
            or type(ref.pdf_page) is not int or ref.pdf_page < 1
            or not _is_text_range(TextRange(ref.start, ref.end))
            for ref in review.required_evidence
        ):
            raise ValueError("Invalid required evidence")
        text = page.text[start:end]
        if not text.strip():
            raise ValueError("Review range contains only whitespace")
        if _sha256(page.text) != review.page_text_sha256 or _sha256(text) != review.source_sha256:
            raise ValueError("Reviewed page or range SHA-256 does not match")

        block = TextBlock(
            document_id=parsed.document_id,
            doi=parsed.doi,
            version=version,
            section_path=review.section_path,
            pdf_page=page.page_number,
            text=text,
            review_approved=True,
            content_kind="body",
            source_start=start,
            source_end=end,
            isbn_edition=isbn_edition,
            application_conditions=review.application_conditions,
            medical_context=review.medical_context,
        )
        results.append((page.page_number, start, end, block))

    results.sort(key=lambda result: result[:3])
    for previous, current in zip(results, results[1:]):
        if previous[0] == current[0] and current[1] < previous[2]:
            raise ValueError("Review ranges overlap or are duplicated")
    return tuple(result[3] for result in results)
