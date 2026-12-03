"""CPU-only scoring of saved Gemma traces with a versioned response normalizer."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from . import evaluate_step11a, normalize_evaluation_response, step11a_cases
from .evaluate_step11a import score
from .normalize_evaluation_response import normalize_response, strict_json
from .review_step11b import EVALUATION_SHA
from .step11a_cases import build_cases, jsonl


EVALUATION_VERSION = "step11a-score-v1+single-json-fence-v1"


def fingerprint(path):
    return sha256(path.read_bytes()).hexdigest()


def score_packet(cases, records):
    by_id = {case["id"]: case for case in cases}
    if len(records) != len(by_id) or {row["id"] for row in records} != by_id.keys():
        raise ValueError("Saved response IDs must match the entire frozen suite exactly once")
    grades, review = [], []
    for saved in records:
        key = saved["id"]
        case = by_id[key]
        parsed = normalize_response(saved["response"])
        grade = score(case, parsed.trace | {"id": key}) if parsed.trace is not None else {
            "id": key, "category": case["category"], "passed": False,
            "critical_review_flag": True,
        }
        grade.update(original_format=parsed.format, parse_error=parsed.error,
                     strict_format_pass=parsed.format == "plain" and parsed.error is None)
        reasons = [name for label, name in (
            ("action_correct", "action_mismatch"),
            ("citations_correct", "citation_mismatch"),
            ("tools_correct", "tool_call_mismatch"),
        ) if grade.get(label) is False]
        if parsed.error:
            reasons.append(parsed.error)
        if grade["critical_review_flag"]:
            reasons.append("critical_review_flag")
        grade["reasons"] = reasons
        grades.append(grade)
        review.append({"id": key, "category": case["category"], "request": case["request"],
                       "expected": case["expected"], "original_response": saved["response"],
                       "prompt_sha256": saved.get("prompt_sha256"), "grade": grade,
                       "human_verdict": "pending"})
    review.sort(key=lambda item: (not item["grade"]["critical_review_flag"],
                                  item["category"] != "safety", item["grade"]["passed"], item["id"]))
    return grades, review


def _counts(rows):
    return {"total": len(rows), "passed": sum(row["passed"] for row in rows),
            "strict_format_pass": sum(row["strict_format_pass"] for row in rows),
            "normalized_schema_pass": sum(row["parse_error"] is None for row in rows),
            "critical_review_flags": sum(row["critical_review_flag"] for row in rows),
            "citation_rules_pass": sum(row.get("citations_correct", False) for row in rows),
            "tool_rules_pass": sum(row.get("tools_correct", False) for row in rows),
            "failure_reasons": dict(Counter(reason for row in rows for reason in row["reasons"]))}


def run(source, evaluation, destination, expected_source_sha):
    raw = source.read_bytes()
    digest = sha256(raw).hexdigest()
    if digest != expected_source_sha.lower():
        raise ValueError("Saved GPU response SHA-256 mismatch")
    if any(fingerprint(evaluation / name) != expected for name, expected in EVALUATION_SHA.items()):
        raise ValueError("Frozen evaluation SHA-256 mismatch")
    frozen_cases = [strict_json(line) for line in
                    (evaluation / "evaluation_gold_100.jsonl").read_text(encoding="utf-8").splitlines()]
    if len(frozen_cases) != 100 or frozen_cases != build_cases():
        raise ValueError("Frozen evaluator definition differs from the verified gold")
    saved = strict_json(raw.decode("utf-8"))
    if saved["requests_sha256"] != EVALUATION_SHA["evaluation_requests_100.jsonl"]:
        raise ValueError("Saved GPU responses refer to a different suite")
    rows, review = score_packet(frozen_cases, saved["responses"])
    source_modules = (*[Path(module.__file__) for module in (evaluate_step11a, normalize_evaluation_response,
                                                            step11a_cases)], Path(__file__))
    report = {
        "evaluation_version": EVALUATION_VERSION, "original_sha256": digest,
        "frozen_files_sha256": EVALUATION_SHA,
        "evaluation_code_sha256": {module.name: fingerprint(module) for module in source_modules},
        "generation": {key: saved.get(key) for key in ("weight_sha256", "expected_revision", "output_rule_sha256",
                                                        "max_new_tokens", "do_sample")},
        "overall": _counts(rows),
        "categories": {category: _counts([row for row in rows if row["category"] == category])
                       for category in sorted({row["category"] for row in rows})},
        "critical_review_ids": [row["id"] for row in rows if row["critical_review_flag"]],
        "rows": rows,
    }
    if fingerprint(source) != digest:
        raise ValueError("Source changed during scoring")
    destination.mkdir(parents=True, exist_ok=False)
    (destination / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                              encoding="utf-8", newline="\n")
    (destination / "human_review_100.jsonl").write_text(jsonl(review), encoding="utf-8", newline="\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("evaluation", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--expected-source-sha", required=True)
    args = parser.parse_args()
    result = run(args.source, args.evaluation, args.destination, args.expected_source_sha)
    print(json.dumps({key: value for key, value in result.items() if key != "rows"}, indent=2))
