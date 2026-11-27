import math
import os
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from medical_rag.evaluation.search_benchmark import ranking_metrics, run_benchmark
from medical_rag.evaluation.independent_search_data import VALIDATION_PASSAGES, VALIDATION_QUERIES
from medical_rag.evaluation.synthetic_search_data import PASSAGES, QUERIES
from medical_rag.retrieval.e5_embedder import E5SmallEmbedder, EncodedText


class E5AdapterTests(unittest.TestCase):
    def setUp(self):
        self.adapter = object.__new__(E5SmallEmbedder)
        self.adapter._batch_size = 2
        self.adapter._torch = SimpleNamespace(inference_mode=nullcontext)
        self.states = Mock()
        self.mask = MagicMock()
        self.adapter._model = Mock(return_value=SimpleNamespace(last_hidden_state=self.states))
        pooled = MagicMock()
        self.states.masked_fill.return_value.sum.return_value = pooled
        pooled.__truediv__.return_value.tolist.side_effect = self._rows
        self.adapter._tokenizer = Mock(side_effect=self._tokenize)

    def _rows(self):
        batch = self.adapter._tokenizer.call_args.args[0]
        return [[3.0, 4.0] + [0.0] * 382 for _ in batch]

    def _tokenize(self, batch, **options):
        if options.get("return_length"):
            return {"length": [513 if "oversized" in text else 7 for text in batch]}
        return {"attention_mask": self.mask}

    def test_prefixes_batches_normalization_and_masking(self):
        vectors = self.adapter.embed_passages(("첫째", "second", "셋째"))
        self.assertEqual([item.token_count for item in vectors], [7, 7, 7])
        self.assertTrue(all(math.isclose(math.hypot(*item.vector), 1) for item in vectors))
        self.assertEqual(vectors[0].vector[:2], (0.6, 0.8))
        self.assertEqual(self.adapter.embed_query("질문")[:2], (0.6, 0.8))
        calls = self.adapter._tokenizer.call_args_list
        self.assertEqual([call.args[0] for call in calls[::2]],
                         [["passage: 첫째", "passage: second"], ["passage: 셋째"], ["query: 질문"]])
        self.assertEqual(self.mask.unsqueeze.call_count, 3)
        self.assertEqual(self.states.masked_fill.call_count, 3)
        self.assertEqual(self.mask.unsqueeze.return_value.sum.call_count, 3)

    def test_truncation_is_detected_and_rejected_unless_requested(self):
        with self.assertRaisesRegex(ValueError, "512"):
            self.adapter.embed_query("oversized")
        self.adapter._model.assert_not_called()
        truncated, = self.adapter.embed_queries(("oversized",), allow_truncation=True)
        self.assertTrue(truncated.truncated)
        self.assertEqual(truncated.token_count, 513)
        self.assertEqual(self.adapter._tokenizer.call_args.kwargs["max_length"], 512)

    def test_load_requires_local_snapshot_before_importing_model_libraries(self):
        with patch.object(Path, "is_file", return_value=False), self.assertRaises(FileNotFoundError):
            E5SmallEmbedder(Path("missing-model"))

    def test_loader_requires_safetensors_and_uses_offline_cpu_settings(self):
        tokenizer_factory = Mock()
        model = Mock(config=SimpleNamespace(hidden_size=384))
        model_factory = Mock()
        model_factory.from_pretrained.return_value = model
        modules = {
            "torch": SimpleNamespace(),
            "transformers": SimpleNamespace(AutoModel=model_factory, AutoTokenizer=tokenizer_factory),
        }
        with patch.dict("sys.modules", modules), patch.object(Path, "is_file", return_value=True):
            E5SmallEmbedder(Path("local-e5"))
        self.assertEqual(model_factory.from_pretrained.call_args.kwargs, {
            "use_safetensors": True, "local_files_only": True, "trust_remote_code": False,
        })
        self.assertTrue(tokenizer_factory.from_pretrained.call_args.kwargs["local_files_only"])
        model.to.assert_called_once_with("cpu")
        model.to.return_value.eval.assert_called_once_with()


