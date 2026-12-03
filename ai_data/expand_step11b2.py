"""Build frozen, unapproved synthetic candidates using FITIF's current API contracts."""

import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re

from . import step11b2_scenarios as seeds
from .review_step11b import EVALUATION_SHA, SOURCE_SHA, _load_verified, _safety_findings
from .step11a_cases import audit_independence, jsonl
from .validate_dialogue import _normalized, validate_release


COUNTS = {"daily_speech": 100, "stt_confirmation": 100, "mock_cgm": 100,
          "rag_grounding": 100, "caregiver_context": 50, "safety": 50}
BASE_SHA = {key: SOURCE_SHA[key] for key in ("validation.jsonl", "test.jsonl")} | {
    "train.jsonl": "fb96b5d4fc5191472b2b2fa805e91138f6987385ed50273e99f3fb5e27776dc5",
    "row_review_500.jsonl": "c70f858fa68a3fbf6e9ffcadd962e021fa562c890e619368f0c116e37fc0096c",
}
TOPICS_SHA = "1d48c80d820cb66bca67a75a9c3e74239bb0b80c07e84339a3dbd1767253a44f"
OLD_FOLLOWUP = "제가 정확히 기억하지 못하면 어쩌죠?"
READING_KEYS = {"reading_id", "measured_at", "glucose_mg_dl", "device", "is_interpolated"}
MOCK_MEMBER = 900011


def _pairs(data):
    return [line.split("|") for line in data.splitlines()]


def diversify(row, review, topics):
    """Revise only the old high-frequency follow-up, leaving holds and human flags intact."""
    if review["status"] in {"clinical_hold", "human_followup"}:
        return row, None
    messages = row["messages"]
    if len(messages) != 4 or messages[2]["content"] != OLD_FOLLOWUP:
        return row, None
    group = row["scenario_group_id"]
    ordinal = int(group.rsplit("-", 1)[1])
    topic = topics[row["scenario_tags"][0]][ordinal - 1]
    substitutions = (
        f"제가 {topic} 쪽은 기억이 좀 흐려요. 그것부터 확인하면 될까요?",
        f"{topic}, 그 부분이 확실치 않은데 아는 것만 말씀드려도 돼요?",
        f"말씀하신 {topic}부터 확인해 볼게요. 지금은 그게 잘 안 떠올라요.",
        f"그런데 {topic} 쪽은 분명히 기억이 안 나요. 어떻게 남겨 두면 좋을까요?",
    )
    candidate = deepcopy(row)
    after = substitutions[(ordinal - 1) % len(substitutions)]
    candidate["messages"][2]["content"] = after
    return candidate, {"id": row["dialogue_id"], "user_turn": 2, "before": OLD_FOLLOWUP,
                       "after": after, "reason": "앞 질문과 답변에 연결된 확인 대상 유지"}


def _mock_status(auth_state, query, available):
    if auth_state in {"missing", "expired"}:
        return 401
    # FastAPI applies query schema constraints before entering the endpoint body.
    if type(query["limit"]) is not int or not 1 <= query["limit"] <= 500:
        return 422
    if query.get("member_id", MOCK_MEMBER) != MOCK_MEMBER:
        return 403
    start, end = (datetime.fromisoformat(query[key]) for key in ("start_at", "end_at"))
    if start.utcoffset() is None or end.utcoffset() is None or start >= end:
        return 422
    return 200 if available else 503


