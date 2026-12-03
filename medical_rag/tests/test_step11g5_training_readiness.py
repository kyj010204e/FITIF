"""Check offline capture comparison, collation and optimizer gating."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from ai_data.compare_step11g_vram import compare
from ai_data.gemma_step11_preflight import REVISION, WEIGHT_SHA
from ai_data.train_step12 import SETTINGS, check_collated_batch, require_clipped_gradients


class Step11G5ReadinessTests(unittest.TestCase):
    def setUp(self):
        working = TemporaryDirectory()
        self.addCleanup(working.cleanup)
        self.folder = Path(working.name)
        for limit in (512, 768, 1024):
            self.capture(limit)

    def capture(self, limit, **overrides):
        row = {"target_tokens": limit, "input_tokens": limit - 3, "assistant_tokens": 90,
               "gpu_total_bytes": 24_000, "gpu_free_before_probe_bytes": 12_000,
               "peak_allocated_bytes": 11_000, "peak_reserved_bytes": 13_000,
               "probe_seconds": 2.0, "optimizer": "torch.optim.AdamW", "seed": 42,
               "gradient_accumulation_steps": 4, "optimizer_steps": 1, "microbatch_losses": [1.8] * 4,
               "gradient_norm_before_clip": 116.0, "optimizer_state_parameters": 176,
               "weight_sha256": WEIGHT_SHA, "expected_revision": REVISION} | overrides
        (self.folder / f"probe-{limit}.json").write_text(json.dumps(row), encoding="utf-8")

    def test_comparison_records_loss_and_fingerprint_for_each_measured_length(self):
        rows = compare(self.folder)
        self.assertEqual([row["target_tokens"] for row in rows], [512, 768, 1024])
        self.assertEqual(rows[0]["mean_loss"], 1.8)
        self.assertEqual(len({row["sha256"] for row in rows}), 3)

    def test_comparison_rejects_inconsistent_metrics_or_optimizer_contract(self):
        for changes in ({"optimizer_steps": True}, {"peak_reserved_bytes": 100},
                        {"expected_revision": "different"}, {"microbatch_losses": [1.0] * 3}):
            with self.subTest(changes=changes):
                self.capture(512, **changes)
                with self.assertRaises(ValueError):
                    compare(self.folder)

    def test_comparison_rejects_different_workload(self):
        self.capture(512, assistant_tokens=89)
        with self.assertRaisesRegex(ValueError, "assistant_tokens"):
            compare(self.folder)

    def test_collation_preserves_tokens_and_masks_padding(self):
        rows = [{"input_ids": [1, 2], "attention_mask": [1, 1], "labels": [-100, 2]},
                {"input_ids": [3, 4, 5], "attention_mask": [1, 1, 1], "labels": [-100, 4, 5]}]
        columns = {"input_ids": [[0, 1, 2], [3, 4, 5]], "attention_mask": [[0, 1, 1], [1, 1, 1]],
                   "labels": [[-100, -100, 2], [-100, 4, 5]]}
        batch = {key: SimpleNamespace(tolist=lambda column=column: column) for key, column in columns.items()}
        check_collated_batch(batch, rows, 0)
        columns["labels"][0][0] = 0
        with self.assertRaisesRegex(ValueError, "unmasked padding"):
            check_collated_batch(batch, rows, 0)

    def test_training_norm_guard_rejects_invalid_values(self):
        self.assertEqual(SETTINGS["max_length"], 512)
        self.assertEqual(SETTINGS["max_grad_norm"], 1.0)
        require_clipped_gradients(1.0, 1.0)
        for norm in (float("nan"), float("inf"), 0.0, 1.01):
            with self.assertRaisesRegex(RuntimeError, "optimizer step blocked"):
                require_clipped_gradients(norm, 1.0)
