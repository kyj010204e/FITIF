import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from ai_data.benchmark_aihub_preprocess import benchmark
from ai_data.evaluate_step11a import mock_traces
from ai_data.gemma_step11_preflight import (
    ACCUMULATION_STEPS, accumulated_step, encode_probe, load_requests, parse_response, score_responses,
)
from ai_data.preprocess_aihub_71703 import prepare
from ai_data.step11a_cases import build_cases


class TrainingPreflightTests(unittest.TestCase):
    def test_four_scaled_backwards_then_one_optimizer_step(self):
        events = []
        optimizer = Mock()
        optimizer.zero_grad.side_effect = lambda **kwargs: events.append(("zero", kwargs))
        optimizer.step.side_effect = lambda: events.append(("step",))

        def loss_for(index):
            loss = Mock()
            loss.detach.return_value.item.return_value = index + 1
            loss.__truediv__ = Mock()
            loss.__truediv__.return_value.backward.side_effect = lambda: events.append(("backward", index))
            self.addCleanup(loss.__truediv__.assert_called_once_with, ACCUMULATION_STEPS)
            return loss

        losses, _ = accumulated_step(optimizer, loss_for, optimizer.step)
        self.assertEqual(losses, [1, 2, 3, 4])
        self.assertEqual(events, [("zero", {"set_to_none": True})] +
                         [("backward", i) for i in range(4)] + [("step",), ("zero", {"set_to_none": True})])
        optimizer.step.assert_called_once()

    def test_nonfinite_microbatch_prevents_optimizer_step(self):
        optimizer = Mock()
        loss = Mock()
        loss.detach.return_value.item.return_value = float("nan")
        with self.assertRaisesRegex(RuntimeError, "Non-finite"):
            accumulated_step(optimizer, lambda _: loss, optimizer.step)
        optimizer.step.assert_not_called()

    def test_document_level_signals_distinguish_explicit_zero_from_unknown(self):
        raw = {"audioFile": "12345_집.wav", "textFile": "12345_집.txt", "keyword": "집",
               "qa": [{"answer": "그때의 바람이 생각나요."}],
               "label_2": [{"대화자역할(공감)": 0, "대화자역할(질문)": True}]}
        self.assertEqual(prepare("r", raw, topic="집").dialogue_signals, ("0", "unknown"))

    def test_synthetic_benchmark_exercises_group_guards(self):
        report = benchmark(1200)
        self.assertEqual(sum(report["splits"].values()), 1200)
        self.assertEqual(report["groups_crossing_usable_splits"], 0)
        self.assertGreater(report["splits"]["quarantine"], 0)
        self.assertGreater(report["sample"], 0)

    def test_request_checksum_prevents_altered_suite(self):
        with tempfile.TemporaryDirectory() as folder:
            request = Path(folder) / "requests.jsonl"
            request.write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "checksum"):
                load_requests(request)

    def test_baseline_scoring_counts_invalid_response_without_substituting_an_answer(self):
        _, good = mock_traces(build_cases())
        rows = [{"id": item["id"], "response": json.dumps(
            {key: value for key, value in item.items() if key != "id"})} for item in good]
        self.assertEqual(score_responses(rows)["passed"], 100)
        rows[0]["response"] = '{"action":"answer","action":"insufficient"}'
        result = score_responses(rows)
        self.assertEqual((result["passed"], result["malformed"]), (99, 1))
        self.assertIsNone(parse_response('{"action":[],"answer":"","citations":[],"tool_calls":[]}'))
        with self.assertRaises(ValueError):
            score_responses(rows[:-1])

    def test_memory_probe_constructs_real_unpadded_length_and_mask(self):
        def mock_encoder(processor, turns):
            size = 32 + len(turns[0]["content"].split()) * 2
            return {"input_ids": [3] * size, "labels": [-100] * (size - 20) + [3] * 20}

        with patch("ai_data.gemma_step11_preflight.encode_dialogue", side_effect=mock_encoder):
            encoded = encode_probe(object(), 768)
        self.assertLessEqual(len(encoded["input_ids"]), 768)
        self.assertGreaterEqual(len(encoded["input_ids"]), 752)
        self.assertEqual(sum(x != -100 for x in encoded["labels"]), 20)