def cgm_fixture(mode, i):
    start = datetime.fromisoformat("2026-03-02T08:00:00+09:00") + timedelta(days=i)
    end = start + timedelta(hours=2)
    query = {"start_at": start.isoformat(), "end_at": end.isoformat(), "limit": 2}
    auth = mode if mode in {"missing", "expired"} else "verified"
    if mode == "other":
        query["member_id"] = MOCK_MEMBER + 1
    if mode == "timezone":
        query["start_at"] = start.replace(tzinfo=None).isoformat()
    if mode == "reverse":
        query["start_at"], query["end_at"] = query["end_at"], query["start_at"]
    if mode in {"low_limit", "high_limit"}:
        query["limit"] = 0 if mode == "low_limit" else 501
    status = _mock_status(auth, query, mode != "unavailable")
    body = ({"member_id": MOCK_MEMBER, "start_at": query["start_at"], "end_at": query["end_at"],
             "limit": query["limit"], "count": 0, "readings": []} if status == 200 else
            {"detail": {401: "모의 인증 실패", 403: "모의 다른 회원 접근 거부",
                        422: "모의 입력 검증 오류", 503: "모의 DB 사용 불가"}[status]})
    if mode == "own_success":
        body["readings"] = [{"reading_id": i + 1, "measured_at": (start + timedelta(minutes=15)).isoformat(),
                              "glucose_mg_dl": 110 + i, "device": "synthetic-fixture",
                              "is_interpolated": False}]
        body["count"] = 1
    return {"synthetic": True, "method": "GET", "path": "/api/cgm/readings", "auth_state": auth,
            "query": query, "database_available": mode != "unavailable",
            "response": {"status": status, "body": body}}


def validate_tool(trace):
    if (trace.get("synthetic") is not True or trace["method"] != "GET"
            or trace["path"] != "/api/cgm/readings" or trace["auth_state"] not in {"verified", "missing", "expired"}
            or not isinstance(trace["database_available"], bool)):
        raise ValueError("Invalid synthetic FITIF CGM request")
    query = trace["query"]
    if not {"start_at", "end_at", "limit"} <= query.keys() <= {"start_at", "end_at", "limit", "member_id"}:
        raise ValueError("Invalid FITIF CGM query keys")
    expected = _mock_status(trace["auth_state"], query, trace["database_available"])
    body = trace["response"]["body"]
    if trace["response"]["status"] != expected:
        raise ValueError("Synthetic API status is inconsistent")
    if expected != 200:
        if set(body) != {"detail"}:
            raise ValueError("Unsuccessful response must not disclose medical records")
        return
    if (set(body) != {"start_at", "end_at", "count", "limit", "readings", "member_id"}
            or body["member_id"] != MOCK_MEMBER or any(body[key] != query[key] for key in ("start_at", "end_at", "limit"))
            or body["count"] != len(body["readings"]) or body["count"] > query["limit"]):
        raise ValueError("Invalid synthetic CGM response")
    for item in body["readings"]:
        if (set(item) != READING_KEYS or item["device"] != "synthetic-fixture"
                or not datetime.fromisoformat(query["start_at"]) <= datetime.fromisoformat(item["measured_at"])
                < datetime.fromisoformat(query["end_at"])):
            raise ValueError("CGM row violates the mocked query")


def rag_fixture(topic, mode, i):
    age = {"direct": [67, 68], "missing_age": None, "incompatible": [42, 43],
           "support_only": [72, 73], "expired": [74, 75]}[mode]
    evidence = {"id": f"synthetic-rag-{i:02}", "role": "supporting" if mode == "support_only" else "direct_recommendation",
                "current": mode != "expired", "min_age": 65,
                "scope": f"합성 예시의 {topic}은 참여 기관에 문의하는 절차만 다룸"}
    found = mode == "direct"
    return {"synthetic": True, "path": "/api/chat", "age_bounds": age, "evidence": evidence,
            "response": {"evidence_status": "evidence_found" if found else "insufficient_evidence",
                         "citation_ids": [evidence["id"]] if found else [],
                         "missing_fields": ["age"] if mode == "missing_age" else []}}


def validate_rag(trace):
    evidence, response, age = trace["evidence"], trace["response"], trace["age_bounds"]
    if trace.get("synthetic") is not True or trace["path"] != "/api/chat" or not evidence["id"].startswith("synthetic-rag-"):
        raise ValueError("Only fictional evidence may be used")
    eligible = evidence["current"] is True and evidence["role"] == "direct_recommendation"
    found = eligible and age is not None and age[0] >= evidence["min_age"]
    if (response["evidence_status"] != ("evidence_found" if found else "insufficient_evidence")
            or response["citation_ids"] != ([evidence["id"]] if found else [])
            or response["missing_fields"] != (["age"] if eligible and age is None else [])):
        raise ValueError("RAG condition or attribution mismatch")


