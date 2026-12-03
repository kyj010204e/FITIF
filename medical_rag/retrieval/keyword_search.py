"""CPU-only BM25 search over explicitly authorized in-memory chunks."""

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Callable, Iterable

from ..ingestion.chunker import Chunk


_WORD = re.compile(r"[가-힣]+|[^\W_가-힣]+")
_K1 = 1.2
_B = 0.75


def _tokens(text: str) -> list[str]:
    return _WORD.findall(unicodedata.normalize("NFKC", text).casefold())


@dataclass(frozen=True)
class SearchHit:
    """A relevance score and the original chunk with all its source metadata."""

    score: float
    chunk: Chunk


class KeywordRetriever:
    """Create a search snapshot containing only chunks approved by the caller.

    Chunk has no review or usage-permission field. The trusted is_approved
    callback must verify the exact chunk and its provenance against both the
    review and usage-permission records. An ID or known source offsets alone
    are insufficient. Missing approval or a result other than True excludes
    the chunk. Rebuild this snapshot after rights or review status changes.
    Scores measure term relevance, not medical validity.
    """

    def __init__(
        self,
        chunks: Iterable[Chunk],
        *,
        is_approved: Callable[[Chunk], bool] | None = None,
    ) -> None:
        self._documents: list[tuple[Chunk, Counter[str], int]] = []
        self._document_frequency: Counter[str] = Counter()
        self._average_length = 0.0
        if is_approved is None:
            return

        unique: dict[str, Chunk | None] = {}
        for chunk in chunks:
            if chunk.chunk_id not in unique:
                unique[chunk.chunk_id] = chunk
            elif unique[chunk.chunk_id] != chunk:
                # An ID with conflicting content or metadata cannot identify a source.
                unique[chunk.chunk_id] = None

        for chunk in unique.values():
            if chunk is None or is_approved(chunk) is not True:
                continue
            terms = _tokens(chunk.text)
            if not terms:
                continue
            frequencies = Counter(terms)
            self._documents.append((chunk, frequencies, len(terms)))
            self._document_frequency.update(frequencies.keys())

        if self._documents:
            self._average_length = sum(length for _, _, length in self._documents) / len(
                self._documents
            )

    def search(self, query: str, top_k: int = 5) -> tuple[SearchHit, ...]:
        """Rank matching chunks by BM25, using chunk ID to break score ties."""
        if top_k <= 0 or not self._documents:
            return ()

        total = len(self._documents)
        weights = {}
        for term in dict.fromkeys(_tokens(query)):
            frequency = self._document_frequency[term]
            if frequency:
                weights[term] = math.log1p((total - frequency + 0.5) / (frequency + 0.5))
        if not weights:
            return ()

        hits = []
        for chunk, frequencies, length in self._documents:
            normalization = _K1 * (1 - _B + _B * length / self._average_length)
            score = 0.0
            for term, weight in weights.items():
                count = frequencies[term]
                if count:
                    score += weight * count * (_K1 + 1) / (count + normalization)
            if score > 0:
                hits.append(SearchHit(score, chunk))

        hits.sort(key=lambda hit: (-hit.score, hit.chunk.chunk_id))
        return tuple(hits[:top_k])
