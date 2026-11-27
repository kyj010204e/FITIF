"""In-memory chunking of reviewed body text in source order."""

import hashlib
import json
import re
from dataclasses import dataclass, field, replace
from itertools import groupby
from typing import Iterable, Mapping, Sequence

from .medical_context import MedicalContext


_MIN_CHUNK_TOKENS = 400
_MAX_CHUNK_TOKENS = 600
_MAX_OVERLAP_TOKENS = 80
_TOKEN = re.compile(r"[가-힣]|[^\W가-힣_]{1,12}|[^\s]")
_PARAGRAPH_BREAK = re.compile(r"\n[^\S\n]*\n+")
_SENTENCE_BREAK = re.compile(r"(?<=[.!?。！？])\s+")


@dataclass(frozen=True)
class IsbnEdition:
    edition_id: str
    identifier_kind: str
    identifier: str


@dataclass(frozen=True)
class TextBlock:
    """A reviewed slice of a PDF page, with optional page-relative bounds."""

    document_id: str
    doi: str | None
    version: str
    section_path: tuple[str, ...]
    pdf_page: int
    text: str = field(repr=False)
    review_approved: bool = False
    content_kind: str = "body"
    source_start: int | None = None
    source_end: int | None = None
    isbn_edition: IsbnEdition | None = None
    application_conditions: tuple[str, ...] = ()
    medical_context: MedicalContext = field(default_factory=MedicalContext)


@dataclass(frozen=True)
class SourceRange:
    """An exact copied span, with half-open bounds in the page and chunk."""

    pdf_page: int
    start: int
    end: int
    chunk_start: int
    chunk_end: int


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    document_id: str
    doi: str | None
    version: str
    section_path: tuple[str, ...]
    pdf_page_start: int
    pdf_page_end: int
    text: str = field(repr=False)
    token_count_estimated: int
    source_ranges: tuple[SourceRange, ...] = ()
    source_offsets_known: bool = False
    isbn_edition: IsbnEdition | None = None
    application_conditions: tuple[str, ...] = ()
    medical_context: MedicalContext = field(default_factory=MedicalContext)

    def matches_source(self, page_texts: Mapping[int, str]) -> bool:
        """Check copied spans against unnormalized PDF page text.

        Reconstructed whitespace between spans is intentionally unmapped.
        Caller-supplied offsets alone do not verify the actual PDF text.
        """
        if not self.source_offsets_known or not self.source_ranges:
            return False
        chunk_end = 0
        for span in self.source_ranges:
            page_text = page_texts.get(span.pdf_page)
            if (
                page_text is None
                or not 0 <= span.start < span.end <= len(page_text)
                or not chunk_end <= span.chunk_start < span.chunk_end <= len(self.text)
                or self.text[chunk_end:span.chunk_start].strip()
                or page_text[span.start:span.end] != self.text[span.chunk_start:span.chunk_end]
            ):
                return False
            chunk_end = span.chunk_end
        return not self.text[chunk_end:].strip()


@dataclass(frozen=True)
class _TextUnit:
    block: TextBlock
    start: int
    end: int
    tokens: int
    starts_paragraph: bool
    source_base: int | None

    @property
    def page(self) -> int:
        return self.block.pdf_page


def _split_ranges(
    text: str, delimiter: re.Pattern[str], start: int, end: int
) -> Iterable[tuple[int, int]]:
    for match in delimiter.finditer(text, start, end):
        yield start, match.start()
        start = match.end()
    yield start, end


def _text_units(block: TextBlock) -> Iterable[_TextUnit]:
    source_start, source_end = block.source_start, block.source_end
    source_base = None
    if (
        type(source_start) is int
        and type(source_end) is int
        and 0 <= source_start <= source_end
        and source_end - source_start == len(block.text)
    ):
        source_base = source_start

    for paragraph_start, paragraph_end in _split_ranges(
        block.text, _PARAGRAPH_BREAK, 0, len(block.text)
    ):
        starts_paragraph = True
        for sentence_start, sentence_end in _split_ranges(
            block.text, _SENTENCE_BREAK, paragraph_start, paragraph_end
        ):
            tokens = list(_TOKEN.finditer(block.text, sentence_start, sentence_end))
            for start in range(0, len(tokens), _MAX_CHUNK_TOKENS):
                stop = min(start + _MAX_CHUNK_TOKENS, len(tokens))
                yield _TextUnit(
                    block, tokens[start].start(), tokens[stop - 1].end(),
                    stop - start, starts_paragraph, source_base,
                )
                starts_paragraph = False


