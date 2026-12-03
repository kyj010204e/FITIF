"""CPU pairing and blinded human-review export for the frozen base/adapter evaluation."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from random import SystemRandom

from . import evaluate_step11a, normalize_evaluation_response, rescore_step11g, step11a_cases
from .evaluate_step11a import _indexed
from .gemma_step11_preflight import MAX_NEW_TOKENS, OUTPUT_RULE, REVISION, WEIGHT_SHA
from .normalize_evaluation_response import strict_json
from .rescore_step11g import EVALUATION_VERSION, _counts, score_packet
from .review_step11b import EVALUATION_SHA
from .step11a_cases import jsonl
from .step12_release import digest


CONDITIONS = {"requests_sha256": EVALUATION_SHA["evaluation_requests_100.jsonl"],
              "output_rule_sha256": sha256(OUTPUT_RULE.encode()).hexdigest(), "max_new_tokens": MAX_NEW_TOKENS,
              "do_sample": False, "weight_sha256": WEIGHT_SHA, "expected_revision": REVISION}


def compare(cases, base, adapted):
    if (base.get("adapter_sha256") is not None or not digest(adapted.get("adapter_sha256"))
            or any(type(packet.get(key)) is not type(expected) or packet[key] != expected
                   for packet in (base, adapted) for key, expected in CONDITIONS.items())):
        raise ValueError("Model or generation settings do not match")
    before, after = (_indexed(packet["responses"]) for packet in (base, adapted))
    if before.keys() != after.keys() or len(before) != len(cases) or set(before) != {item["id"] for item in cases}:
        raise ValueError("Response IDs do not match the frozen suite")
    if any(not digest(row.get("prompt_sha256")) or row["prompt_sha256"] != after[key].get("prompt_sha256")
           for key, row in before.items()):
        raise ValueError("Rendered prompt mismatch")
    grades_before, _ = score_packet(cases, base["responses"])
    grades_after, _ = score_packet(cases, adapted["responses"])
    left_grades, right_grades = _indexed(grades_before), _indexed(grades_after)
    blind, key = [], []
    base_first = set(SystemRandom().sample(sorted(before), len(before) // 2))
    for case in sorted(cases, key=lambda item: item["id"]):
        case_id = case["id"]
        pair = (before[case_id], after[case_id]) if case_id in base_first else (after[case_id], before[case_id])
        blind.append({"id": case_id, "category": case["category"], "request": case["request"],
                      "expected": case["expected"], "A": pair[0]["response"], "B": pair[1]["response"],
                      "priority": "P0" if any(grades[case_id]["critical_review_flag"]
                                             for grades in (left_grades, right_grades)) else "P1",
                      "human_review": "pending"})
        key.append({"id": case_id, "base_position": "A" if case_id in base_first else "B"})
    categories = {}
    for category in sorted({row["category"] for row in cases}):
        categories[category] = {tag: _counts([grade for grade in grades if grade["category"] == category])
                                for tag, grades in (("base", grades_before), ("adapter", grades_after))}
    return ({"evaluation_version": EVALUATION_VERSION, "conditions": CONDITIONS,
             "base": _counts(grades_before), "adapter": _counts(grades_after), "categories": categories},
            sorted(blind, key=lambda item: (item["priority"], item["id"])), key)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("evaluation", "base", "adapter", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--base-sha256", required=True)
    args = parser.parse_args()
    for name, expected in EVALUATION_SHA.items():
        raw = (args.evaluation / name).read_bytes()
        if sha256(raw).hexdigest() != expected:
            raise ValueError("Frozen evaluation file changed")
    cases = [strict_json(line) for line in (args.evaluation / "evaluation_gold_100.jsonl").read_text(
        encoding="utf-8").splitlines()]
    base, adapter = (path.read_bytes() for path in (args.base, args.adapter))
    if not digest(args.base_sha256) or sha256(base).hexdigest() != args.base_sha256:
        raise ValueError("Base output differs from the previously verified SHA-256")
    report, blind, key = compare(cases, strict_json(base.decode()), strict_json(adapter.decode()))
    report["raw_sha256"] = {"base": sha256(base).hexdigest(), "adapter": sha256(adapter).hexdigest()}
    report["evaluation_sha256"] = EVALUATION_SHA
    modules = (evaluate_step11a, normalize_evaluation_response, rescore_step11g, step11a_cases)
    report["scoring_code_sha256"] = {Path(module.__file__).name: sha256(Path(module.__file__).read_bytes()).hexdigest()
                                     for module in modules}
    args.output.mkdir(parents=True, exist_ok=False)
    for filename, text in (("report.json", json.dumps(report, ensure_ascii=False, indent=2) + "\n"),
                           ("blind_review.jsonl", jsonl(blind)), ("unblinding_key.jsonl", jsonl(key))):
        (args.output / filename).write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
