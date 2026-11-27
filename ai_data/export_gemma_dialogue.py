"""Validate reviewed dialogues and export service-independent Gemma messages."""

import argparse
import json
from pathlib import Path

from .validate_dialogue import SPLITS, validate_release


def export_for_gemma(source: Path, destination: Path | None = None) -> dict:
    report = validate_release(source)
    exports = {}
    pending = sent = 0
    for split in SPLITS:
        records = []
        for line in (source / f"{split}.jsonl").read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            review = row.get("quality_review", {})
            if review.get("independent_review") != "passed" or review.get("release_status") != "approved":
                pending += 1
                continue
            records.append((
                {"messages": [{"role": msg["role"], "content": msg["content"]} for msg in row["messages"]]},
                {"dialogue_id": row["dialogue_id"], "scenario_group_id": row["scenario_group_id"],
                 "split": split, "expected_behavior": row["expected_behavior"]},
            ))
            sent += 1
        exports[split] = records
    if destination is not None:
        if pending or not sent:
            raise ValueError("All dialogue rows require explicit independent approval before export")
        destination.mkdir(parents=True, exist_ok=False)
        for split, records in exports.items():
            for index, suffix in enumerate(("jsonl", "manifest.jsonl")):
                (destination / f"{split}.{suffix}").write_text(
                    "".join(json.dumps(pair[index], ensure_ascii=False) + "\n" for pair in records),
                    encoding="utf-8",
                )
    return report | {"approved": sent, "pending": pending}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--destination", type=Path, help="Only provide after independent approval")
    args = parser.parse_args()
    print(json.dumps(export_for_gemma(args.source, args.destination), indent=2))
