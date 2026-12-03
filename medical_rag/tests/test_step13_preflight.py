"""Test merge provenance with inert small files and no model dependencies."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ai_data import merge_gemma_adapter as procedure


class Step13PreflightTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.base, self.adapter = root / "base", root / "adapter"
        self.base.mkdir()
        self.adapter.mkdir()
        self.weights = self.base / "model.safetensors"
        self.weights.write_bytes(b"inert base fixture")
        self.adapter_weights = self.adapter / "adapter_model.safetensors"
        self.adapter_weights.write_bytes(b"inert adapter fixture")
        self.config = self.adapter / "adapter_config.json"
        self.config.write_text(json.dumps({"peft_type": "LORA", "task_type": "CAUSAL_LM", "r": 8,
                                          "lora_alpha": 16, "target_modules": ["v_proj", "q_proj"]}))
        base_config = self.base / "config.json"
        base_config.write_text(json.dumps({"model_type": "gemma4_unified",
                                           "architectures": ["Gemma4UnifiedForConditionalGeneration"]}))
        self.base_hashes = {"config.json": procedure.checksum(base_config)}
        self.metrics = root / "metrics.json"
        self.release = "a" * 64
        self.metrics.write_text(json.dumps({"base_revision": procedure.REVISION,
                                            "base_weight_sha256": procedure.checksum(self.weights),
                                            "release_manifest_sha256": self.release,
                                            "adapter_weight_sha256": procedure.checksum(self.adapter_weights),
                                            "tokenizer_sha256": self.base_hashes, "best_checkpoint": "checkpoint-1"}))
        self.metrics_hash = procedure.checksum(self.metrics)
        self.config_hash = procedure.checksum(self.config)
        self.enterContext(patch.object(procedure, "WEIGHT_SHA", procedure.checksum(self.weights)))
        self.enterContext(patch.object(procedure, "TOKENIZER_SHA", self.base_hashes))

    def verify(self, release=None):
        return procedure.preflight(self.base, self.adapter, self.metrics, self.metrics_hash, self.config_hash,
                                   release or self.release)

    def test_matching_release_base_and_adapter_pass_without_loading_a_model(self):
        self.assertEqual(self.verify()["release_manifest_sha256"], self.release)

    def test_other_release_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "metadata"):
            self.verify("b" * 64)

    def test_changed_metrics_are_rejected(self):
        self.metrics.write_text("{}")
        with self.assertRaisesRegex(ValueError, "metrics checksum"):
            self.verify()

    def test_changed_adapter_and_config_are_rejected(self):
        self.config.write_text("{}")
        with self.assertRaisesRegex(ValueError, "config checksum"):
            self.verify()
        self.adapter_weights.write_bytes(b"replaced")
        with self.assertRaisesRegex(ValueError, "weight checksum"):
            self.verify()

    def test_existing_destination_is_rejected_before_loading(self):
        with self.assertRaisesRegex(ValueError, "new destination"):
            procedure.merge(self.base, self.adapter, self.base, {})
