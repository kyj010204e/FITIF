"""Combine independently validated document approvals in one BM25 snapshot."""

from dataclasses import dataclass
from typing import Iterable

from ..ingestion.chunker import Chunk
from ..ingestion.medical_context import EvidenceRef, MedicalContext
from ..ingestion.pdf_parser import ParsedPdf
from ..ingestion.review_gate import ScopedUsagePermission, TextReview, _permission_is_current
from .keyword_search import KeywordRetriever
from .pipeline import ChunkApproval, ReviewedSearchPipeline


@dataclass(frozen=True)
class ReviewedDocument:
    parsed: ParsedPdf
    reviews: tuple[TextReview, ...]
    version: str
    source_file_sha256: str
    permission: ScopedUsagePermission | None = None


@dataclass(frozen=True)
class ContextualSearchHit:
    score: float
    chunk: Chunk
    medical_context: MedicalContext
    related_evidence: tuple[Chunk, ...]


def _evidence_key(ref: EvidenceRef) -> tuple:
    return (ref.document_id, ref.version, ref.source_file_sha256.lower(), ref.pdf_page,
            ref.start, ref.end, ref.range_sha256.lower())


def _resolve_dependencies(
    records: dict[str, ChunkApproval],
) -> tuple[dict[str, ChunkApproval], dict[str, tuple[str, ...]]]:
    by_range: dict[tuple, set[str]] = {}
    for key, record in records.items():
        if not record.complete_review_range:
            continue
        _, review = record.span_reviews[0]
        bounds = record.chunking_range
        ref = EvidenceRef(review.document_id, record.chunk.version, record.permission.source_file_sha256,
                          review.pdf_page, bounds.start, bounds.end, review.source_sha256)
        by_range.setdefault(_evidence_key(ref), set()).add(key)

    edges: dict[str, set[str]] = {}
    blocked: set[str] = set()
    for key, record in records.items():
        refs = {ref for _, review in record.span_reviews for ref in review.required_evidence}
        targets: set[str] = set()
        for ref in refs:
            matches = by_range.get(_evidence_key(ref))
            if not matches or key in matches:
                blocked.add(key)
            else:
                targets.update(matches)
        edges[key] = targets

    while True:
        newly_blocked = {key for key, targets in edges.items() if key not in blocked and targets & blocked}
        if not newly_blocked:
            break
        blocked.update(newly_blocked)

    remaining = {key: record for key, record in records.items() if key not in blocked}
    related: dict[str, tuple[str, ...]] = {}
    for key in remaining:
        visited = {key}
        pending = list(edges[key])
        while pending:
            linked = pending.pop()
            if linked not in visited:
                visited.add(linked)
                pending.extend(edges[linked])
        related[key] = tuple(sorted(visited - {key}))
    return remaining, related


class ReviewedCorpus:
    """Use trusted approval records and externally serialized operations."""

    def __init__(self) -> None:
        self._generation = 0
        self._snapshot: tuple[KeywordRetriever, dict[str, ChunkApproval], dict[str, tuple[str, ...]]] | None = None
        self._revoked_documents: set[str] = set()

    def invalidate(self) -> None:
        self._generation += 1
        self._snapshot = None

    def _publish(self, records: dict[str, ChunkApproval], generation: int) -> None:
        if not records or generation != self._generation:
            return
        records, related = _resolve_dependencies({
            key: record for key, record in records.items() if _permission_is_current(record.permission)
        })
        if not records:
            return
        retriever = KeywordRetriever(
            (record.chunk for record in records.values()),
            is_approved=lambda chunk: (
                chunk.chunk_id in records and records[chunk.chunk_id].chunk is chunk
            ),
        )
        if generation == self._generation:
            self._snapshot = retriever, records, related

    def rebuild(self, documents: Iterable[ReviewedDocument]) -> None:
        """Replace the corpus and fail closed if reviewed data is inconsistent."""
        self.invalidate()
        generation = self._generation
        seen: dict[tuple[str, str], ReviewedDocument] = {}
        records: dict[str, ChunkApproval] = {}
        for document in documents:
            if generation != self._generation:
                return
            if document.parsed.document_id in self._revoked_documents:
                continue
            key = document.parsed.document_id, document.parsed.edition_id or document.version
            if key in seen:
                if seen[key] is document:
                    continue
                raise ValueError("Duplicate document edition in corpus")
            seen[key] = document
            pipeline = ReviewedSearchPipeline()
            pipeline.rebuild(
                document.parsed, document.reviews, version=document.version,
                permission=document.permission, source_file_sha256=document.source_file_sha256,
            )
            for record in pipeline.approved_chunks():
                if record.chunk.chunk_id in records:
                    raise ValueError("Duplicate chunk identity in corpus")
                records[record.chunk.chunk_id] = record
        self._publish(records, generation)

    def invalidate_document(self, document_id: str) -> None:
        """Block all editions for this corpus instance and recompute BM25 statistics."""
        snapshot = self._snapshot
        self._revoked_documents.add(document_id)
        self.invalidate()
        if snapshot is not None:
            self._publish({
                chunk_id: record for chunk_id, record in snapshot[1].items()
                if record.chunk.document_id != document_id
            }, self._generation)

    def search(self, query: str, top_k: int = 5) -> tuple[ContextualSearchHit, ...]:
        self._remove_expired()
        snapshot = self._snapshot
        if snapshot is None:
            return ()
        ranked = snapshot[0].search(query, top_k=top_k)
        if self._snapshot is not snapshot:
            return ()
        return self._materialize(snapshot, ((hit.chunk.chunk_id, hit.score) for hit in ranked), top_k)

    def embedding_candidates(self) -> tuple[Chunk, ...]:
        """Return currently searchable chunks with independently verified embedding rights."""
        self._remove_expired()
        snapshot = self._snapshot
        if snapshot is None:
            return ()
        return tuple(record.chunk for record in snapshot[1].values() if record.embedding_allowed)

    def resolve_ranking(self, ranked: Iterable[tuple[str, float]], top_k: int) -> tuple[ContextualSearchHit, ...]:
        """Resolve IDs to live context and dependencies from the approved snapshot."""
        self._remove_expired()
        snapshot = self._snapshot
        return self._materialize(snapshot, ranked, top_k) if snapshot is not None else ()

    def _materialize(self, snapshot, ranked, top_k: int) -> tuple[ContextualSearchHit, ...]:
        _, records, related = snapshot
        hits = []
        for key, score in ranked:
            if len(hits) >= top_k:
                break
            if key in records:
                chunk = records[key].chunk
                hits.append(ContextualSearchHit(
                    score, chunk, chunk.medical_context, tuple(records[ref].chunk for ref in related[key]),
                ))
        self._remove_expired()
        return tuple(hits) if self._snapshot is snapshot else ()

    def approval_for(self, chunk_id: str) -> ChunkApproval | None:
        self._remove_expired()
        snapshot = self._snapshot
        if snapshot is None:
            return None
        approval = snapshot[1].get(chunk_id)
        return approval if self._snapshot is snapshot else None

    def _remove_expired(self) -> None:
        snapshot = self._snapshot
        if snapshot is None:
            return
        records = {key: record for key, record in snapshot[1].items()
                   if _permission_is_current(record.permission)}
        if len(records) != len(snapshot[1]):
            self.invalidate()
            self._publish(records, self._generation)