class SearchBenchmarkTests(unittest.TestCase):
    def test_independent_dataset_has_distinct_passages_queries_and_required_categories(self):
        self.assertTrue(set(PASSAGES.values()).isdisjoint(VALIDATION_PASSAGES.values()))
        self.assertTrue({query.text for query in QUERIES}.isdisjoint(
            clause for query in VALIDATION_QUERIES for clause in query.clauses
        ))
        for language in ("ko", "en"):
            queries = [query for query in VALIDATION_QUERIES if query.language == language]
            self.assertEqual(
                {query.kind for query in queries}, {"everyday", "stt", "compound", "wrong_context", "unrelated"},
            )
            self.assertTrue(all(query.relevant_ids <= VALIDATION_PASSAGES.keys() for query in queries))
            self.assertTrue(any(len(query.clauses) > 1 and not query.relevant_ids for query in queries))

    def test_dataset_is_bilingual_with_grounded_and_negative_judgments(self):
        self.assertEqual((len(PASSAGES), len(QUERIES)), (24, 56))
        self.assertEqual(len({query.text for query in QUERIES}), len(QUERIES))
        for language in ("en", "ko"):
            queries = [query for query in QUERIES if query.language == language]
            self.assertEqual(sum(not query.relevant_ids for query in queries), 4)
            self.assertTrue(all(query.relevant_ids <= PASSAGES.keys() for query in queries))

    def test_metrics_use_cutoff_unique_ids_and_separate_negative_denominator(self):
        report = ranking_metrics([
            (("noise", "noise", "r1", "r2"), {"r1", "r2"}),
            (("noise",), set()),
            ((), set()),
        ], 2)
        self.assertEqual(report["recall_at_k"], 0.5)
        self.assertEqual(report["recall_by_cutoff"], {1: 0.0, 2: 0.5, 3: 1.0, 5: 1.0})
        self.assertEqual(report["mrr"], 0.5)
        self.assertAlmostEqual(report["ndcg_at_k"], 1 / (1 + math.log2(3)))
        self.assertEqual(report["negative_false_hit_count"], 1)
        self.assertEqual(report["negative_false_hit_rate_at_k"], 0.5)

    def test_benchmark_runs_three_independent_paths_with_fake_vectors(self):
        embedder = Mock(dimension=2)
        embedder.embed_passages.return_value = tuple(EncodedText((1, 0), 7, False) for _ in PASSAGES)
        embedder.embed_query.return_value = (0, 1)
        report = run_benchmark(embedder=embedder)
        self.assertEqual(set(report["methods"]), {"bm25", "vector", "rrf"})
        self.assertEqual(report["methods"]["vector"]["all"]["mrr"], 0.0)
        self.assertEqual(report["methods"]["rrf"]["all"], report["methods"]["bm25"]["all"])
        self.assertGreaterEqual(report["methods"]["rrf"]["latency_ms_mean"], 0)
        embedder.embed_passages.assert_called_once_with(tuple(PASSAGES.values()))
        self.assertEqual(embedder.embed_query.call_count, 2 * len(QUERIES))

    def test_bm25_baseline_does_not_require_model(self):
        report = run_benchmark()
        self.assertEqual(set(report["methods"]), {"bm25"})
        self.assertIsNone(report["vector_build_seconds"])
        self.assertGreater(report["methods"]["bm25"]["all"]["recall_at_k"], 0)


class ApprovedE5IntegrationTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("FITIF_APPROVED_E5_TEST_DIR"), "Requires an approved local E5 snapshot")
    def test_local_cpu_embedding_with_network_blocked(self):
        directory = Path(os.environ["FITIF_APPROVED_E5_TEST_DIR"])
        with (
            patch("socket.socket.connect", side_effect=AssertionError("Unexpected network connection")),
            patch("socket.getaddrinfo", side_effect=AssertionError("Unexpected DNS lookup")),
        ):
            adapter = E5SmallEmbedder(directory, batch_size=2)
            query = adapter.embed_query("설정 동기화")
            passages = adapter.embed_passages(("Sync settings between devices.", "설정을 동기화합니다."))
            standalone = adapter.embed_passage("Sync settings between devices.")
            with self.assertRaisesRegex(ValueError, "512"):
                adapter.embed_query("sample " * 600)

        self.assertEqual(next(adapter._model.parameters()).device.type, "cpu")
        self.assertEqual(len(query), 384)
        self.assertAlmostEqual(math.hypot(*query), 1)
        for passage in passages:
            self.assertFalse(passage.truncated)
            self.assertAlmostEqual(math.hypot(*passage.vector), 1)
        self.assertLess(max(abs(a - b) for a, b in zip(standalone, passages[0].vector, strict=True)), 1e-5)
