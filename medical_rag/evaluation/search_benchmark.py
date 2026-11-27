"""Compare local retrieval methods against the built-in synthetic judgments."""

import argparse
import json
import math
import sys
from pathlib import Path
from statistics import fmean, median
from time import perf_counter

from ..ingestion.chunker import Chunk
from ..retrieval.e5_embedder import E5SmallEmbedder
from ..retrieval.embeddings import LocalVectorIndex
from ..retrieval.hybrid_search import reciprocal_rank_fusion
from ..retrieval.keyword_search import KeywordRetriever
from ..retrieval.query_expansion import expand_korean_query
from .synthetic_search_data import PASSAGES, QUERIES


def ranking_metrics(samples, k: int) -> dict:
    """Macro-average binary judgments. Score no-answer cases separately."""
    if type(k) is not int or k < 1:
        raise ValueError("K must be a positive integer")
    recalls = {cutoff: [] for cutoff in sorted({1, 3, 5, k})}
    reciprocal_ranks, ndcgs, false_hits = [], [], []
    for ranking, relevant in samples:
        unique = tuple(dict.fromkeys(ranking))
        if not relevant:
            false_hits.append(bool(unique[:k]))
            continue
        positions = [rank for rank, key in enumerate(unique, 1) if key in relevant]
        top = [rank for rank in positions if rank <= k]
        for cutoff, values in recalls.items():
            values.append(sum(rank <= cutoff for rank in positions) / len(relevant))
        reciprocal_ranks.append(1 / positions[0] if positions else 0.0)
        ideal_dcg = sum(1 / math.log2(rank + 1) for rank in range(1, min(k, len(relevant)) + 1))
        ndcgs.append(sum(1 / math.log2(rank + 1) for rank in top) / ideal_dcg)
    return {
        "recall_at_k": fmean(recalls[k]) if recalls[k] else None,
        "recall_by_cutoff": {cutoff: fmean(values) if values else None
                             for cutoff, values in recalls.items()},
        "mrr": fmean(reciprocal_ranks) if reciprocal_ranks else None,
        "ndcg_at_k": fmean(ndcgs) if ndcgs else None,
        "negative_queries": len(false_hits),
        "negative_false_hit_count": sum(false_hits),
        "negative_false_hit_rate_at_k": fmean(false_hits) if false_hits else None,
    }


def peak_rss_bytes() -> int | None:
    """Report the OS process high-water mark, including Python and native memory."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class MemoryCounters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        process = ctypes.WinDLL("kernel32").GetCurrentProcess
        process.restype = wintypes.HANDLE
        get_info = ctypes.WinDLL("psapi").GetProcessMemoryInfo
        get_info.argtypes = (wintypes.HANDLE, ctypes.POINTER(MemoryCounters), wintypes.DWORD)
        get_info.restype = wintypes.BOOL
        counters = MemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        if get_info(process(), ctypes.byref(counters), counters.cb):
            return counters.PeakWorkingSetSize
    elif sys.platform in {"linux", "darwin"}:
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return peak if sys.platform == "darwin" else peak * 1024
    return None


def run_benchmark(*, k: int = 5, embedder=None, minimum_similarity: float = 0.8) -> dict:
    if type(k) is not int or k < 1:
        raise ValueError("K must be a positive integer")
    chunks = {
        key: Chunk(key, key, None, "synthetic-v1", ("App help",), 1, 1, text, len(text.split()))
        for key, text in PASSAGES.items()
    }
    bm25 = KeywordRetriever(chunks.values(), is_approved=lambda chunk: chunks.get(chunk.chunk_id) is chunk)
    depth = len(chunks)
    vectors = None
    build_seconds = None
    document_embedding_seconds = None
    if embedder is not None:
        start = perf_counter()
        vectors = LocalVectorIndex(embedder.dimension, minimum_similarity=minimum_similarity)
        encode_start = perf_counter()
        encoded = embedder.embed_passages(tuple(PASSAGES.values()))
        document_embedding_seconds = perf_counter() - encode_start
        vectors.replace({key: result.vector for key, result in zip(PASSAGES, encoded, strict=True)})
        build_seconds = perf_counter() - start

    def sparse(query):
        plan = expand_korean_query(query)
        return tuple(hit.chunk.chunk_id for hit in bm25.search(plan.lexical_query, top_k=depth))

    def dense(query):
        return tuple(key for key, _ in vectors.search(embedder.embed_query(query), depth))

    def hybrid(query):
        # Measure an independent request, including both candidate searches and fusion.
        return tuple(key for key, _ in reciprocal_rank_fusion(sparse(query), dense(query)))

    methods = {"bm25": sparse}
    if vectors is not None:
        methods.update(vector=dense, rrf=hybrid)
    scores = {}
    for name, search in methods.items():
        samples, latencies = [], []
        for query in QUERIES:
            start = perf_counter()
            ranking = search(query.text)
            latencies.append((perf_counter() - start) * 1000)
            samples.append((ranking, query.relevant_ids))
        scores[name] = {
            "all": ranking_metrics(samples, k),
            "by_language": {
                language: ranking_metrics(
                    (sample for query, sample in zip(QUERIES, samples) if query.language == language), k,
                )
                for language in ("ko", "en")
            },
            "latency_ms_mean": fmean(latencies),
            "latency_ms_p50": median(latencies),
            "latency_ms_p95": sorted(latencies)[math.ceil(0.95 * len(latencies)) - 1],
        }
    return {
        "k": k, "ranking_depth": depth, "queries": len(QUERIES), "passages": depth,
        "minimum_similarity": minimum_similarity if vectors is not None else None,
        "document_embedding_seconds": document_embedding_seconds,
        "vector_build_seconds": build_seconds, "peak_rss_bytes": peak_rss_bytes(), "methods": scores,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", type=Path, help="Approved local E5 snapshot. Omit for BM25 only.")
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--minimum-similarity", type=float, default=0.8)
    parser.add_argument("--cpu-threads", type=int, help="Set PyTorch intra-op CPU thread count.")
    args = parser.parse_args()
    model_load_seconds = None
    embedder = None
    if args.model_dir is not None:
        start = perf_counter()
        if args.cpu_threads is not None:
            if args.cpu_threads < 1:
                parser.error("--cpu-threads must be positive")
            import torch
            torch.set_num_threads(args.cpu_threads)
        embedder = E5SmallEmbedder(args.model_dir, batch_size=args.batch_size)
        model_load_seconds = perf_counter() - start
    report = run_benchmark(k=args.k, embedder=embedder, minimum_similarity=args.minimum_similarity)
    report["model_load_seconds"] = model_load_seconds
    report["cpu_threads"] = args.cpu_threads
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
