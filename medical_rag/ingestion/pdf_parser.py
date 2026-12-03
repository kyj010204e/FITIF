"""Profile-based PDF extraction with a compatible ADA/EASD entry point.

Extracted text is untrusted source data. Extraction does not approve medical
content, determine reading order, or authorize embedding.
"""

import re
from hashlib import file_digest
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Iterator, Literal

from pypdf import PdfReader
from pypdf.errors import PdfReadError
from pypdf.generic import Destination

from .parser_profiles import (
    ADA_EASD_PROFILE,
    DOCUMENT_ID as DOCUMENT_ID,
    DOI as DOI,
    PAGE_REVIEW_REASONS as PAGE_REVIEW_REASONS,
    REFERENCES_START_PAGE as REFERENCES_START_PAGE,
    ParserProfile,
)
from .pdf_layout import LayoutPreview, PdfRegion, build_layout_preview, describe_regions


@dataclass(frozen=True)
class PdfSection:
    title: str
    section_path: tuple[str, ...]
    start_page: int


@dataclass(frozen=True)
class PdfPage:
    page_number: int
    text: str = field(repr=False)
    text_length: int
    extraction_failed: bool
    section_paths: tuple[tuple[str, ...], ...]
    content_kind: Literal["body", "visual_review", "references"]
    review_reasons: tuple[str, ...]
    printed_page_number: int | None = field(default=None, init=False)
    embedding_approved: bool = field(default=False, init=False)
    regions: tuple[PdfRegion, ...] = field(default=(), compare=False)
    layout_preview: LayoutPreview | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class ParsedPdf:
    document_id: str
    doi: str | None
    pages: tuple[PdfPage, ...]
    sections: tuple[PdfSection, ...]
    reading_order_verified: bool = field(default=False, init=False)
    edition_id: str | None = field(default=None, compare=False)
    identifier_kind: str | None = field(default=None, compare=False)
    identifier: str | None = field(default=None, compare=False)


def _read_sections(
    reader: PdfReader,
    outline: Sequence[Destination | list],
    parent_path: tuple[str, ...] = (),
) -> Iterator[PdfSection]:
    section_path = parent_path
    for entry in outline:
        if isinstance(entry, list):
            yield from _read_sections(reader, entry, section_path)
            continue
        title = " ".join(entry.title.split())
        section_path = (*parent_path, title)
        page_index = reader.get_destination_page_number(entry)
        if page_index is not None and page_index >= 0:
            yield PdfSection(title, section_path, page_index + 1)


def parse_pdf(path: str | Path) -> ParsedPdf:
    """Extract this edition's pages and bookmarks without writing any files.

    This low-level compatibility API does not check extraction rights.
    Use source_intake for authorized document processing.

    Page section paths are candidates, not exact text offsets: a page can
    continue a previous section and contain one or more new headings.
    Text length excludes whitespace. Printed page numbers are left unknown.
    """
    with Path(path).open("rb") as stream:
        return _parse_pdf_stream(stream)


def _parse_pdf_stream(stream: BinaryIO) -> ParsedPdf:
    """Keep the existing stream contract used by authorized legacy intake."""
    return parse_pdf_stream(stream, profile=ADA_EASD_PROFILE)


def _selected_pages(page_numbers: Sequence[int] | None, count: int) -> set[int] | None:
    if page_numbers is None:
        return None
    if not isinstance(page_numbers, Sequence) or isinstance(page_numbers, (str, bytes, bytearray)):
        raise ValueError("Expected a sequence of physical page numbers")
    numbers = tuple(page_numbers)
    if not numbers or any(type(number) is not int or not 1 <= number <= count for number in numbers):
        raise ValueError("Invalid physical page selection")
    selected = set(numbers)
    if len(selected) != len(numbers):
        raise ValueError("Duplicate physical page selection")
    return selected


def _normalize_identifier(value: object, kind: str) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip().casefold()
    if kind == "doi":
        value = value.removeprefix("https://doi.org/").removeprefix("doi:")
        return value if re.fullmatch(r"10\.[0-9]{4,9}/[^\s]+", value) else None
    if kind in {"electronic_isbn", "print_isbn"}:
        value = re.sub(r"^(?:urn:isbn:|isbn(?:-13)?\s*:\s*)", "", value)
        if re.fullmatch(r"[0-9]+(?:[- ][0-9]+)*", value):
            digits = value.replace("-", "").replace(" ", "")
            if len(digits) == 13 and not sum(
                int(digit) * (1 + 2 * (index % 2)) for index, digit in enumerate(digits)
            ) % 10:
                return digits
    return None


