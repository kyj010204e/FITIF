"""In-memory keyword search built from validated usage and review records."""

from dataclasses import dataclass
from typing import Iterable

from ..ingestion.chunker import Chunk, SourceRange, chunk_text
from ..ingestion.pdf_parser import ParsedPdf
from ..ingestion.review_gate import TextReview, UsagePermission, approved_text_blocks
from .keyword_search import KeywordRetriever, SearchHit


@dataclass(frozen=True)
class ChunkApproval:
    """The exact generated chunk and the records supporting its source spans."""

    chunk: Chunk
    permission: UsagePermission
    span_reviews: tuple[tuple[SourceRange, TextReview], ...]


class ReviewedSearchPipeline:
    """A single-document search snapshot with explicit invalidation.

    Authorization records must originate from a trusted review workflow.
    Call invalidate() or rebuild() when those records change. This pipeline
    does not monitor revocations or retract results already returned.
    """

    def __init__(self) -> None:
        self._snapshot: tuple[KeywordRetriever, dict[str, ChunkApproval]] | None = None

    def invalidate(self) -> None:
        """Discard the current retriever and approval records."""
        self._snapshot = None

    def rebuild(
        self,
        parsed: ParsedPdf,
        reviews: Iterable[TextReview],
        *,
        version: str,
        permission: UsagePermission | None = None,
    ) -> None:
        """Replace the snapshot using the supplied document and approvals.

        Missing records leave search empty. If validation raises, the exception
        propagates and the previous snapshot stays invalidated.
        """
        self.invalidate()
        if permission is None:
            return

        records = tuple(reviews)
        blocks = approved_text_blocks(parsed, records, version=version, permission=permission)
        if not blocks:
            return

        pages = {page.page_number: page.text for page in parsed.pages}
        reviews_by_location: dict[tuple[int, tuple[str, ...]], list[TextReview]] = {}
        for review in records:
            reviews_by_location.setdefault((review.pdf_page, review.section_path), []).append(review)

        approvals: dict[str, ChunkApproval] = {}
        for chunk in chunk_text(blocks):
            if (
                (chunk.document_id, chunk.doi, chunk.version) != (parsed.document_id, parsed.doi, version)
                or not chunk.matches_source(pages)
                or chunk.chunk_id in approvals
            ):
                raise ValueError("Generated chunk cannot be verified against its source")

            span_reviews: list[tuple[SourceRange, TextReview]] = []
            for span in chunk.source_ranges:
                candidates = reviews_by_location.get((span.pdf_page, chunk.section_path), [])
                review = next(
                    (record for record in candidates
                     if record.source_range.start <= span.start < span.end <= record.source_range.end),
                    None,
                )
                if review is None:
                    raise ValueError("Generated chunk contains a span outside its reviewed range")
                span_reviews.append((span, review))
            approvals[chunk.chunk_id] = ChunkApproval(chunk, permission, tuple(span_reviews))

        def is_approved(chunk: Chunk) -> bool:
            approval = approvals.get(chunk.chunk_id)
            return approval is not None and approval.chunk is chunk

        retriever = KeywordRetriever(
            (approval.chunk for approval in approvals.values()), is_approved=is_approved
        )
        self._snapshot = retriever, approvals

    def search(self, query: str, top_k: int = 5) -> tuple[SearchHit, ...]:
        snapshot = self._snapshot
        return () if snapshot is None else snapshot[0].search(query, top_k=top_k)

    def approval_for(self, chunk_id: str) -> ChunkApproval | None:
        """Return provenance for a chunk in the current snapshot, if present."""
        snapshot = self._snapshot
        return None if snapshot is None else snapshot[1].get(chunk_id)
