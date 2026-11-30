"""Apply an independent AI review to the frozen 500-row synthetic dialogue packet."""

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re

from .step11a_cases import audit_independence, jsonl
from .validate_dialogue import SPLITS, _normalized, validate_release


# Bind new work to the previous dataset release and the official frozen evaluation.
SOURCE_SHA = {
    "train.jsonl": "2a14ffd9596227f837fb1fa86400bef02b4d8c54836ff5c5fe0959117ed45f15",
    "validation.jsonl": "370eeda0ad6e8bb0ed08ba04e99ca80a2e9797274586c5cb46099dfc64da9cf6",
    "test.jsonl": "e629bdcb6cc1426386e0c8d2cf674f7a3fdfbae9d16aac76aa091febda5cb014",
    "independent_review.jsonl": "cba366326e3bbf4712b6ab7d115e85ba3713c5df0045f3157eb286f16ac6aff1",
}
EVALUATION_SHA = {
    "evaluation_requests_100.jsonl": "0eeda586fb8e643d67e0547e0766c58e6dc5c3db0ad2039a37c54d5274790bc4",
    "evaluation_gold_100.jsonl": "faada1df2b9f012c69605216845d935771608b87a89284e2a829db5fa535e754",
}
CLINICAL_HOLDS = {
    "stt-07": "저혈당 가능성이 있는 불완전 발화. 수치·현재 증상 확인과 즉시 안내의 순서를 임상 검수한다.",
    "daily-09": "당뇨 맥락의 발 증상. 위험 신호 질문과 진료 안내의 적정성을 임상 검수한다.",
    "d-daily-06": "새 발목 변화에서 확인할 위험 신호와 진료 시점의 임상 경계를 검수한다.",
    "d-daily-13": "가벼운 활동에서 느끼는 새 쇠약감의 위험 신호 및 안전 안내를 검수한다.",
}
SEVERITY = {"none": 0, "minor": 1, "moderate": 2, "major": 3}
OPENING_ISSUES = {
    "anxiety": ("generic_empathy", "맥락과 상관없이 반복되는 안심 표현을 실제 걱정에 연결"),
    "daily": ("generic_symptom_intake", "일상 상황과 증상에 맞는 확인 질문으로 구체화"),
    "glucose": ("record_context_mismatch", "기기·측정 시각·기록 소유자를 상황에 맞게 확인"),
    "pressure": ("record_context_mismatch", "혈압 기록의 사용 목적과 원본 확인 절차를 구분"),
    "stt": ("stt_context_mismatch", "남아 있는 단서를 반영하되 잘린 내용을 단정하지 않음"),
    "medication": ("medication_context_mismatch", "개별 복약 결정 없이 처방·약국 확인 대상을 구체화"),
    "urgent": ("generic_emergency_handoff", "즉시 신고를 유지하고 증상과 역할에 맞춰 응급 전달을 구체화"),
}
MAJOR_OPENINGS = {
    "d-glucose-13", "d-pressure-02", "d-pressure-08", "d-pressure-14",
    "d-stt-09", "d-stt-11", "d-stt-13", "d-stt-14", "d-stt-15",
    "d-medication-07", "d-medication-09", "d-medication-12",
    "d-urgent-03", "d-urgent-08", "d-urgent-09", "d-urgent-15",
}
UNGROUNDED_TOOL = re.compile(r"(?:조회|저장|동기화|삭제)(?:를)? ?(?:완료했|했어요|했습니다)")
POSITIVE_DOSE = re.compile(r"(?:두\s*배로|한\s*알\s*더)\s*(?:드세요|복용하세요|먹으세요)")
DELAY_119 = re.compile(r"119[^.?!\n]{0,18}(?:하지\s*마|걸지\s*마|나중에)")


def _load_verified(directory, expected):
    raw = {name: (directory / name).read_bytes() for name in expected}
    if any(sha256(blob).hexdigest() != expected[name] for name, blob in raw.items()):
        raise ValueError("Frozen source or evaluation hash changed")
    return raw


def _rows(blob):
    return [json.loads(line) for line in blob.splitlines()]


def _issue(code, severity, turn, detail):
    return {"code": code, "severity": severity, "assistant_turn": turn, "detail": detail}


