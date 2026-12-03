"""Preflight and merge a verified STEP 12 LoRA adapter on the original CPU base."""

import argparse
from hashlib import file_digest
from importlib.metadata import version
import json
import os
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from .gemma_step11_preflight import REVISION, WEIGHT_SHA
from .normalize_evaluation_response import strict_json
from .step12_release import digest
from .train_step12 import LORA, TOKENIZER_SHA


def checksum(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def preflight(snapshot, adapter, metrics_path, metrics_sha, config_sha, release_sha):
    if not all(digest(value) for value in (metrics_sha, config_sha, release_sha)):
        raise ValueError("Require independently recorded lowercase SHA-256 values")
    if checksum(metrics_path) != metrics_sha:
        raise ValueError("Training metrics checksum mismatch")
    run = strict_json(metrics_path.read_text(encoding="utf-8"))
    weight_sha = run["adapter_weight_sha256"]
    if (run["base_revision"] != REVISION or run["base_weight_sha256"] != WEIGHT_SHA
            or run["release_manifest_sha256"] != release_sha or run["tokenizer_sha256"] != TOKENIZER_SHA
            or not digest(weight_sha) or not run["best_checkpoint"]):
        raise ValueError("Training metadata does not match the pinned base, tokenizer or release")
    if checksum(adapter / "adapter_model.safetensors") != weight_sha:
        raise ValueError("Adapter weight checksum mismatch")
    config_path = adapter / "adapter_config.json"
    if checksum(config_path) != config_sha:
        raise ValueError("Adapter config checksum mismatch")
    config = strict_json(config_path.read_text(encoding="utf-8"))
    if (config.get("peft_type") != "LORA" or config.get("task_type") != LORA["task_type"]
            or type(config.get("r")) is not int or config["r"] != LORA["r"]
            or config.get("lora_alpha") != LORA["lora_alpha"]
            or sorted(config.get("target_modules") or []) != sorted(LORA["target_modules"])):
        raise ValueError("Unexpected STEP 12 adapter configuration")
    if any(checksum(snapshot / name) != expected for name, expected in TOKENIZER_SHA.items()):
        raise ValueError("Base configuration/tokenizer checksum mismatch")
    if checksum(snapshot / "model.safetensors") != WEIGHT_SHA:
        raise ValueError("Original weight checksum mismatch")
    base = strict_json((snapshot / "config.json").read_text(encoding="utf-8"))
    if (base.get("model_type") != "gemma4_unified"
            or base.get("architectures") != ["Gemma4UnifiedForConditionalGeneration"]
            or base.get("quantization_config")):
        raise ValueError("Require the original nonquantized Gemma 4 Unified base")
    return {"base_revision": REVISION, "base_weight_sha256": WEIGHT_SHA, "tokenizer_sha256": TOKENIZER_SHA,
            "adapter_weight_sha256": weight_sha, "adapter_config_sha256": config_sha,
            "training_metrics_sha256": metrics_sha, "release_manifest_sha256": release_sha}


def merge(snapshot, adapter, destination, provenance):
    if destination.exists() or not destination.parent.is_dir():
        raise ValueError("Use a new destination in an existing private directory")
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      CUDA_VISIBLE_DEVICES="-1")
    import torch
    from peft import PeftModel
    from transformers import AutoModelForMultimodalLM, AutoProcessor

    base = AutoModelForMultimodalLM.from_pretrained(
        snapshot, local_files_only=True, trust_remote_code=False,
        use_safetensors=True, dtype=torch.bfloat16, device_map={"": "cpu"},
    )
    if base.config.model_type != "gemma4_unified" or getattr(base, "is_quantized", False):
        raise ValueError("Expected the original nonquantized Gemma 4 Unified checkpoint")
    merged = PeftModel.from_pretrained(base, adapter, local_files_only=True).merge_and_unload(safe_merge=True)
    with TemporaryDirectory(dir=destination.parent) as staging:
        output = Path(staging) / "merged"
        merged.save_pretrained(output, safe_serialization=True, max_shard_size="5GB")
        AutoProcessor.from_pretrained(snapshot, local_files_only=True, trust_remote_code=False).save_pretrained(output)
        for name in ("chat_template.jinja", "generation_config.json", "LICENSE"):
            if (snapshot / name).is_file():
                copyfile(snapshot / name, output / name)
        files = {path.relative_to(output).as_posix(): checksum(path)
                 for path in sorted(output.rglob("*")) if path.is_file()}
        if not any(name.endswith(".safetensors") for name in files) or any(
            path.startswith("adapter_") for path in files
        ):
            raise ValueError("Expected standalone merged Safetensors")
        manifest = provenance | {"merged_files_sha256": files,
                                 "packages": {name: version(name) for name in ("torch", "peft", "transformers")}}
        (output / "merge-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        output.rename(destination.resolve())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("snapshot", "adapter"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--metrics", type=Path, required=True)
    for name in ("metrics-sha256", "adapter-config-sha256", "release-sha256"):
        parser.add_argument(f"--{name}", required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check-only", action="store_true")
    action.add_argument("--merge-approved", type=Path, metavar="NEW_DESTINATION")
    args = parser.parse_args()
    provenance = preflight(args.snapshot, args.adapter, args.metrics, args.metrics_sha256,
                           args.adapter_config_sha256, args.release_sha256)
    if args.merge_approved is not None:
        merge(args.snapshot, args.adapter, args.merge_approved, provenance)
    print(json.dumps(provenance, indent=2))


if __name__ == "__main__":
    main()
