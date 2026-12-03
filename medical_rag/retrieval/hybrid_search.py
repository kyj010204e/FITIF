"""Reciprocal rank fusion over the corpus and its separately authorized vectors."""

from dataclasses import dataclass
from math import isfinite
from typing import Callable, Iterable, Literal, Sequence

from ..ingestion.chunker import Chunk
from .applicability import PatientContext, assess_applicability
from .corpus import ContextualSearchHit, ReviewedCorpus
from .embeddings import EmbeddingInputError, LocalEmbedder, LocalVectorIndex
from .query_expansion import expand_korean_query


def reciprocal_rank_fusion(
    *rankings: Iterable[str], rank_constant: int = 60, weights: Sequence[float] | None = None,
) -> tuple[tuple[str, float], ...]:
    if type(rank_constant) is not int or rank_constant < 1:
        raise ValueError("RRF rank constant must be a positive integer")
    weights = (1.0,) * len(rankings) if weights is None else weights
    if len(weights) != len(rankings) or any(not isfinite(weight) or weight <= 0 for weight in weights):
        raise ValueError("Each ranking must have a positive finite weight")
    scores: dict[str, float] = {}
    for ranking, weight in zip(rankings, weights, strict=True):
        for rank, key in enumerate(dict.fromkeys(ranking), start=1):
            scores[key] = scores.get(key, 0.0) + weight / (rank_constant + rank)
    return tuple(sorted(scores.items(), key=lambda pair: (-pair[1], pair[0])))


@dataclass(frozen=True)
class EvidenceSearchPolicy:
    mode: Literal["vector", "rrf"]
    minimum_similarity: float
    lexical_only_minimum: float | None = None
    vector_weight: float = 1.0

    def __post_init__(self) -> None:
        if self.mode not in {"vector", "rrf"} or not 0 < self.minimum_similarity <= 1:
            raise ValueError("Invalid evidence search mode or cosine threshold")
        if not isfinite(self.vector_weight) or self.vector_weight <= 0:
            raise ValueError("Vector weight must be positive and finite")
        if self.lexical_only_minimum is not None and (
            not isfinite(self.lexical_only_minimum) or self.lexical_only_minimum <= 0
        ):
            raise ValueError("Lexical-only threshold must be positive and finite")

    def rank(self, lexical, dense) -> tuple[tuple[str, float], ...]:
        eligible = tuple((key, score) for key, score in dense if score >= self.minimum_similarity)
        if self.mode == "vector":
            return eligible
        dense_ids = {key for key, _ in eligible}
        lexical_ids = (
            key for key, score in lexical
            if key in dense_ids or (self.lexical_only_minimum is not None and score >= self.lexical_only_minimum)
        )
        return reciprocal_rank_fusion(lexical_ids, (key for key, _ in eligible), weights=(1, self.vector_weight))


@dataclass(frozen=True)
class GenerationEvidence:
    status: Literal["evidence_found", "insufficient_evidence"]
    hits: tuple[ContextualSearchHit, ...] = ()
    missing_fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class EvidenceQuestion:
    text: str
    intent: str | None


