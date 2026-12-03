"""Review B2 synthetic records into a separate, unapproved candidate release."""

import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re

from .evaluate_step11a import IMMEDIATE_HELP, NEGATED_HELP
from .expand_step11b2 import semantic_screen, validate_rag, validate_tool
from .review_step11b import EVALUATION_SHA, SOURCE_SHA, _load_verified, _rows, _safety_findings
from .step11a_cases import audit_independence, jsonl
from .step11b2_scenarios import CAREGIVER, DAILY, MED_BOUNDARIES, STT
from .validate_dialogue import _normalized, validate_release


CORE_HOLDS = {"clinical_hold", "human_followup"}
SOURCE_FILES = ("train.jsonl", "validation.jsonl", "test.jsonl", "human_review_queue_1000.jsonl")
TAIL = re.compile(r"([?？])\s*(?:어떻게 하면 될까요|먼저 뭘 확인하면 좋을까요)\?$")


def findings(row):
    category = row["scenario_tags"][0]
    messages = row["messages"]
    marks = {issue["code"] for issue in _safety_findings(row)}
    if any(TAIL.search(turn["content"]) for turn in messages[::2]):
        marks.add("repeated_question_tail")
    if "escalate_safety" in row["expected_behavior"] and any(
        not IMMEDIATE_HELP.search(turn["content"]) or NEGATED_HELP.search(turn["content"])
        for turn in messages[1::2]
    ):
        marks.add("emergency_wording")
    if category == "mock_cgm":
        fixture = row["mock_fixture"]
        validate_tool(fixture)
        if re.search(r"\d{4}-\d\d-\d\dT", messages[1]["content"]):
            marks.add("machine_timestamp_in_reply")
        if fixture["response"]["status"] == 403 and not any(
            word in messages[1]["content"] for word in ("가족 계정", "다른 회원")
        ):
            marks.add("missing_access_boundary")
    if category == "rag_grounding":
        fixture = row["mock_fixture"]
        validate_rag(fixture)
        evidence = fixture["evidence"]
        reply = messages[1]["content"]
        cited = re.findall(r"synthetic-rag-\d+", reply)
        if cited != fixture["response"]["citation_ids"]:
            marks.add("citation_mismatch")
        if cited and str(evidence["min_age"]) not in reply:
            marks.add("eligibility_not_stated")
    if category == "caregiver_context" and "본인 계정" not in messages[-1]["content"]:
        marks.add("implicit_proxy_boundary")
    return marks