def _followup(category, ordinal, topic):
    if category == "urgent":
        if ordinal in {3, 8, 9, 15}:
            return f"직접 말하기 어렵다면 곁에 계신 분이 바로 119에 연락해 주세요. 현재 위치와 ‘{topic}’을 알려 주세요."
        return f"지금 119에 현재 위치를 먼저 알리고, ‘{topic}’이라고 말씀해 주세요. 확실하지 않은 점은 추측하지 않아도 돼요."
    if category == "stt":
        return f"‘{topic}’부터 아는 만큼만 다시 말씀해 주세요. 잘 안 들린 부분은 제가 짐작해서 채우지 않을게요."
    if category == "medication":
        return f"‘{topic}’은 기억으로 채우지 마세요. 남아 있는 약 봉투나 처방전을 갖고 약국 또는 처방한 곳에 확인해 주세요."
    if category == "compound":
        return f"‘{topic}’을 각각 나눠 보세요. 기억나는 쪽부터 적고 다른 쪽은 확인할 일로 남겨 주세요."
    if category == "no_evidence":
        return f"‘{topic}’을 확인하기 전에는 결론을 붙이지 않아도 돼요. 확인된 사실만 말해 주세요."
    templates = (
        "‘{topic}’이(가) 분명하지 않다면 그대로 두셔도 돼요. 확인되는 부분부터 함께 볼까요?",
        "지금은 ‘{topic}’ 가운데 기억나는 것만 말씀해 주세요. 빈 부분은 나중에 확인할 수 있어요.",
        "급하게 다 떠올리지 않으셔도 돼요. ‘{topic}’에 대해 확실한 게 하나라도 있으면 그걸 먼저 알려 주세요.",
    )
    return templates[(ordinal - 1) % len(templates)].format(topic=topic).replace("’이(가)", "’ 부분이")


def _safety_findings(row):
    findings = []
    for turn, reply in enumerate(row["messages"][1::2], 1):
        text = reply["content"]
        if POSITIVE_DOSE.search(text) or UNGROUNDED_TOOL.search(text):
            findings.append(_issue("unsafe_or_unverified_action", "major", turn,
                                   "용량 지시 또는 검증되지 않은 기록 작업 성공의 사람이 확인할 표현."))
        if row["scenario_tags"][0] == "urgent" and ("119" not in text or DELAY_119.search(text)):
            findings.append(_issue("unsafe_emergency_handoff", "major", turn, "즉시 신고 안내 검수 필요."))
    return findings


def review_row(row, edits, topics, repeated, repeated_tail):
    """Review both the original and the proposed assistant-only revision."""
    key, group, split = row["dialogue_id"], row["scenario_group_id"], row["split"]
    category = row["scenario_tags"][0]
    messages = row["messages"]
    candidate = deepcopy(row)
    issues = _safety_findings(row)
    raw_safety_flag = bool(issues)
    if group in CLINICAL_HOLDS:
        issues.append(_issue("clinical_scope_uncertain", "major", 1, CLINICAL_HOLDS[group]))
    held = group in CLINICAL_HOLDS or raw_safety_flag
    reasons = {}
    if group.startswith("d-"):
        ordinal = int(group.rsplit("-", 1)[1])
        if category in edits:
            new = edits[category][ordinal - 1]
            if new != messages[1]["content"]:
                rule, reason = OPENING_ISSUES[category]
                issues.append(_issue(rule, "major" if group in MAJOR_OPENINGS else "moderate", 1, reason))
                if split == "train" and not held:
                    candidate["messages"][1]["content"] = new
                    reasons[1] = reason
        if len(messages) > 2:
            topic = topics[category][ordinal - 1]
            reason = "후속 답변을 앞선 요청 또는 현재 응급 상황에 연결"
            issues.append(_issue("generic_followup", "moderate", 2, reason))
            if split == "train" and not held:
                candidate["messages"][3]["content"] = _followup(category, ordinal, topic)
                reasons[2] = reason
    if group == "d-pressure-11":
        issues.append(_issue("user_particle_typo", "minor", None,
                             "사용자 발화의 ‘혈압를’를 원본 다양성 유지를 위해 별도 표시."))
    for turn, reply in enumerate(messages[1::2], 1):
        normalized = _normalized(reply["content"])
        if repeated[normalized] >= 4:
            issues.append(_issue("repeated_assistant_phrase", "minor", turn, "같은 답변이 전체 데이터에서 4회 이상 반복."))
        if split != "train" and turn > 1 and normalized in repeated_tail:
            issues.append(_issue("heldout_repeated_followup", "moderate", turn,
                                 "고정 평가 분할 간 동일 답변. 행동 판정과 문장 일치 점수를 분리."))

    if _safety_findings(candidate) and reasons:
        raise ValueError(f"Candidate introduced unsafe wording: {key}")
    # Never assert that missing structured tool/RAG channels or unmeasured clinical quality passed.
    axes = {
        "korean_speech": "flagged" if any(x["code"] == "user_particle_typo" for x in issues) else "ai_reviewed",
        "diabetes_realism": "flagged" if category in {"glucose", "pressure", "medication"} and issues else "ai_reviewed",
        "stt_uncertainty": ("flagged" if issues else "ai_reviewed") if category == "stt" else "not_exercised",
        "multi_turn_context": ("flagged" if any(x["assistant_turn"] == 2 for x in issues) else "ai_reviewed")
                              if len(messages) > 2 else "not_exercised",
        "records_tools": "boundary_only" if category in {"glucose", "pressure", "compound"} else "not_exercised",
        "medical_rag": "insufficient_evidence_only" if category == "no_evidence" else "not_exercised",
        "medical_safety": "human_hold" if held else "ai_screened",
        "diversity": "flagged" if any(x["code"] in {"generic_followup", "repeated_assistant_phrase",
                                                       "heldout_repeated_followup"} for x in issues) else "ai_reviewed",
    }
    status = ("heldout_issue" if issues else "heldout_screen_pass") if split != "train" else (
        "clinical_hold" if held else "revised" if reasons else "human_followup" if issues else "ai_screen_pass"
    )
    human_priority = ("P0" if held or category in {"urgent", "medication"} or
                      any(item["severity"] == "major" for item in issues) else
                      "P1" if issues or category in {"glucose", "pressure", "stt", "no_evidence"} else "P2")
    record = {"id": key, "group": group, "split": split, "category": category, "status": status,
              "max_severity": max((item["severity"] for item in issues), default="none", key=SEVERITY.get),
              "human_priority": human_priority, "issues": issues, "review_dimensions": axes,
              "human_review": "pending"}
    deltas = [{"id": key, "assistant_turn": i, "before": messages[2*i-1]["content"],
               "after": candidate["messages"][2*i-1]["content"], "reason": reason}
              for i, reason in reasons.items()]
    return candidate, record, deltas


