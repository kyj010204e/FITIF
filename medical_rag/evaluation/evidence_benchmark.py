"""Tune on the original synthetic set and evaluate once on the independent set."""

import argparse
import json
from dataclasses import asdict
from itertools import product
from pathlib import Path
from statistics import fmean
from time import perf_counter

from ..ingestion.chunker import Chunk
from ..retrieval.e5_embedder import E5SmallEmbedder
from ..retrieval.embeddings import LocalVectorIndex
from ..retrieval.hybrid_search import EvidenceSearchPolicy, reciprocal_rank_fusion
from ..retrieval.keyword_search import KeywordRetriever
from ..retrieval.query_expansion import expand_korean_query
from .search_benchmark import ranking_metrics
from .synthetic_search_data import PASSAGES, QUERIES


class SyntheticRanker:
    """Benchmark the production scoring policy on built-in, synthetic inputs."""

    def __init__(self, passages, model):
        self.model = model
        chunks = {
            key: Chunk(key, key, None, "synthetic-v1", ("Evaluation",), 1, 1, text, len(text.split()))
            for key, text in passages.items()
        }
        self.bm25 = KeywordRetriever(chunks.values(), is_approved=lambda chunk: chunks.get(chunk.chunk_id) is chunk)
        self.vector = LocalVectorIndex(model.dimension, minimum_similarity=0)
        encoded = model.embed_passages(tuple(passages.values()))
        self.vector.replace({key: item.vector for key, item in zip(passages, encoded, strict=True)})

    def candidates(self, text, *, sparse=True, dense=True):
        lexical = self.bm25.search(expand_korean_query(text).lexical_query, top_k=20) if sparse else ()
        vectors = self.vector.search(self.model.embed_query(text), 20) if dense else ()
        return tuple((hit.chunk.chunk_id, hit.score) for hit in lexical), vectors


def _ungated_rrf(sparse, dense):
    return reciprocal_rank_fusion(
        (key for key, _ in sparse), (key for key, score in dense if score >= 0.8),
    )


def tune(model):
    ranker = SyntheticRanker(PASSAGES, model)
    inputs = [ranker.candidates(query.text) for query in QUERIES]
    judged = [query.relevant_ids for query in QUERIES]

    def score(rank):
        return ranking_metrics(
            (([key for key, _ in rank(*pair)], relevant) for pair, relevant in zip(inputs, judged, strict=True)), 5,
        )

    thresholds = (0.8, 0.81, 0.82, 0.83, 0.84, 0.85)
    policies = [EvidenceSearchPolicy("vector", threshold) for threshold in thresholds]
    policies.extend(EvidenceSearchPolicy("rrf", threshold, lexical, weight)
                    for threshold, lexical, weight in product(thresholds, (None, 4.0, 6.0, 8.0), (0.5, 1.0, 2.0)))
    results = [(policy, score(policy.rank)) for policy in policies]
    # Choose the highest Recall@5 subject to at most 2/8 unrelated queries returning evidence.
    # Break ties by nDCG, fewer false returns, then the listed policy order.
    eligible = [item for item in results if item[1]["negative_false_hit_count"] <= 2]
    best, metrics = max(eligible, key=lambda item: (item[1]["recall_at_k"], item[1]["ndcg_at_k"],
                                                     -item[1]["negative_false_hit_count"]))
    return {
        "chosen": asdict(best), "metrics": metrics,
        "comparisons": {
            "ungated_rrf": score(_ungated_rrf),
            "vector": [(asdict(policy), values) for policy, values in results if policy.mode == "vector"],
            "best_with_lexical_fallback": [
                (asdict(policy), values) for policy, values in sorted(
                    (item for item in results if item[0].lexical_only_minimum is not None),
                    key=lambda item: (item[1]["negative_false_hit_count"], -item[1]["recall_at_k"]),
                )[:3]
            ],
        },
    }


def validate(model, policy):
    # The tuning path never imports the independent judgments.
    from .independent_search_data import VALIDATION_PASSAGES, VALIDATION_QUERIES

    ranker = SyntheticRanker(VALIDATION_PASSAGES, model)

    def ranked(text, method):
        sparse, dense = ranker.candidates(text, sparse=method != "e5_reference", dense=method != "bm25")
        if method == "bm25":
            return sparse
        if method == "e5_reference":
            return EvidenceSearchPolicy("vector", 0.8).rank(sparse, dense)
        if method == "legacy_rrf":
            return _ungated_rrf(sparse, dense)
        return policy.rank(sparse, dense)

    report = {}
    for method in ("bm25", "e5_reference", "legacy_rrf", "frozen_policy"):
        samples, timings = [], []
        for query in VALIDATION_QUERIES:
            start = perf_counter()
            groups = [ranked(clause, method) for clause in query.clauses]
            keys = tuple(dict.fromkeys(key for hits in groups for key, _ in hits[:5])) if all(groups) else ()
            timings.append(1000 * (perf_counter() - start))
            samples.append((keys, query.relevant_ids))
        report[method] = {
            "all": ranking_metrics(samples, 5),
            "language": {language: ranking_metrics(
                (sample for item, sample in zip(VALIDATION_QUERIES, samples, strict=True) if item.language == language), 5,
            ) for language in ("ko", "en")},
            "negative_by_kind": {
                kind: ranking_metrics((sample for item, sample in zip(VALIDATION_QUERIES, samples, strict=True)
                                       if item.kind == kind and not item.relevant_ids), 5)
                for kind in ("unrelated", "wrong_context", "compound")
            },
            "mean_ms": fmean(timings),
            "p95_ms": sorted(timings)[(95 * len(timings) + 99) // 100 - 1],
        }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("tune", "validate"))
    parser.add_argument("--model-dir", type=Path, required=True)
    args = parser.parse_args()
    import torch

    torch.set_num_threads(4)
    model = E5SmallEmbedder(args.model_dir)
    if args.stage == "tune":
        report = tune(model)
    else:
        from ..retrieval.evidence_policy import INITIAL_E5_POLICY

        report = validate(model, INITIAL_E5_POLICY)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
