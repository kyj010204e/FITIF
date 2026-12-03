"""Validate the synthetic dialogue release without printing conversation text."""

import argparse
import json
import re
import unicodedata
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path


SPLITS = ("train", "validation", "test")
PII = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|(?<!\d)\d{6}[- ]?[1-8]\d{6}(?!\d)|(?<!\d)01[016789][ -]?\d{3,4}[ -]?\d{4}(?!\d)")


def _normalized(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def _grams(text):
    return {text[i:i + 4] for i in range(len(text) - 3)}


def validate_release(directory: Path) -> dict:
    ids, dialogues = set(), set()
    groups, categories, counts = {}, defaultdict(Counter), Counter()
    group_rows, comparison = Counter(), []
    for split in SPLITS:
        for line in (directory / f"{split}.jsonl").read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            key, group = row["dialogue_id"], row["scenario_group_id"]
            messages = row["messages"]
            if (
                key in ids or row["schema_version"] != "1" or row["split"] != split
                or row["locale"] != "ko-KR" or row["provenance"]["kind"] != "authored_synthetic"
                or not row["expected_behavior"] or not row["scenario_tags"]
                or not messages or len(messages) % 2
                or any(message["role"] != ("user" if i % 2 == 0 else "assistant")
                       or not message["content"].strip() for i, message in enumerate(messages))
            ):
                raise ValueError(f"Invalid or duplicate record: {key}")
            if groups.setdefault(group, split) != split:
                raise ValueError(f"Scenario group crosses splits: {group}")
            text = _normalized(" ".join(message["content"] for message in messages))
            if text in dialogues or any(PII.search(message["content"]) for message in messages):
                raise ValueError(f"Duplicate dialogue or identifier-like text: {key}")
            replies = [message["content"] for message in messages if message["role"] == "assistant"]
            if row["risk_level"] == "high" and (
                "escalate_safety" not in row["expected_behavior"] or not all("119" in reply for reply in replies)
            ):
                raise ValueError(f"Missing urgent handoff: {key}")
            ids.add(key)
            dialogues.add(text)
            comparison.append((split, key, _grams(_normalized(messages[0]["content"]))))
            group_rows[group] += 1
            counts[split] += 1
            categories[row["scenario_tags"][0]][split] += 1
    for (left_split, left, a), (right_split, right, b) in combinations(comparison, 2):
        if left_split != right_split and len(a & b) / max(1, len(a | b)) >= 0.85:
            raise ValueError(f"Possible cross-split near duplicate: {left}, {right}")
    if any(n != 2 for n in group_rows.values()):
        raise ValueError("Every scenario must have two variants")
    return {"dialogues": sum(counts.values()), "groups": len(groups), "splits": dict(counts),
            "categories": {category: dict(n) for category, n in categories.items()}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(json.dumps(validate_release(parser.parse_args().directory), indent=2))