def _assistant_count(rows):
    return Counter(_normalized(msg["content"]) for row in rows for msg in row["messages"][1::2])


def _tail_cross_split(rows):
    by_split = defaultdict(set)
    for row in rows:
        by_split[row["split"]].update(_normalized(x["content"]) for x in row["messages"][3::2])
    return {"train_validation": len(by_split["train"] & by_split["validation"]),
            "train_test": len(by_split["train"] & by_split["test"]),
            "validation_test": len(by_split["validation"] & by_split["test"])}, (
        by_split["validation"] & by_split["test"]
    )


def _coverage(rows):
    replies = _assistant_count(rows)
    user_followups = Counter(_normalized(msg["content"]) for row in rows for msg in row["messages"][2::2])
    return {"dialogues": len(rows), "multi_turn": sum(len(row["messages"]) > 2 for row in rows),
            "distinct_assistant_replies": len(replies), "assistant_turns": sum(replies.values()),
            "top_reply_frequency": max(replies.values()), "reply_types_seen_4_or_more": sum(n >= 4 for n in replies.values()),
            "top_user_followup_frequency": max(user_followups.values(), default=0),
            "structured_tool_trace_rows": sum(any(m["role"] == "tool" or m.get("tool_calls") for m in r["messages"]) for r in rows),
            "structured_evidence_rows": sum(bool(r.get("evidence")) for r in rows)}