def _matches_pdf_identifier(reader: PdfReader, profile: ParserProfile, *, source_pinned: bool) -> bool:
    xmp = reader.xmp_metadata
    identifier = xmp.dc_identifier if xmp else None
    if profile == ADA_EASD_PROFILE:
        return identifier in (profile.identifier, f"https://doi.org/{profile.identifier}")

    key = {
        "doi": "/DOI",
        "electronic_isbn": "/ElectronicISBN",
        "print_isbn": "/PrintISBN",
    }.get(profile.identifier_kind)
    if key is None:
        return False
    metadata = reader.metadata or {}
    typed = metadata.get(key)
    if typed is None and profile.identifier_kind != "doi":
        typed = metadata.get("/ISBN")
    supplied = [value for value in (identifier, typed) if value is not None]
    expected = _normalize_identifier(profile.identifier, profile.identifier_kind)
    return expected is not None and (bool(supplied) or (
        source_pinned and profile.identifier_kind in {"electronic_isbn", "print_isbn"}
    )) and all(
        _normalize_identifier(value, profile.identifier_kind) == expected for value in supplied
    )


def parse_pdf_stream(
    stream: BinaryIO, *, profile: ParserProfile, page_numbers: Sequence[int] | None = None,
) -> ParsedPdf:
    """Parse a caller-owned stream using preselected settings, without granting rights.

    A selection is validated before extraction and returned in physical order.
    Page text and its offsets use the raw pypdf output without reordering.
    """
    if not isinstance(profile, ParserProfile):
        raise ValueError("A parser profile is required")
    source_pinned = profile.verified_source_sha256 is not None
    if source_pinned:
        stream.seek(0)
        digest = file_digest(stream, "sha256").hexdigest()
        stream.seek(0)
        if digest != profile.verified_source_sha256:
            raise ValueError("PDF does not match the verified profile bytes")
    reader = PdfReader(stream)
    count = len(reader.pages)
    if count != profile.physical_page_count or not _matches_pdf_identifier(
        reader, profile, source_pinned=source_pinned,
    ):
        raise ValueError("PDF does not match the supported profile edition")
    selected = _selected_pages(page_numbers, count)

    sections = tuple(_read_sections(reader, reader.outline))
    sections_by_page: dict[int, list[tuple[str, ...]]] = {}
    for section in sections:
        sections_by_page.setdefault(section.start_page, []).append(section.section_path)
    bookmark = profile.required_references_bookmark
    if bookmark is not None and not any(
        (section.title, section.start_page) == bookmark for section in sections
    ):
        raise ValueError("PDF references bookmark does not match the supported layout")

    pages = []
    active_path: tuple[str, ...] = ()
    review_reasons = dict(profile.page_review_reasons)
    region_kinds = dict(profile.page_region_kinds)
    legacy = profile == ADA_EASD_PROFILE
    for page_number in range(1, count + 1):
        paths = [active_path] if active_path else []
        starts = sections_by_page.get(page_number, [])
        paths.extend(starts)
        if starts:
            active_path = starts[-1]
        if selected is not None and page_number not in selected:
            continue

        try:
            text = reader.pages[page_number - 1].extract_text() or ""
        except (PdfReadError, ValueError):
            text = ""
        text_length = sum(not char.isspace() for char in text)
        extraction_failed = text_length == 0
        reasons = ["reading_order_unverified"]
        if reason := review_reasons.get(page_number):
            reasons.append(reason)
        if extraction_failed:
            reasons.append("no_text_extracted")

        content_kind = profile.classify_page(page_number)
        region_kind = region_kinds.get(page_number)
        if content_kind == "references":
            region_kind = "references"
        elif region_kind is None:
            region_kind = "unknown" if content_kind == "visual_review" else "body"
        regions = describe_regions(text, region_kind)
        if not legacy and content_kind == "body":
            if profile.columns != 1:
                reasons.append("multi_column_or_unknown_layout")
            if any(region.kind != "body" for region in regions):
                reasons.append("region_boundaries_unverified")
            if len(reasons) > 1:
                content_kind = "visual_review"
        preview = None
        if profile.layout_preview and not extraction_failed:
            try:
                layout_text = reader.pages[page_number - 1].extract_text(
                    extraction_mode="layout", layout_mode_space_vertically=False,
                )
            except (PdfReadError, ValueError):
                layout_text = ""
            if layout_text.strip():
                preview = build_layout_preview(text, layout_text, region_kind)
        pages.append(
            PdfPage(
                page_number=page_number,
                text=text,
                text_length=text_length,
                extraction_failed=extraction_failed,
                section_paths=tuple(dict.fromkeys(paths)),
                content_kind=content_kind,
                review_reasons=tuple(reasons),
                regions=regions,
                layout_preview=preview,
            )
        )

    return ParsedPdf(
        profile.document_id, profile.identifier if profile.identifier_kind == "doi" else None,
        tuple(pages), sections, edition_id=profile.edition_id,
        identifier_kind=profile.identifier_kind, identifier=profile.identifier,
    )
