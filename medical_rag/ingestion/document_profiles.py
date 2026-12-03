"""Read and validate catalog metadata without granting processing rights."""

import json
import re
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path
from urllib.parse import urlsplit

from .review_gate import UsageOperation


_REVIEW_STATUSES = frozenset({"pending", "reviewed", "rejected"})
_INGESTION_STATUSES = frozenset({"not_started", "in_progress", "completed", "failed"})
_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


class RightsStatus(StrEnum):
    UNVERIFIED = "unverified"
    PENDING = "pending"
    DENIED = "denied"


@dataclass(frozen=True)
class DocumentProfile:
    document_id: str
    edition_id: str
    title: str
    publisher: str
    language: str
    source_kind: str
    year: int | None
    publication_date: date | None
    edition: str | None
    doi: str | None
    electronic_isbn: str | None
    print_isbn: str | None
    source_url: str | None
    correction_doi: str | None
    source_file_sha256: str | None
    parser_profile: str | None
    parser_config_version: str | None
    topics: tuple[str, ...]
    priority: str | None
    license_status: str
    license_url: str | None
    rights_statuses: tuple[tuple[UsageOperation, RightsStatus], ...]
    physical_page_count: int | None = None
    source_file_size_bytes: int | None = None
    review_status: str | None = None
    ingestion_status: str | None = None

    def rights_status(self, operation: UsageOperation) -> RightsStatus:
        """Return the catalog review status. A grant must come from a separate record."""
        if not isinstance(operation, UsageOperation):
            raise ValueError("Unknown usage operation")
        return dict(self.rights_statuses).get(operation, RightsStatus.UNVERIFIED)


def _string(row: dict, key: str, *, required: bool = False) -> str | None:
    value = row.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"Invalid {key}")
    return value


def _matching(row: dict, key: str, pattern: str) -> str | None:
    value = _string(row, key)
    if value is not None and re.fullmatch(pattern, value) is None:
        raise ValueError(f"Invalid {key}")
    return value


def _url(row: dict, key: str) -> str | None:
    value = _string(row, key)
    if value is None:
        return None
    if re.search(r"[\s\x00-\x1f\x7f\\]|%(?![0-9a-fA-F]{2})", value):
        raise ValueError(f"Invalid {key}")
    try:
        url = urlsplit(value)
        labels = (url.hostname or "").split(".")
        port = url.port
    except ValueError as exc:
        raise ValueError(f"Invalid {key}") from exc
    if (
        url.scheme != "https"
        or url.username is not None
        or len(labels) < 2
        or len(url.hostname or "") > 253
        or any(_DNS_LABEL.fullmatch(label) is None for label in labels)
        or not re.search(r"[a-z]", labels[-1])
        or re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]+)?", url.netloc) is None
        or port == 0
    ):
        raise ValueError(f"Invalid {key}")
    return value


def _positive_integer(row: dict, key: str) -> int | None:
    value = row.get(key)
    if value is not None and (type(value) is not int or value <= 0):
        raise ValueError(f"Invalid {key}")
    return value


def _status(row: dict, key: str, allowed: frozenset[str]) -> str | None:
    value = _string(row, key)
    if value is not None and value not in allowed:
        raise ValueError(f"Invalid {key}")
    return value


def _isbn(row: dict, key: str) -> str | None:
    value = _matching(row, key, r"[0-9]+(?:-[0-9]+)*")
    if value is not None:
        digits = value.replace("-", "")
        if len(digits) != 13 or sum(int(digit) * (1 + 2 * (i % 2)) for i, digit in enumerate(digits)) % 10:
            raise ValueError(f"Invalid {key} checksum or length")
    return value


def _profile(row: dict) -> DocumentProfile:
    if not isinstance(row, dict):
        raise ValueError("Catalog entries must be objects")
    document_id = _string(row, "document_id", required=True)
    edition_id = _string(row, "edition_id", required=True)
    if any(re.fullmatch(r"[a-z0-9][a-z0-9._:-]*", key) is None for key in (document_id, edition_id)):
        raise ValueError("Invalid document_id or edition_id")
    language = _string(row, "language", required=True)
    source_kind = _string(row, "source_kind", required=True)
    if language not in {"ko", "en"} or source_kind not in {"pdf", "web"}:
        raise ValueError("Unsupported language or source_kind")
    year = row.get("year")
    if year is not None and (type(year) is not int or not 1 <= year <= 9999):
        raise ValueError("Invalid publication year")
    raw_date = _matching(row, "publication_date", r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
    published = date.fromisoformat(raw_date) if raw_date else None
    if published and year is not None and published.year != year:
        raise ValueError("Publication year and date disagree")
    version = _string(row, "version")
    edition = _string(row, "edition")
    if version is not None and edition is not None and version != edition:
        raise ValueError("version and edition disagree")
    doi = _matching(row, "doi", r"10\.[0-9]{4,9}/[^\s]+")
    correction_doi = _matching(row, "correction_doi", r"10\.[0-9]{4,9}/[^\s]+")
    if doi and correction_doi and doi.casefold() == correction_doi.casefold():
        raise ValueError("Correction DOI must differ from DOI")
    electronic_isbn = _isbn(row, "electronic_isbn")
    print_isbn = _isbn(row, "print_isbn")
    source_url = _url(row, "source_url")
    if not any((source_url, doi, electronic_isbn, print_isbn)):
        raise ValueError("A source URL or official identifier is required")
    digest = _matching(row, "source_file_sha256", r"[0-9a-fA-F]{64}")
    parser_profile = _string(row, "parser_profile")
    parser_version = _string(row, "parser_config_version")
    if (parser_profile is None) != (parser_version is None) or (source_kind == "web" and parser_profile):
        raise ValueError("Parser profile and version must be paired for a PDF")
    topics = row.get("topics")
    if not isinstance(topics, list) or not topics or any(
        not isinstance(topic, str) or not topic.strip() for topic in topics
    ):
        raise ValueError("Invalid topics")
    priority = _string(row, "priority")
    if priority not in {None, "high", "medium", "low"}:
        raise ValueError("Invalid priority")
    status_map = row.get("operation_rights", {})
    if not isinstance(status_map, dict):
        raise ValueError("Invalid operation_rights")
    rights = tuple((UsageOperation(operation), RightsStatus(status)) for operation, status in status_map.items())
    return DocumentProfile(
        document_id, edition_id, _string(row, "title", required=True),
        _string(row, "publisher", required=True), language, source_kind,
        published.year if published else year, published,
        version or edition, doi, electronic_isbn,
        print_isbn, source_url, correction_doi, digest.lower() if digest else None,
        parser_profile, parser_version, tuple(topics), priority,
        _string(row, "license_status", required=True), _url(row, "license_url"), rights,
        physical_page_count=_positive_integer(row, "physical_page_count"),
        source_file_size_bytes=_positive_integer(row, "source_file_size_bytes"),
        review_status=_status(row, "review_status", _REVIEW_STATUSES),
        ingestion_status=_status(row, "ingestion_status", _INGESTION_STATUSES),
    )


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON field: {key}")
        result[key] = value
    return result


def load_document_profiles(path: str | Path) -> tuple[DocumentProfile, ...]:
    """Load a catalog with one current edition per document and no grants."""
    rows = json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_object)
    if not isinstance(rows, list):
        raise ValueError("Catalog must be an array")
    profiles = tuple(_profile(row) for row in rows)
    for field_name in ("document_id", "edition_id"):
        if len({getattr(profile, field_name) for profile in profiles}) != len(profiles):
            raise ValueError(f"Duplicate {field_name}")
    return profiles