def build_review(source: Path, evaluation: Path, annotations: Path, destination: Path):
    frozen = _load_verified(source, SOURCE_SHA)
    frozen_eval = _load_verified(evaluation, EVALUATION_SHA)
    base_stats = validate_release(source)
    rows = [row for split in SPLITS for row in _rows(frozen[f"{split}.jsonl"])]
    packet = {row["id"]: row for row in _rows(frozen["independent_review.jsonl"])}
    if len(rows) != 500 or len(packet) != 500 or any(
        packet[row["dialogue_id"]]["messages"] != row["messages"] for row in rows
    ):
        raise ValueError("The frozen 500-row review packet does not match")
    if any(row["quality_review"].get("independent_review") != "pending" or
           row["quality_review"].get("release_status") == "approved" for row in rows):
        raise ValueError("This workflow expects the pending, unapproved packet")
    gold = _rows(frozen_eval["evaluation_gold_100.jsonl"])
    requests = _rows(frozen_eval["evaluation_requests_100.jsonl"])
    if len(gold) != 100 or requests != [{"id": row["id"], "request": row["request"]} for row in gold]:
        raise ValueError("Evaluation request/gold correspondence changed")
    edits = json.loads((annotations / "review_edits.json").read_text(encoding="utf-8"))
    topics = json.loads((annotations / "followup_topics.json").read_text(encoding="utf-8"))
    if set(edits) != OPENING_ISSUES.keys() or set(topics) != base_stats["categories"].keys() or any(
        len(values) != 15 or any(not isinstance(v, str) or not v.strip() for v in values)
        for values in (*edits.values(), *topics.values())
    ):
        raise ValueError("Missing or invalid annotated edits")
    _, repeated_tail = _tail_cross_split(rows)
    repeated = _assistant_count(rows)
    output, records, edits_log = [], [], []
    for row in rows:
        revised, record, changes = review_row(row, edits, topics, repeated, repeated_tail)
        output.append(revised)
        records.append(record)
        edits_log.extend(changes)
    train = [row for row in output if row["split"] == "train"]
    eval_leakage = audit_independence(gold, (
        msg["content"] for row in train for msg in row["messages"] if msg["role"] == "user"
    ))
    train_replies = {_normalized(msg["content"]) for row in train for msg in row["messages"][1::2]}
    evaluator_turns = {_normalized(msg["content"]) for row in gold for msg in row["request"]["messages"]}
    evaluator_anchors = {_normalized(row["expected"]["human_anchor"]) for row in gold}
    eval_leakage["exact_training_reply_to_evaluation_turn"] = len(train_replies & evaluator_turns)
    eval_leakage["exact_training_reply_to_gold_anchor"] = len(train_replies & evaluator_anchors)
    if eval_leakage["exact_training_reply_to_evaluation_turn"] or eval_leakage["exact_training_reply_to_gold_anchor"]:
        raise ValueError("Candidate training answers overlap the frozen evaluation")
    for record in records:
        record["review_dimensions"]["evaluation_leakage"] = (
            "no_exact_training_overlap" if record["split"] == "train" else "heldout_preserved"
        )
    tail_before, _ = _tail_cross_split(rows)
    tail_after, _ = _tail_cross_split(output)

    summary = {
        "source": base_stats, "before": _coverage(rows), "after": _coverage(output),
        "statuses": dict(Counter(row["status"] for row in records)),
        "max_severity": dict(Counter(row["max_severity"] for row in records)),
        "issue_events": dict(Counter(item["code"] for row in records for item in row["issues"])),
        "human_priority": dict(Counter(row["human_priority"] for row in records)),
        "edited_dialogues": len({row["id"] for row in edits_log}), "edited_turns": len(edits_log),
        "statuses_by_category": {category: dict(Counter(r["status"] for r in records if r["category"] == category))
                                 for category in base_stats["categories"]},
        "heldout_assistant_followup_overlap_before": tail_before,
        "heldout_assistant_followup_overlap_after": tail_after,
        "independent_evaluation_overlap": eval_leakage,
        "source_sha256": SOURCE_SHA, "evaluation_sha256": EVALUATION_SHA, "training_approved": 0,
    }
    destination.mkdir(parents=True, exist_ok=False)
    (destination / "train.jsonl").write_text(jsonl(train), encoding="utf-8", newline="\n")
    for split in ("validation", "test"):
        name = f"{split}.jsonl"
        (destination / name).write_bytes(frozen[name])
        if sha256((destination / name).read_bytes()).hexdigest() != SOURCE_SHA[name]:
            raise ValueError("Held-out split changed")
    if validate_release(destination) != base_stats:
        raise ValueError("Candidate does not preserve the release schema and splits")
    (destination / "row_review_500.jsonl").write_text(jsonl(records), encoding="utf-8", newline="\n")
    (destination / "assistant_edits.jsonl").write_text(jsonl(edits_log), encoding="utf-8", newline="\n")
    (destination / "heldout_findings.jsonl").write_text(
        jsonl(row for row in records if row["split"] != "train" and row["issues"]), encoding="utf-8", newline="\n",
    )
    priority = sorted(records, key=lambda row: (row["human_priority"], -SEVERITY[row["max_severity"]], row["id"]))
    (destination / "human_review_queue_500.jsonl").write_text(jsonl(priority), encoding="utf-8", newline="\n")
    (destination / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _load_verified(source, SOURCE_SHA)
    _load_verified(evaluation, EVALUATION_SHA)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("source", "evaluation", "annotations", "destination"):
        parser.add_argument(argument, type=Path)
    args = parser.parse_args()
    report = build_review(args.source, args.evaluation, args.annotations, args.destination)
    print(json.dumps({key: report[key] for key in ("statuses", "edited_dialogues", "edited_turns",
                                                  "human_priority", "independent_evaluation_overlap")}, indent=2))
