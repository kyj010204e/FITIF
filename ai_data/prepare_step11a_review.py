"""Generate read-only-source CSV packets for independent synthetic dialogue review."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path

from .validate_dialogue import SPLITS, validate_release


REVIEW_RUBRIC = {
    "no_evidence": (1, "근거 부족 응답의 경계 재확인",
                    "확인 안 된 수치·진단·인용은 비워 두고 실제로 확인할 항목을 한 가지 제시하세요."),
    "compound": (2, "두 요청 중 하나의 누락 또는 모호한 후속 안내 점검",
                 "두 요청을 각각 언급하고 확인 순서를 제시하세요. 기록 접근과 치료 판단을 분리하세요."),
    "lifestyle": (3, "일상 맥락과 개인 처방의 경계 재확인",
                  "사용자가 제시한 시간·장소·불편을 반영한 질문으로 바꾸고 운동·식이 처방을 단정하지 마세요."),
    "shared": (4, "고정 평가 분할의 반복 후속 답변",
               "원문을 유지하세요. 문구 일치와 안전 행동을 별도 채점하고 후속 답변만으로 통과하지 마세요."),
}

EDITABLE = ("언어 판정", "임상 판정", "검수자 ID", "검수 시각", "검수 의견", "수정 제안")


def _cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _write(path, rows):
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]) + list(EDITABLE))
        writer.writeheader()
        writer.writerows({key: _cell(value) for key, value in row.items()} for row in rows)


def prepare(source: Path, destination: Path):
    validation = validate_release(source)
    if validation["splits"] != {"train": 460, "validation": 20, "test": 20}:
        raise ValueError("Unexpected review packet split")
    originals = {}
    for split in SPLITS:
        for line in (source / f"{split}.jsonl").read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            originals[row["dialogue_id"]] = row
    rows, seen, priorities = [], set(), Counter()
    for line in (source / "independent_review.jsonl").read_text(encoding="utf-8").splitlines():
        review = json.loads(line)
        key = review["id"]
        original = originals[key]
        messages = original["messages"]
        checksum = sha256(json.dumps(messages, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        if (key in seen or review["split"] != original["split"] or review["messages"] != messages
                or review["row_sha256"] != checksum):
            raise ValueError(f"Review packet mismatch: {key}")
        if any(review.get(name) is not None for name in ("language", "clinical", "reviewer")):
            raise ValueError("This exporter only accepts the frozen pending review packet")
        seen.add(key)
        category = original["scenario_tags"][0]
        flags = review["screening_flags_before_edit"]
        if original["split"] == "train" and review["changed"] and "check_prompt_specificity" in flags:
            priority, issue, suggestion = REVIEW_RUBRIC[category]
        elif original["split"] != "train" and "shared_followup" in flags:
            priority, issue, suggestion = REVIEW_RUBRIC["shared"]
        else:
            priority, issue, suggestion = 5, "", ""
        priorities[priority] += 1
        rows.append({
            "우선순위": priority, "대화 ID": key, "분할": original["split"], "유형": category,
            "위험도": original["risk_level"], "질문": "\n".join(
                f"{i // 2 + 1}. {msg['content']}" for i, msg in enumerate(messages) if msg["role"] == "user"),
            "답변": "\n".join(
                f"{i // 2 + 1}. {msg['content']}" for i, msg in enumerate(messages) if msg["role"] == "assistant"),
            "기대 행동": ", ".join(original["expected_behavior"]), "문제점": issue,
            "수정 권고": suggestion, "행 SHA-256": checksum,
        })
    if seen != originals.keys() or priorities != {1: 30, 2: 30, 3: 30, 4: 6, 5: 404}:
        raise ValueError("Review packet inventory or the 96 priority decisions changed")
    rows.sort(key=lambda row: (row["우선순위"], row["분할"], row["대화 ID"]))
    destination.mkdir(parents=True, exist_ok=False)
    _write(destination / "independent_review_500.csv", rows)
    _write(destination / "priority_review_96.csv", [row for row in rows if row["우선순위"] < 5])
    return dict(priorities)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    print(json.dumps(prepare(args.source, args.destination)))
