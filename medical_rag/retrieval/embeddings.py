"""Local embedding contract and an in-memory exact cosine index."""

import math
from numbers import Real
from typing import Mapping, Protocol, Sequence


class EmbeddingInputError(ValueError):
    """The text does not meet the encoder's input contract."""


class LocalEmbedder(Protocol):
    """Trusted offline adapter whose model and dimension stay fixed per instance."""

    @property
    def dimension(self) -> int: ...

    def embed_passage(self, text: str) -> Sequence[float]: ...

    def embed_query(self, text: str) -> Sequence[float]: ...


def _unit_vector(vector: Sequence[float], dimension: int) -> tuple[float, ...]:
    values = tuple(vector)
    if len(values) != dimension or any(
        isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value)
        for value in values
    ):
        raise ValueError("Invalid embedding coordinates or dimensions")
    norm = math.hypot(*values)
    if not math.isfinite(norm) or norm == 0:
        raise ValueError("Embedding norm must be finite and nonzero")
    return tuple(value / norm for value in values)


class LocalVectorIndex:
    """Store only chunk IDs and vectors. The caller must supply eligible IDs."""

    def __init__(self, dimension: int, *, minimum_similarity: float) -> None:
        if type(dimension) is not int or dimension < 1:
            raise ValueError("Embedding dimension must be a positive integer")
        if not math.isfinite(minimum_similarity) or not 0 <= minimum_similarity <= 1:
            raise ValueError("Minimum similarity must be between zero and one")
        self._dimension = dimension
        self._minimum_similarity = minimum_similarity
        self._vectors: dict[str, tuple[float, ...]] = {}

    def replace(self, vectors: Mapping[str, Sequence[float]]) -> None:
        self._vectors = {}
        self._vectors = {key: _unit_vector(value, self._dimension) for key, value in vectors.items()}

    def retain(self, eligible_ids: set[str]) -> None:
        for key in self._vectors.keys() - eligible_ids:
            del self._vectors[key]

    def __bool__(self) -> bool:
        return bool(self._vectors)

    def search(self, vector: Sequence[float], top_k: int) -> tuple[tuple[str, float], ...]:
        if top_k <= 0 or not self._vectors:
            return ()
        query = _unit_vector(vector, self._dimension)
        scores = [(key, min(1.0, math.fsum(a * b for a, b in zip(query, doc))))
                  for key, doc in self._vectors.items()]
        scores.sort(key=lambda pair: (-pair[1], pair[0]))
        return tuple(pair for pair in scores if pair[1] > 0 and pair[1] >= self._minimum_similarity)[:top_k]
