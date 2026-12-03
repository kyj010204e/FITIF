"""Validate and compare three saved STEP 11-G VRAM probe captures on CPU."""

import argparse
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
from statistics import mean

from .gemma_step11_preflight import ACCUMULATION_STEPS, REVISION, WEIGHT_SHA
from .normalize_evaluation_response import strict_json


def compare(directory):
    reports = {}
    paths = sorted(directory.glob("*.json"))
    if len(paths) != 3:
        raise ValueError("Expected exactly three probe JSON files")
    for path in paths:
        raw = path.read_bytes()
        item = strict_json(raw.decode("utf-8"))
        target = item["target_tokens"]
        counts = ("input_tokens", "assistant_tokens", "gpu_total_bytes", "gpu_free_before_probe_bytes",
                  "peak_allocated_bytes", "peak_reserved_bytes", "optimizer_state_parameters")
        if (type(target) is not int or target not in (512, 768, 1024) or target in reports
                or any(type(item[key]) is not int or item[key] <= 0 for key in counts)):
            raise ValueError(f"Invalid token or measurement count in {path.name}")
        if not (target - 16 <= item["input_tokens"] <= target
                and item["assistant_tokens"] < item["input_tokens"]
                and item["peak_allocated_bytes"] <= item["peak_reserved_bytes"] <= item["gpu_total_bytes"]
                and item["gpu_free_before_probe_bytes"] <= item["gpu_total_bytes"]):
            raise ValueError(f"Inconsistent token or memory measurement in {path.name}")
        for key, expected in (("seed", 42), ("optimizer_steps", 1),
                              ("gradient_accumulation_steps", ACCUMULATION_STEPS),
                              ("optimizer", "torch.optim.AdamW"),
                              ("expected_revision", REVISION), ("weight_sha256", WEIGHT_SHA)):
            if type(item[key]) is not type(expected) or item[key] != expected:
                raise ValueError(f"Unexpected {key} in {path.name}")
        losses = item["microbatch_losses"]
        if type(losses) is not list or len(losses) != ACCUMULATION_STEPS or any(
            type(value) not in (int, float) or not isfinite(value) or value < 0 for value in losses
        ):
            raise ValueError(f"Invalid microbatch losses in {path.name}")
        for key in ("gradient_norm_before_clip", "probe_seconds"):
            value = item[key]
            if type(value) not in (int, float) or not isfinite(value) or value <= 0:
                raise ValueError(f"Invalid {key} in {path.name}")
        reports[target] = item | {"file": path.name, "sha256": sha256(raw).hexdigest(), "mean_loss": mean(losses)}
    for field in ("assistant_tokens", "gpu_total_bytes", "optimizer_state_parameters"):
        if len({row[field] for row in reports.values()}) != 1:
            raise ValueError(f"Captures disagree on {field}")
    return [reports[target] for target in sorted(reports)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(json.dumps(compare(parser.parse_args().directory), indent=2, allow_nan=False))