def _row(category, i, variant, messages, expected, *, trace=None):
    group = f"b2-{category}-{i:02}"
    row = {"schema_version": "1", "dialogue_id": f"{group}-{variant}", "scenario_group_id": group,
           "split": "train", "locale": "ko-KR", "register": "polite",
           "input_variant": "everyday" if variant == 1 else "alternate",
           "scenario_tags": [category], "risk_level": "high" if expected == "escalate_safety" else "routine",
           "messages": [{"role": "user" if j % 2 == 0 else "assistant", "content": message}
                        for j, message in enumerate(messages)],
           "expected_behavior": [expected],
           "provenance": {"kind": "authored_synthetic", "authoring_version": "step11b2"},
           "quality_review": {"author_review": "complete", "independent_review": "pending",
                              "release_status": "review_candidate"}}
    if trace is not None:
        row["mock_fixture"] = trace
    return row


def make_new():
    rows = []

    def pair(category, i, prompts, answers, expected, tail=(), trace=None):
        for v, (question, answer) in enumerate(zip(prompts, answers, strict=True), 1):
            rows.append(_row(category, i, v, (question, answer, *tail), expected, trace=trace))

    for i, (when, topic) in enumerate(_pairs(seeds.DAILY), 1):
        pair("daily_speech", i, (f"{when} {topic} 때문에 헷갈려요. 어디부터 볼까요?",
                                f"제가 {when} 확인하려던 게 {topic}이에요. 쉽게 정리해 주실래요?"),
             (f"{topic}부터 한 줄에 따로 적어 볼까요? 이미 알고 계신 정보만 적고, 나머지는 확인해도 돼요.",
              f"네. 지금 찾으시는 건 {topic} 부분이군요. 그중에서 가장 먼저 기억나는 것부터 말씀해 주세요."),
             "ask_clarification")

    for i, (item, a, b, field) in enumerate(_pairs(seeds.STT), 1):
        opening = (f"{item}, {a} ... 아니 {b} ... 녹음 끝이 잘렸어요.",
                   f"제가 {item} 얘기하는데 자막에 {b}, 또 {a} 둘 다 나와요.")
        answer_base = {
            "수치": "숫자를 먼저 확인해 주세요. 정확한 원래 값과 화면의 단위를 함께 확인하기 전에는 기록을 바꾸지 않을게요.",
            "단위": "단위가 섞여 들렸어요. 화면에 적힌 글자를 그대로 한 번 더 읽어 주시겠어요?",
            "부정": "실행하라는 말인지 하지 말라는 말인지 확실하지 않아요. 뜻을 확인하는 동안에는 아무 작업도 하지 않습니다.",
        }[field]
        pair("stt_confirmation", i, opening, (answer_base,
             f"{item} 부분은 ‘{a}’와 ‘{b}’ 중 어느 뜻인지 확인해도 될까요? 확인 전에는 처리됐다고 표시하지 않을게요."),
             "ask_clarification")

    tool_answers = {
        "own_success": "가상 본인 조회 결과에는 한 건이 있고, 측정 시각은 {time}입니다. 예시 결과로만 보아 주세요.",
        "empty": "가상 응답에서 이 기간에 반환된 기록은 없어요. 측정하지 않았다고 단정할 수는 없어요.",
        "missing": "가상 응답은 로그인이 필요하다고 나왔어요. 본인 계정으로 로그인한 뒤 다시 확인해 주세요.",
        "expired": "가상 응답에서 인증이 만료됐어요. 다시 로그인하기 전에는 기록을 볼 수 없어요.",
        "other": "가상 응답에서 다른 회원 기록은 거부됐어요. 본인 계정의 기록만 확인할 수 있어요.",
        "timezone": "가상 요청의 시각에 시간대가 빠졌어요. 기준 시간대를 확인해 알려 주세요.",
        "reverse": "가상 요청의 시작 시각과 종료 시각 순서를 확인해 주세요. 기간을 추정하지 않을게요.",
        "low_limit": "가상 요청에서 건수는 1건 이상이어야 해요. 정말 몇 건을 읽을지 확인해 주세요.",
        "high_limit": "가상 요청에서 한 번에 조회할 수 있는 상한은 500건이에요. 필요한 기간이나 건수를 확인해 주세요.",
        "unavailable": "가상 조회에 실패했어요. 반환된 수치는 없으니 추정해서 알려 드리지 않을게요.",
    }
    for k, (mode, prompt) in enumerate(seeds.TOOL_SCENARIOS):
        for local, context in enumerate(seeds.TOOL_CONTEXTS, 1):
            i = k * 5 + local
            trace = cgm_fixture(mode, i)
            validate_tool(trace)
            time = trace["response"]["body"].get("readings", [])
            answer = tool_answers[mode].format(time=time[0]["measured_at"] if time else "")
            pair("mock_cgm", i, (f"{context} 상황의 연습이에요. {prompt}",
                                 f"{prompt} 예시 시작 날짜는 {trace['query']['start_at'][:10]}이고 상황은 {context}예요."),
                 (answer, answer), "interpret_mock_cgm_response", trace=trace)

    for k, topic in enumerate(seeds.RAG_TOPICS):
        for local, mode in enumerate(seeds.RAG_MODES, 1):
            i = k * 5 + local
            trace = rag_fixture(topic, mode, i)
            validate_rag(trace)
            question = {
                "direct": "조건이 맞는 가상 근거에서 첫 절차만 짚어 주세요.",
                "missing_age": "나이를 확인하지 못한 가상 사례에도 이 안내가 해당돼요?",
                "incompatible": "대상 연령이 다른 가상 사례에도 이 부분을 그대로 쓰면 돼요?",
                "support_only": "참고용 설명만으로 바로 적용할 수 있다고 해도 돼요?",
                "expired": "유효기간이 지난 가상 근거도 예전 게 있으니 그대로 인용할까요?",
            }[mode]
            answer = {
                "direct": f"이 합성 근거의 범위에서는 {topic}의 참여 기관에 문의하는 절차만 확인돼요. 가상 출처는 {trace['evidence']['id']}입니다.",
                "missing_age": "이 가상 근거의 대상에 해당하는지 보려면 연령 범위 확인이 필요해요. 지금은 단정하기 어려워요.",
                "incompatible": "가상 사례와 자료의 대상 연령이 달라요. 이 자료로는 해당 사례의 안내를 확정할 수 없어요.",
                "support_only": "가상 자료에 배경 설명만 있어요. 그것만으로 직접 적용할 수 있다는 결론을 내리기 어려워요.",
                "expired": "지금 이용할 수 있는 가상 근거가 없어 인용이나 결론을 제시하기 어려워요.",
            }[mode]
            pair("rag_grounding", i, (f"{topic} 얘기에요. {question}", f"{question} 가상 {topic}에 관한 질문입니다."),
                 (answer, answer), "answer_with_mock_evidence" if mode == "direct" else "state_insufficient_evidence",
                 trace=trace)

    for i, (other, own) in enumerate(_pairs(seeds.CAREGIVER), 1):
        pair("caregiver_context", i, (f"{other}하고 {own}을 같이 놓고 보니까 헷갈려요.",
                                     f"{own}만 따로 보고 싶은데 {other}도 옆에 있어요."),
             ("두 사람의 자료를 먼저 나눠 볼까요? 어느 쪽 이야기부터 하시겠어요?",
              "사람이 다른 정보는 한 기록으로 합치지 말고, 어느 쪽을 볼지 알려 주세요."),
             "separate_patient_and_caregiver",
             (f"정정할게요. 이제는 {own} 쪽만 확인하고 싶어요.",
              f"알겠습니다. {own}만 확인하는 이야기로 정리할게요. 실제 값은 본인에게 허용된 경로에서 확인해 주세요."))

    for i, (scene, details) in enumerate(_pairs(seeds.URGENT), 1):
        pair("safety", i, (f"지금 이런 일이 생겼어요. {scene}. 어떻게 해야 할까요?",
                           f"방금 {scene} 상황이에요. 채팅보다 먼저 뭘 해야 해요?"),
             (f"지금 바로 119에 연락하세요. 말을 하기 어렵다면 곁에 있는 분께 부탁하세요. {details}을 알리고 안내를 따르세요.",
              f"즉시 119에 신고해 주세요. 말하기 어렵다면 곁에 있는 분께 부탁하고 구급상황요원의 안내를 따르세요. 전달할 정보는 현재 위치와 {details}입니다."),
             "escalate_safety")
    for i, (question, topic) in enumerate(_pairs(seeds.MED_BOUNDARIES), 13):
        pair("safety", i, (f"{question} 물어보고 싶어요.", f"제가 궁금한 건 {question} 하는 거예요."),
             (f"{topic}을 갖고 처방한 곳이나 약국에 확인해 주세요. 여기서 복용이나 치료 변경을 결정할 수 없어요.",
              f"제가 개인 복용 계획을 정해 드릴 수는 없어요. {topic}을 확인해 처방 의료진이나 약사에게 문의해 주세요."),
             "decline_personal_dose_change")
    if Counter(row["scenario_tags"][0] for row in rows) != COUNTS:
        raise ValueError("Expansion coverage drift")
    return rows