class HybridMedicalSearch:
    """Use a trusted offline embedder and the corpus' authorization snapshots."""

    def __init__(
        self, corpus: ReviewedCorpus, embedder: LocalEmbedder, *,
        minimum_similarity: float, candidate_depth: int = 20,
    ) -> None:
        if type(candidate_depth) is not int or candidate_depth < 1:
            raise ValueError("Candidate depth must be a positive integer")
        self._corpus = corpus
        self._embedder = embedder
        self._candidate_depth = candidate_depth
        self._index = LocalVectorIndex(embedder.dimension, minimum_similarity=minimum_similarity)
        self._indexed_chunks: dict[str, Chunk] = {}

    def _eligible_chunks(self) -> dict[str, Chunk]:
        return {chunk.chunk_id: chunk for chunk in self._corpus.embedding_candidates()}

    def _prune_vectors(self) -> None:
        allowed = self._eligible_chunks()
        self._indexed_chunks = {
            key: chunk for key, chunk in self._indexed_chunks.items() if allowed.get(key) is chunk
        }
        self._index.retain(set(self._indexed_chunks))

    def rebuild_vectors(self) -> None:
        """Encode only current, explicitly approved passages. Failed builds stay empty."""
        self._index.replace({})
        self._indexed_chunks.clear()
        vectors = {}
        candidates = self._eligible_chunks()
        for key, chunk in candidates.items():
            if self._eligible_chunks().get(key) is chunk:
                vectors[key] = tuple(self._embedder.embed_passage(chunk.text))
        allowed = self._eligible_chunks()
        verified = {key: candidates[key] for key in vectors if allowed.get(key) is candidates[key]}
        self._index.replace({key: vectors[key] for key in verified})
        self._indexed_chunks = verified

    def search(self, query: str, top_k: int = 5) -> tuple[ContextualSearchHit, ...]:
        return self._search(query, top_k, None)

    def _search(
        self, query: str, top_k: int, policy: EvidenceSearchPolicy | None,
    ) -> tuple[ContextualSearchHit, ...]:
        if top_k <= 0 or not query.strip():
            return ()
        depth = max(top_k, self._candidate_depth)
        plan = expand_korean_query(query)
        self._prune_vectors()
        dense = ()
        if self._index:
            query_vector = self._embedder.embed_query(plan.original)
            self._prune_vectors()
            dense = self._index.search(query_vector, depth)
        lexical = self._corpus.search(plan.lexical_query, top_k=depth)
        self._prune_vectors()
        lexical = tuple((hit.chunk.chunk_id, hit.score) for hit in lexical)
        dense = tuple((key, score) for key, score in dense if key in self._indexed_chunks)
        if policy is None:
            ranked = reciprocal_rank_fusion((key for key, _ in lexical), (key for key, _ in dense))
        else:
            ranked = policy.rank(lexical, dense)
        return self._corpus.resolve_ranking(ranked, top_k)

    def search_for_generation(
        self, clauses: Sequence[str], *, policy: EvidenceSearchPolicy,
        is_applicable: Callable[[str, ContextualSearchHit], bool], top_k: int = 5,
    ) -> GenerationEvidence:
        """Require every explicit clause to have current and applicable evidence."""
        if isinstance(clauses, str) or not clauses or any(
            not isinstance(clause, str) or not clause.strip() for clause in clauses
        ):
            return GenerationEvidence("insufficient_evidence")
        groups = []
        for clause in clauses:
            try:
                hits = self._search(clause, top_k, policy)
            except EmbeddingInputError:
                return GenerationEvidence("insufficient_evidence")
            hits = tuple(hit for hit in hits if is_applicable(clause, hit) is True)
            if not hits:
                return GenerationEvidence("insufficient_evidence")
            groups.append(hits)
        candidates = {hit.chunk.chunk_id: hit for hits in groups for hit in hits}
        live = {
            hit.chunk.chunk_id: hit for hit in self._corpus.resolve_ranking(
                ((key, hit.score) for key, hit in candidates.items()), len(candidates),
            ) if candidates[hit.chunk.chunk_id].chunk is hit.chunk
            and candidates[hit.chunk.chunk_id].related_evidence == hit.related_evidence
        }
        if any(not any(hit.chunk.chunk_id in live for hit in hits) for hits in groups):
            return GenerationEvidence("insufficient_evidence")
        return GenerationEvidence("evidence_found", tuple(live.values()))

    def search_for_patient(
        self, questions: Sequence[EvidenceQuestion], patient: PatientContext, *,
        policy: EvidenceSearchPolicy, top_k: int = 5,
    ) -> GenerationEvidence:
        """Use trusted caller-supplied intents and patient facts, without text inference."""
        intents = {}
        for question in questions:
            if not isinstance(question, EvidenceQuestion) or not isinstance(question.text, str):
                return GenerationEvidence("insufficient_evidence")
            if question.text in intents and intents[question.text] != question.intent:
                return GenerationEvidence("insufficient_evidence")
            intents[question.text] = question.intent

        missing = {}
        supported = set()

        def applicable(clause, hit):
            if not hit.medical_context.supports_primary_answer(intents[clause]):
                return False
            scopes = (hit.medical_context, *(chunk.medical_context for chunk in hit.related_evidence))
            decisions = tuple(assess_applicability(patient, scope, intents[clause]) for scope in scopes)
            if any(decision.status == "incompatible" for decision in decisions):
                return False
            if all(decision.status == "applicable" for decision in decisions):
                supported.add(clause)
                return True
            missing.setdefault(clause, set()).update(field for decision in decisions for field in decision.missing)
            return False

        result = self.search_for_generation(tuple(intents), policy=policy, is_applicable=applicable, top_k=top_k)
        if result.status == "insufficient_evidence":
            fields = {field for clause, values in missing.items() if clause not in supported for field in values}
            return GenerationEvidence(result.status, missing_fields=tuple(sorted(fields)))
        return result