def _render_window(window: Sequence[_TextUnit]) -> tuple[str, tuple[SourceRange, ...]]:
    parts: list[str] = []
    ranges: list[SourceRange] = []
    chunk_offset = 0
    previous = None
    for unit in window:
        start = unit.start
        if previous is not None:
            separator = "\n\n" if unit.starts_paragraph else " "
            if (
                previous.block is unit.block
                and unit.block.text[previous.end:start] == separator
            ):
                start = previous.end
            else:
                parts.append(separator)
                chunk_offset += len(separator)
        text = unit.block.text[start:unit.end]
        chunk_end = chunk_offset + len(text)
        parts.append(text)
        if unit.source_base is not None:
            span = SourceRange(
                unit.page, unit.source_base + start, unit.source_base + unit.end,
                chunk_offset, chunk_end,
            )
            if (
                ranges
                and (ranges[-1].pdf_page, ranges[-1].end, ranges[-1].chunk_end)
                == (span.pdf_page, span.start, span.chunk_start)
            ):
                ranges[-1] = replace(ranges[-1], end=span.end, chunk_end=span.chunk_end)
            else:
                ranges.append(span)
        chunk_offset = chunk_end
        previous = unit
    return "".join(parts), tuple(ranges)


def _section_key(block: TextBlock) -> tuple:
    return (block.document_id, block.doi, block.version, block.section_path,
            block.isbn_edition, block.application_conditions, block.medical_context)


def chunk_text(blocks: Iterable[TextBlock]) -> tuple[Chunk, ...]:
    """Group reviewed body blocks without crossing a document or section.

    Preserve the input order, which callers must supply in source reading order.
    Exclude other content kinds and reject any body block without explicit approval.
    The heuristic counts each Hangul syllable, each run of up to 12 other
    letters/digits, and each remaining non-space symbol as one estimated token.
    It does not predict the exact token count of any model. Chunks may be
    shorter than the target at section ends. Overlap uses complete trailing
    sentences where possible and can be shorter than 50 when they do not fit.
    Source ranges cover copied text. Missing or inconsistent block bounds leave
    the corresponding offsets unknown, even when other ranges can be mapped.
    """
    chunks: list[Chunk] = []
    for (document_id, doi, version, section_path, isbn_edition, conditions, context), group in groupby(blocks, _section_key):
        units: list[_TextUnit] = []
        for block in group:
            if block.content_kind != "body":
                continue
            if block.review_approved is not True:
                raise ValueError("Body text must be approved before chunking")
            if block.pdf_page < 1 or (units and block.pdf_page < units[-1].page):
                raise ValueError("PDF pages must be positive and in source order")
            units.extend(_text_units(block))

        start = 0
        while start < len(units):
            end = start
            count = 0
            while end < len(units):
                unit = units[end]
                if count + unit.tokens > _MAX_CHUNK_TOKENS:
                    break
                if count >= _MIN_CHUNK_TOKENS and unit.starts_paragraph:
                    break
                count += unit.tokens
                end += 1

            window = units[start:end]
            text, source_ranges = _render_window(window)
            first_page, last_page = window[0].page, window[-1].page
            identity_parts = [
                document_id, doi, version, section_path, first_page, last_page, len(chunks), text
            ]
            if source_ranges:
                identity_parts.append([
                    (span.pdf_page, span.start, span.end, span.chunk_start, span.chunk_end)
                    for span in source_ranges
                ])
            if isbn_edition is not None:
                identity_parts.append([
                    isbn_edition.edition_id, isbn_edition.identifier_kind, isbn_edition.identifier,
                ])
            identity = json.dumps(identity_parts, ensure_ascii=False)
            chunks.append(
                Chunk(
                    chunk_id=hashlib.sha256(identity.encode("utf-8")).hexdigest(),
                    document_id=document_id,
                    doi=doi,
                    version=version,
                    section_path=section_path,
                    pdf_page_start=first_page,
                    pdf_page_end=last_page,
                    text=text,
                    token_count_estimated=count,
                    source_ranges=source_ranges,
                    source_offsets_known=all(unit.source_base is not None for unit in window),
                    isbn_edition=isbn_edition,
                    application_conditions=conditions,
                    medical_context=context,
                )
            )
            if end == len(units):
                break

            # Leave room for the first new unit and always advance the start.
            budget = min(_MAX_OVERLAP_TOKENS, _MAX_CHUNK_TOKENS - units[end].tokens)
            overlap_start = end
            while overlap_start > start + 1 and units[overlap_start - 1].tokens <= budget:
                overlap_start -= 1
                budget -= units[overlap_start].tokens
            start = overlap_start

    return tuple(chunks)