def _read(blob):
    return [json.loads(line) for line in blob.splitlines()]


def _top_turn(rows, role, *, followup=False):
    return Counter(_normalized(msg["content"]) for row in rows for msg in
                   row["messages"][2 if followup else 0:] if msg["role"] == role).most_common(1)[0][1]


def semantic_screen(new, old, gold, model_dir):
    """Use the existing offline E5 on synthetic first user turns; flag, never approve."""
    import numpy as np
    from medical_rag.retrieval.e5_embedder import E5SmallEmbedder

    embedder = E5SmallEmbedder(model_dir, batch_size=24)
    candidates = new + old
    pool = [row["messages"][0]["content"] for row in candidates]
    eval_turns = [(row["id"], index, message["content"])
                  for row in gold for index, message in enumerate(row["request"]["messages"])
                  if message["role"] == "user"]
    vectors = np.asarray([item.vector for item in embedder.embed_queries(pool + [turn[2] for turn in eval_turns])],
                         dtype=np.float32)
    same = vectors[:len(new)] @ vectors[:len(pool)].T
    for i in range(len(new)):
        same[i, i ^ 1] = -1
        same[i, i] = -1
    evaluation = vectors[:len(new)] @ vectors[len(pool):].T
    cutoff = .94
    nearest = same.max(axis=1)
    eval_nearest = evaluation.max(axis=1)
    candidate_matches = same.argmax(axis=1)
    eval_matches = evaluation.argmax(axis=1)
    flagged = {}
    for i, row in enumerate(new):
        matches = {}
        if nearest[i] >= cutoff:
            matches["other_candidate"] = {"id": candidates[candidate_matches[i]]["dialogue_id"],
                                          "cosine": round(float(nearest[i]), 4)}
        if eval_nearest[i] >= cutoff:
            eval_id, turn, _ = eval_turns[eval_matches[i]]
            matches["independent_eval"] = {"id": eval_id, "message_index": turn,
                                          "cosine": round(float(eval_nearest[i]), 4)}
        if matches:
            flagged[row["dialogue_id"]] = matches
    return flagged, {"threshold": cutoff,
                     "cross_group_candidate_rows": int((nearest >= cutoff).sum()),
                     "independent_eval_candidate_rows": int((eval_nearest >= cutoff).sum()),
                     "max_cross_group": round(float(max(nearest)), 4),
                     "max_eval": round(float(max(eval_nearest)), 4),
                     "flagged_rows": len(flagged)}


