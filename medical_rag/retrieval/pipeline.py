"""In-memory keyword search built from validated usage and review records."""

from bisect import bisect_left
from dataclasses import dataclass
from typing import Iterable

from ..ingestion.chunker import (
    Chunk, SourceRange, TextBlock, _TextUnit, _render_window, _text_units, chunk_text,
)
from ..ingestion.pdf_parser import ParsedPdf
from ..ingestion.review_gate import (
    ScopedUsagePermission,
    TextRange,
    TextReview,
    UsageOperation,
    _matches_scoped_source,
    _quality_reviewed_blocks,
    is_usage_allowed,
)
from .keyword_search import KeywordRetriever, SearchHit


@dataclass(frozen=True)
class ChunkApproval:
    """The exact generated chunk and the records supporting its source spans."""

    chunk: Chunk
    permission: ScopedUsagePermission
    span_reviews: tuple[tuple[SourceRange, TextReview], ...]
    chunking_range: TextRange
    operations: tuple[UsageOperation, ...] = (
        UsageOperation.CHUNK_LOCAL, UsageOperation.SEARCH_BM25_LOCAL,
    )


def _verify_chunk(
    chunk: Chunk, block: TextBlock, bounds: TextRange, pages: dict[int, str],
    units: tuple[_TextUnit, ...],
) -> None:
    """Verify copied text and permit only the chunker's structural separators."""
    if (
        (chunk.document_id, chunk.doi, chunk.version, chunk.section_path)
        != (block.document_id, block.doi, block.version, block.section_path)
        or chunk.pdf_page_start != block.pdf_page
        or chunk.pdf_page_end != block.pdf_page
    ):
        raise ValueError("Generated chunk cannot be verified against its source")

    previous = None
    for span in chunk.source_ranges:
        if (
            span.pdf_page != block.pdf_page
            or any(type(offset) is not int for offset in (
                span.pdf_page, span.start, span.end, span.chunk_start, span.chunk_end,
            ))
            or not bounds.start <= span.start < span.end <= bounds.end
        ):
            raise ValueError("Generated chunk contains a span outside its reviewed range")
        if previous is None:
            if span.chunk_start != 0:
                raise ValueError("Generated chunk has unmapped leading text")
        elif (
            previous.end > span.start
            or pages[span.pdf_page][previous.end:span.start].strip()
            or chunk.text[previous.chunk_end:span.chunk_start] not in ("", " ", "\n\n")
        ):
            raise ValueError("Generated chunk has an invalid source gap")
        previous = span

    if (
        previous is None
        or previous.chunk_end != len(chunk.text)
        or not chunk.matches_source(pages)
    ):
        raise ValueError("Generated chunk cannot be verified against its source")

    # Replay the chunker's rendering to verify its separators as well as the
    # copied characters. The block's units are sorted by source start and end.
    start = chunk.source_ranges[0].start - bounds.start
    end = chunk.source_ranges[-1].end - bounds.start
    first = bisect_left(units, start, key=lambda unit: unit.start)
    last = bisect_left(units, end, key=lambda unit: unit.end) + 1
    if _render_window(units[first:last]) != (chunk.text, chunk.source_ranges):
        raise ValueError("Generated chunk has an invalid source gap or rendering")


class ReviewedSearchPipeline:
    """A single-document search snapshot with explicit invalidation.

    Authorization records must originate from a trusted review workflow.
    Serialize calls externally. On a rights or review change, call
    invalidate() before rebuilding with the latest records. The pipeline
    does not monitor revocations or retract results already returned.
    """

    def __init__(self) -> None:
        self._generation = 0
        self._snapshot: tuple[KeywordRetriever, dict[str, ChunkApproval]] | None = None

    def invalidate(self) -> None:
        """Discard the current retriever and approval records."""
        self._generation += 1
        self._snapshot = None

    def rebuild(
        self,
        parsed: ParsedPdf,
        reviews: Iterable[TextReview],
        *,
        version: str,
        permission: ScopedUsagePermission | None = None,
        source_file_sha256: str | None = None,
    ) -> None:
        """Replace the snapshot using the supplied document and approvals.

        Missing records leave search empty. If validation raises, the exception
        propagates and the previous snapshot stays invalidated.

        The trusted caller must hash the same source bytes used to create
        parsed. This method compares provided digests and cannot prove that
        parsed came from those bytes.
        """
        self.invalidate()
        generation = self._generation
        if (
            not isinstance(permission, ScopedUsagePermission)
            or not isinstance(source_file_sha256, str)
            or not _matches_scoped_source(
                permission, parsed.document_id, parsed.doi, version, source_file_sha256,
            )
        ):
            return

        records = tuple(reviews)
        if generation != self._generation:
            return
        blocks = _quality_reviewed_blocks(parsed, records, version=version)
        if generation != self._generation or not blocks:
            return

        pages = {page.page_number: page.text for page in parsed.pages}
        reviews_by_location = {
            (review.pdf_page, review.source_range): review for review in records
        }

        def allows(operation: UsageOperation, page: int, bounds: TextRange) -> bool:
            return is_usage_allowed(
                permission, operation,
                document_id=parsed.document_id, doi=parsed.doi, version=version,
                source_file_sha256=source_file_sha256, pdf_page=page,
                source_range=bounds, page_text=pages[page],
            ) is True

        approvals: dict[str, ChunkApproval] = {}
        seen_ids: set[str] = set()
        for block in blocks:
            if block.source_start is None or block.source_end is None:
                raise ValueError("Reviewed block is missing source offsets")
            bounds = TextRange(block.source_start, block.source_end)
            can_chunk = allows(UsageOperation.CHUNK_LOCAL, block.pdf_page, bounds)
            if generation != self._generation:
                return
            if not can_chunk:
                continue
            review = reviews_by_location[(block.pdf_page, bounds)]
            chunks = chunk_text((block,))
            if generation != self._generation:
                return
            units = tuple(_text_units(block))
            for chunk in chunks:
                _verify_chunk(chunk, block, bounds, pages, units)
                if chunk.chunk_id in seen_ids:
                    raise ValueError("Generated chunk ID is duplicated")
                seen_ids.add(chunk.chunk_id)
                can_search = all(
                    allows(UsageOperation.SEARCH_BM25_LOCAL, span.pdf_page, TextRange(span.start, span.end))
                    for span in chunk.source_ranges
                )
                if generation != self._generation:
                    return
                if not can_search:
                    continue
                approvals[chunk.chunk_id] = ChunkApproval(
                    chunk, permission, tuple((span, review) for span in chunk.source_ranges), bounds,
                )

        if not approvals:
            return

        def is_approved(chunk: Chunk) -> bool:
            approval = approvals.get(chunk.chunk_id)
            return approval is not None and approval.chunk is chunk

        retriever = KeywordRetriever(
            (approval.chunk for approval in approvals.values()), is_approved=is_approved
        )
        if generation == self._generation:
            self._snapshot = retriever, approvals

    def search(self, query: str, top_k: int = 5) -> tuple[SearchHit, ...]:
        snapshot = self._snapshot
        if snapshot is None:
            return ()
        hits = snapshot[0].search(query, top_k=top_k)
        return hits if self._snapshot is snapshot else ()

    def approval_for(self, chunk_id: str) -> ChunkApproval | None:
        """Return provenance for a chunk in the current snapshot, if present."""
        snapshot = self._snapshot
        if snapshot is None:
            return None
        approval = snapshot[1].get(chunk_id)
        return approval if self._snapshot is snapshot else None