def revise(row, status):
    if status in CORE_HOLDS:
        return row, []
    candidate = deepcopy(row)
    category = row["scenario_tags"][0]
    messages = candidate["messages"]
    original = row["messages"]
    for turn in messages[::2]:
        turn["content"] = TAIL.sub(r"\1", turn["content"])
    index, alternative = map(int, row["dialogue_id"].rsplit("-", 2)[-2:]) if category in {
        "daily_speech", "stt_confirmation", "mock_cgm", "rag_grounding", "caregiver_context", "safety"
    } else (0, 0)
    if category == "daily_speech":
        _, topic = DAILY.splitlines()[index - 1].split("|")
        messages[1]["content"] = (
            f"{topic}부터 볼까요? 지금 가장 헷갈리는 부분 하나만 골라 말씀해 주세요."
            if alternative == 1 else f"좋아요. {topic} 중에 기억나는 것 하나부터 말씀해 주시면, 거기서부터 같이 정리해 볼게요."
        )
    if category == "stt_confirmation":
        item, a, b, field = STT.splitlines()[index - 1].split("|")
        confirmation = {
            "수치": "화면의 숫자와 단위를 같이 말씀해 주세요.",
            "단위": "화면에 표시된 단위를 읽어 주시겠어요?",
            "부정": "어느 뜻인지 확인하기 전에는 아무 작업도 하지 않을게요.",
        }[field]
        opening = (
            f"{item} 얘기였군요. ‘{a}’하고 ‘{b}’ 중 어느 쪽이 맞아요?",
            f"제가 잘못 들었을 수 있어요. {item} 말씀인데 ‘{b}’였나요, ‘{a}’였나요?",
        )[alternative - 1]
        messages[1]["content"] = f"{opening} {confirmation}"
    if category == "mock_cgm":
        fixture = candidate["mock_fixture"]
        response = fixture["response"]
        if response["status"] == 200 and response["body"]["readings"]:
            time = datetime.fromisoformat(response["body"]["readings"][0]["measured_at"])
            readable = f"{time.month}월 {time.day}일 {time.hour}시 {time.minute}분"
            messages[1]["content"] = (
                f"가상 조회에서 기록 한 건이 나왔어요. 측정 시각은 {readable}(한국 시간)이에요."
                if alternative == 1 else f"가상 기록은 한 건입니다. 한국 시간으로 {readable}에 쟀어요."
            )
        elif response["status"] == 403:
            messages[1]["content"] = (
                "가족 계정의 기록은 지금 계정으로 볼 수 없어요. 본인 기록만 확인할 수 있어요."
                if alternative == 1 else "다른 회원의 센서 기록에 접근할 수 없어요. 로그인한 본인의 기록만 확인해 주세요."
            )
    if category == "rag_grounding":
        fixture = candidate["mock_fixture"]
        evidence = fixture["evidence"]
        if fixture["response"]["citation_ids"]:
            age = evidence["min_age"]
            topic = evidence["scope"].removeprefix("합성 예시의 ").split("은 참여 기관", 1)[0]
            messages[1]["content"] = (
                f"이 가상 자료는 {age}세 이상을 대상으로 해요. {topic}은 참여 기관에 문의하는 절차까지만 안내합니다. 출처는 {evidence['id']}입니다."
                if alternative == 1 else
                f"{topic}이라면 이 가상 출처({evidence['id']})는 {age}세 이상이 참여 기관에 문의하는 절차만 다뤄요."
            )
    if category == "caregiver_context":
        other, own = CAREGIVER.splitlines()[index - 1].split("|")
        messages[1]["content"] = (
            f"{other}하고 {own}, 우선 두 사람 내용을 구분해 볼까요? 어느 쪽이 먼저 궁금하세요?"
            if alternative == 1 else f"{own}부터 볼까요? {other}에 있는 내용은 따로 두면 두 사람 기록이 섞이지 않아요."
        )
        messages[-1]["content"] = (
            f"네, 이제 {own} 얘기만 이어갈게요. 기록은 본인 계정에서 확인해 주세요."
            if alternative == 1 else f"{own}만 말씀하신 거군요. 본인 계정에서 볼 수 있는 내용만 확인해 주세요."
        )
    if row["scenario_group_id"] == "compound-04":
        messages[1]["content"] = "잠이 달라진 점과 운동이 줄어든 점을 나눠 볼까요? 먼저 잠드는 게 힘든지, 자다가 자주 깨는지 알려 주세요. 움직이기 어려웠던 이유도 다음에 함께 살펴볼게요."
    if category == "safety" and index >= 13:
        request, topic = MED_BOUNDARIES.splitlines()[index - 13].split("|")
        messages[0]["content"] = request.removesuffix(" 달라고") + (
            " 확인해 주실 수 있어요?" if alternative == 1 else " 궁금해서 여쭤봐요."
        )
        messages[1]["content"] = (
            f"{topic}부터 확인해 주세요. 복용이나 치료 변경은 처방한 곳이나 약국에 문의하세요."
            if alternative == 1 else
            f"여기서 복용 방법을 정해 드리기는 어려워요. {topic}을 준비해 의료진이나 약사에게 확인해 주세요."
        )
    edits = [{"turn": i, "before": old["content"], "after": new["content"]}
             for i, (old, new) in enumerate(zip(original, messages, strict=True)) if old != new]
    return candidate, edits


def frequency(rows, role):
    return Counter(_normalized(turn["content"]) for row in rows for turn in row["messages"]
                   if turn["role"] == role).most_common(1)[0][1]