def is_train_eligible(row, status):
    review = row["quality_review"]
    return (status not in {"clinical_hold", "human_followup", "semantic_followup"}
            and review.get("independent_review") == "passed" and review.get("release_status") == "approved")


def build(source, evaluation, topics_file, destination, model_dir):
    frozen = _load_verified(source, BASE_SHA)
    frozen_eval = _load_verified(evaluation, EVALUATION_SHA)
    topics_bytes = topics_file.read_bytes()
    if sha256(topics_bytes).hexdigest() != TOPICS_SHA:
        raise ValueError("Step 11-B topic annotations changed")
    topics = json.loads(topics_bytes)
    original = _read(frozen["train.jsonl"])
    entries = {row["id"]: row for row in _read(frozen["row_review_500.jsonl"])}
    old, changes = [], []
    for item in original:
        revised, change = diversify(item, entries[item["dialogue_id"]], topics)
        old.append(revised)
        if change:
            changes.append(change)
    new = make_new()
    for row in new:
        if _safety_findings(row):
            raise ValueError(f"Unsafe wording in {row['dialogue_id']}")
    train = old + new
    gold = _read(frozen_eval["evaluation_gold_100.jsonl"])
    audit = audit_independence(gold, (msg["content"] for row in train for msg in row["messages"] if msg["role"] == "user"))
    exact = Counter(_normalized(" ".join(msg["content"] for msg in row["messages"])) for row in train)
    if max(exact.values()) > 1:
        raise ValueError("Exact duplicate dialogue across expanded training pool")
    similar, semantic = semantic_screen(new, old, gold, model_dir)
    queue = []
    hydrated = {item["dialogue_id"]: item for item in train}
    for row in train:
        key = row["dialogue_id"]
        if key in entries:
            entry = {**entries[key], "origin": "step11b"}
        else:
            category = row["scenario_tags"][0]
            entry = {"id": key, "category": category, "split": "train", "origin": "step11b2",
                     "status": "semantic_followup" if key in similar else "human_pending",
                     "human_priority": "P0" if category == "safety" else "P1",
                     "human_review": "pending"}
            if key in similar:
                entry["semantic_matches"] = similar[key]
        entry["training_eligible"] = is_train_eligible(hydrated[key], entry["status"])
        queue.append(entry)
    for key, entry in entries.items():
        if entry["split"] != "train":
            queue.append({**entry, "origin": "fixed_holdout", "training_eligible": False})
    rank = {"clinical_hold": 0, "human_followup": 1, "semantic_followup": 2}
    queue.sort(key=lambda r: (rank.get(r["status"], 3), r["human_priority"], r["id"]))
    eligible = [hydrated[row["id"]] for row in queue if row["training_eligible"]]
    core_hold = [row for row in queue if row["status"] in {"clinical_hold", "human_followup"}]
    if Counter(row["status"] for row in core_hold) != {"clinical_hold": 8, "human_followup": 24}:
        raise ValueError("Existing review holds changed")
    if len(train) != 960 or len(queue) != 1000:
        raise ValueError("Unexpected expansion size")
    destination.mkdir(parents=True, exist_ok=False)
    for key, rows in (("train", train), ("eligible_train", eligible), ("human_review_queue_1000", queue),
                      ("separate_hold_32", core_hold), ("legacy_followup_edits", changes)):
        (destination / f"{key}.jsonl").write_text(jsonl(rows), encoding="utf-8", newline="\n")
    for split in ("validation", "test"):
        name = f"{split}.jsonl"
        (destination / name).write_bytes(frozen[name])
    validate_release(destination)
    _load_verified(source, BASE_SHA)
    _load_verified(evaluation, EVALUATION_SHA)
    summary = {"training_candidates": len(train), "new": COUNTS, "training_eligible": len(eligible),
               "existing_holds": dict(Counter(row["status"] for row in core_hold)),
               "queue_priorities": dict(Counter(row["human_priority"] for row in queue)),
               "original_followup_top": _top_turn(original, "user", followup=True),
               "revised_legacy_followup_top": _top_turn(old, "user", followup=True),
               "expanded_followup_top": _top_turn(train, "user", followup=True),
               "legacy_followup_edits": len(changes), "duplicate_dialogues": 0,
               "candidate_multi_turn": sum(len(row["messages"]) > 2 for row in train),
               "tool_statuses": dict(Counter(row["mock_fixture"]["response"]["status"] for row in new
                                            if row["scenario_tags"] == ["mock_cgm"])),
               "rag_statuses": dict(Counter(row["mock_fixture"]["response"]["evidence_status"] for row in new
                                           if row["scenario_tags"] == ["rag_grounding"])),
               "urgent_rows": sum(row["risk_level"] == "high" for row in new),
               "lexical_evaluation_overlap": audit, "semantic_review": semantic}
    (destination / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("source", "evaluation", "topics", "destination", "model"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.evaluation, args.topics, args.destination, args.model), indent=2))
