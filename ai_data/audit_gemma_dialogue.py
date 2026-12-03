"""Review a frozen synthetic release with checks separate from its authoring code."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re

from .validate_dialogue import SPLITS, _normalized, validate_release


EDITS = {
    "시각를": "시각을",
    "시간를": "시간을",
    "대상를": "대상을",
    "요약를": "요약을",
    "방법를": "방법을",
    "이름를": "이름을",
}


def audit(source: Path, destination: Path | None = None, *, include_findings=False) -> dict:
    validate_release(source)
    replies = defaultdict(set)
    rows, counts = {}, Counter()
    for split in SPLITS:
        raw = (source / f"{split}.jsonl").read_bytes()
        rows[split] = raw, [json.loads(line) for line in raw.splitlines()]
        for row in rows[split][1]:
            for message in row["messages"][3::2]:
                replies[_normalized(message["content"])].add(split)
    cross_split = {reply for reply, splits in replies.items() if len(splits) > 1}
    findings = []
    for split, (_, records) in rows.items():
        for row in records:
            messages = row["messages"]
            replies_only = [m["content"] for m in messages[1::2]]
            followups = [m["content"] for m in messages[3::2]]
            issues = set()
            if any(before in reply for before in EDITS for reply in replies_only):
                issues.add("korean_particle")
            if any(_normalized(reply) in cross_split for reply in followups):
                issues.add("shared_followup")
            if row["scenario_tags"][0] == "urgent" and any(
                "말을 전혀 못" in m["content"] for m in messages[::2]
            ) and "전화하세요" in replies_only[0]:
                issues.add("handoff_assumes_speech")
            if row["dialogue_id"].startswith(("d-compound-", "d-lifestyle-", "d-no_evidence-")):
                issues.add("check_prompt_specificity")
            exclusion = any(re.search(r"(?:저장|조회)했(?:습니다|어요)", reply)
                            for reply in replies_only)
            status = "exclude_candidate" if exclusion else "revise" if issues else "screen_pass"
            counts[status] += 1
            findings.append({"id": row["dialogue_id"], "split": split, "status": status,
                             "issues": sorted(issues)})
    revised = 0
    if destination:
        destination.mkdir(parents=True, exist_ok=False)
        for split, (raw, records) in rows.items():
            output = destination / f"{split}.jsonl"
            if split != "train":
                output.write_bytes(raw)
                continue
            for row in records:
                changed = False
                for message in row["messages"][1::2]:
                    content = message["content"]
                    for before, after in EDITS.items():
                        content = content.replace(before, after)
                    changed |= content != message["content"]
                    message["content"] = content
                if row["dialogue_id"] in {"d-urgent-15-1", "d-urgent-15-2"}:
                    row["messages"][1]["content"] = (
                        "말하기 어렵다면 주변에 있는 사람에게 즉시 119 신고를 부탁하세요. "
                        "음식에 목이 걸려 말을 못 한다고 알리고 구급상황요원의 지시를 따르세요."
                    )
                    changed = True
                revised += changed
            output.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records),
                              encoding="utf-8")
        for split in ("validation", "test"):
            if (destination / f"{split}.jsonl").read_bytes() != rows[split][0]:
                raise ValueError("Held-out data changed")
        validate_release(destination)
        (destination / "audit_findings.json").write_text(
            json.dumps(findings, indent=2), encoding="utf-8")
    return {"counts": dict(counts), "shared_followup_types": len(cross_split),
            **({"findings": findings} if include_findings else {}),
            "revised_train": revised, "held_out_sha256": {
                split: hashlib.sha256(rows[split][0]).hexdigest() for split in SPLITS[1:]}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--destination", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.source, args.destination), indent=2))
