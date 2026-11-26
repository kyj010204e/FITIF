"""In-memory extraction for the reviewed layout of the ADA/EASD 2026 PDF.

Extracted text is untrusted source data. Extraction does not approve medical
content, determine reading order, or authorize embedding.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Iterator, Literal, Sequence

from pypdf import PdfReader
from pypdf.errors import PdfReadError
from pypdf.generic import Destination


DOCUMENT_ID = "ada-easd-type2-diabetes-consensus-2026-diabetologia"
DOI = "10.1007/s00125-026-06855-7"
REFERENCES_START_PAGE = 39

PAGE_REVIEW_REASONS = {
    **{page: "image_dominant" for page in (3, 11, 12, 21, 35)},
    **{page: "rotated_table_1" for page in range(6, 10)},
    13: "figure_3_caption_and_body",
    32: "mixed_figure_and_body",
    39: "references_boundary",
}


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


@dataclass(frozen=True)
class ParsedPdf:
    document_id: str
    doi: str
    pages: tuple[PdfPage, ...]
    sections: tuple[PdfSection, ...]
    reading_order_verified: bool = field(default=False, init=False)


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
    """Parse the supported layout from a caller-owned binary stream."""
    reader = PdfReader(stream)
    xmp = reader.xmp_metadata
    identifier = xmp.dc_identifier if xmp else None
    if identifier not in (DOI, f"https://doi.org/{DOI}") or len(reader.pages) != 57:
        raise ValueError("PDF does not match the supported ADA/EASD 2026 edition")

    sections = tuple(_read_sections(reader, reader.outline))
    sections_by_page: dict[int, list[tuple[str, ...]]] = {}
    for section in sections:
        sections_by_page.setdefault(section.start_page, []).append(section.section_path)
    if not any(
        section.title == "References" and section.start_page == REFERENCES_START_PAGE
        for section in sections
    ):
        raise ValueError("PDF references bookmark does not match the supported layout")

    pages = []
    active_path: tuple[str, ...] = ()
    for page_number, page in enumerate(reader.pages, start=1):
        paths = [active_path] if active_path else []
        starts = sections_by_page.get(page_number, [])
        paths.extend(starts)
        if starts:
            active_path = starts[-1]

        try:
            text = page.extract_text() or ""
        except (PdfReadError, ValueError):
            text = ""
        text_length = sum(not char.isspace() for char in text)
        extraction_failed = text_length == 0
        reasons = ["reading_order_unverified"]
        if reason := PAGE_REVIEW_REASONS.get(page_number):
            reasons.append(reason)
        if extraction_failed:
            reasons.append("no_text_extracted")

        if page_number >= REFERENCES_START_PAGE:
            content_kind = "references"
        elif page_number in PAGE_REVIEW_REASONS:
            content_kind = "visual_review"
        else:
            content_kind = "body"
        pages.append(
            PdfPage(
                page_number=page_number,
                text=text,
                text_length=text_length,
                extraction_failed=extraction_failed,
                section_paths=tuple(dict.fromkeys(paths)),
                content_kind=content_kind,
                review_reasons=tuple(reasons),
            )
        )

    return ParsedPdf(DOCUMENT_ID, DOI, tuple(pages), sections)