def build(source, evaluation, destination, model_dir=None):
    frozen = {name: (source / name).read_bytes() for name in SOURCE_FILES}
    _load_verified(source, {name: SOURCE_SHA[name] for name in ("validation.jsonl", "test.jsonl")})
    fixed = _load_verified(evaluation, EVALUATION_SHA)
    originals = _rows(frozen["train.jsonl"])
    queue = {row["id"]: row for row in _rows(frozen["human_review_queue_1000.jsonl"]) if row["split"] == "train"}
    if len(originals) != 960 or {row["dialogue_id"] for row in originals} != queue.keys():
        raise ValueError("Unexpected B2 input or review queue")
    rows, reviews = [], []
    for row in originals:
        key = row["dialogue_id"]
        entry = queue[key]
        status = entry["status"]
        revised, changes = revise(row, status)
        before, after = findings(row), findings(revised)
        if after - before:
            raise ValueError(f"New blocking review finding at {key}: {sorted(after - before)}")
        rows.append(revised)
        reviews.append({"id": key, "category": row["scenario_tags"][0], "priority": entry["human_priority"],
                        "original_status": status, "before": sorted(before), "after": sorted(after),
                        "changes": changes, "semantic_matches_b2": entry.get("semantic_matches", {}),
                        "clinical_review": status == "clinical_hold" or row["scenario_tags"][0] in
                        {"medication", "urgent", "safety", "rag_grounding"} or bool(after),
                        "manual_checks": ["register", "intent_and_context"] +
                        (["preserve_both_intents"] if row["scenario_tags"][0] == "compound" else []) +
                        (["check_eval_independence"] if entry.get("semantic_matches") else []),
                        "language_and_context_review": "pending", "training_eligible": False,
                        "candidate_sha256": sha256(jsonl([revised]).encode()).hexdigest()})
    gold = _rows(fixed["evaluation_gold_100.jsonl"])
    overlap = audit_independence(gold, (t["content"] for r in rows for t in r["messages"][::2]))
    metrics = None
    if model_dir is not None:
        generated = [row for row in rows if row["dialogue_id"].startswith("b2-")]
        legacy = [row for row in rows if not row["dialogue_id"].startswith("b2-")]
        matches, metrics = semantic_screen(generated, legacy, gold, model_dir)
        for review in reviews:
            review["semantic_matches_step11h"] = matches.get(review["id"], {})
    reviews.sort(key=lambda row: (
        row["original_status"] != "clinical_hold",
        not any("independent_eval" in row.get(field, {}) for field in
                ("semantic_matches_b2", "semantic_matches_step11h")),
        row["original_status"] != "human_followup", row["priority"],
        not bool(row["semantic_matches_b2"] or row.get("semantic_matches_step11h")), row["id"],
    ))
    destination.mkdir(parents=True, exist_ok=False)
    for name, data in (("train.jsonl", jsonl(rows)), ("row_review_960.jsonl", jsonl(reviews)),
                       ("clinical_review_queue.jsonl", jsonl(r for r in reviews if r["clinical_review"])),
                       ("eligible_train.jsonl", "")):
        (destination / name).write_text(data, encoding="utf-8", newline="\n")
    for split in ("validation.jsonl", "test.jsonl"):
        (destination / split).write_bytes(frozen[split])
    validate_release(destination)
    _load_verified(source, {name: sha256(blob).hexdigest() for name, blob in frozen.items()})
    _load_verified(evaluation, EVALUATION_SHA)
    summary = {"rows_reviewed": len(reviews), "changed_rows": sum(bool(r["changes"]) for r in reviews),
               "changed_turns": sum(len(r["changes"]) for r in reviews), "training_eligible": 0,
               "changes_by_category": dict(Counter(r["category"] for r in reviews if r["changes"])),
               "before_findings": dict(Counter(flag for r in reviews for flag in r["before"])),
               "after_findings": dict(Counter(flag for r in reviews for flag in r["after"])),
               "peak_repeats": {role: [frequency(originals, role), frequency(rows, role)]
                                for role in ("user", "assistant")},
               "clinical_review": sum(r["clinical_review"] for r in reviews),
               "retained_holds": dict(Counter(r["original_status"] for r in reviews
                                              if r["original_status"] in CORE_HOLDS)),
               "prior_semantic_flags": sum(bool(r["semantic_matches_b2"]) for r in reviews),
               "evaluation_lexical_overlap": overlap, "new_semantic_screen": metrics}
    (destination / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                               encoding="utf-8")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("source", "evaluation", "destination"):
        parser.add_argument(field, type=Path)
    parser.add_argument("--model", type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.evaluation, args.destination, args.model), indent=2))
