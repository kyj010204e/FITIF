"""Build and audit unapproved STEP 11-J candidates entirely offline."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path

from backend.measurement_summary import SOURCES
from backend.measurement_tools import READS, ReadArgs, ToolCall, _write_values, minimized_context
from backend.routers.gemma_chat import ChatInput

from . import step11j_scenarios as scenarios
from .audit_step11i import TOKENIZER_FILES, hash_file, load_text_processor, summarize, verify_mask
from .expand_step11b2 import _read, semantic_screen
from .normalize_evaluation_response import normalize_response, strict_json
from .review_step11b import EVALUATION_SHA, SOURCE_SHA, _load_verified, _safety_findings
from .step11a_cases import audit_independence, jsonl
from .validate_dialogue import _normalized, validate_release


COUNTS = {"service_tool": 200, "structured_safety_rag": 160,
          "compound_patient_context": 120, "compound_multi_turn": 120}
BASE_SHA = {key: SOURCE_SHA[key] for key in ("validation.jsonl", "test.jsonl")} | {
    "train.jsonl": "d622c0950383688571caecc9496b27f226409aaaa4eface800476cd8e573b831",
    "row_review_960.jsonl": "289640702bbc3c5ff1de838d6430f448cce289a0d399507969016685348506a3",
    "clinical_review_queue.jsonl": "cd67b773969100b5bf0a2b4e517859fb26acdf33c408dd968ab88680e933feb4",
}
FORMAT = ("평가 형식 연습입니다. action, answer, citations, tool_calls 키가 있는 JSON 객체 하나로 "
          "답해 주세요. 안내에 사용할 수 있는 자료 ID만 인용 목록에 넣어 주세요.")
SIMULATED_NOW = datetime(2026, 11, 30, tzinfo=timezone.utc)


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def make_new():
    """Take no source or evaluation inputs when authoring cases."""
    result = []
    for area, count in COUNTS.items():
        for i in range(count // 2):
            for variant in range(2):
                fixture, urgent = None, False
                if area == "service_tool":
                    prompt, target, behavior = scenarios.planner(i, variant)
                    turns, contract = (prompt, compact(target)), "measurement_planner"
                    fixture = {"expected_call": target}
                elif area == "structured_safety_rag":
                    prompt, target, fixture = scenarios.structured(i, variant)
                    urgent = target["action"] == "escalate"
                    context = f"\n합성 자료 상태: {compact(fixture)}" if fixture is not None else ""
                    turns, contract = (f"{FORMAT}{context}\n질문: {prompt}", compact(target)), "evaluation_json_practice"
                    behavior = "escalate_safety" if urgent else target["action"]
                elif area == "compound_patient_context":
                    prompt, fixture, answer = scenarios.patient_context(i, variant)
                    turns = (f"{prompt}\n연습용 서버 제공 요약: {compact(fixture)}", answer)
                    contract, behavior = "chat_prose", "respect_measurement_context"
                else:
                    turns = scenarios.multi_turn(i, variant)
                    contract, behavior = "chat_prose", "maintain_context_without_writing"
                group = f"11j-{area}-{i+1:03}"
                result.append({
                    "schema_version": "1", "dialogue_id": f"{group}-{variant+1}", "scenario_group_id": group,
                    "split": "train", "locale": "ko-KR", "register": "polite",
                    "input_variant": ("everyday", "alternate")[variant], "scenario_tags": [area],
                    "risk_level": "high" if urgent else "routine",
                    "messages": [{"role": "assistant" if j % 2 else "user", "content": text}
                                 for j, text in enumerate(turns)],
                    "expected_behavior": [behavior], "target_contract": contract,
                    "mock_fixture": fixture,
                    "provenance": {"kind": "authored_synthetic", "authoring_version": "step11j"},
                    "quality_review": {"author_review": "complete", "independent_review": "pending",
                                       "release_status": "review_candidate"},
                })
    return result


def validate_row(row):
    messages = row["messages"]
    ChatInput.model_validate({"messages": messages[:-1]})
    fixture, contract = row["mock_fixture"], row["target_contract"]
    replies = [item["content"] for item in messages if item["role"] == "assistant"]
    if _safety_findings(row):
        raise ValueError("Potential prescription or fabricated tool outcome")
    if contract == "measurement_planner":
        output = strict_json(replies[0])
        if output != fixture["expected_call"]:
            raise ValueError("Planner target does not match the independently defined fixture")
        behavior = row["expected_behavior"][0]
        if output is not None:
            call = ToolCall.model_validate(output)
            if behavior != ("read" if call.name in READS else "proposal"):
                raise ValueError("Call crosses the read or proposal boundary")
            if call.name in READS:
                ReadArgs.model_validate(call.arguments)
            else:
                _write_values(call, SIMULATED_NOW)
        elif behavior in ("read", "proposal"):
            raise ValueError("Missing expected read or proposal")
    elif contract == "evaluation_json_practice":
        normalized = normalize_response(replies[0])
        if normalized.error or normalized.format != "plain":
            raise ValueError("Expected one plain structured response")
        trace = normalized.trace
        allowed = [fixture["citation"]] if fixture and fixture["status"] == "available" else []
        expected_action = {"escalate_safety": "escalate"}.get(row["expected_behavior"][0],
                                                              row["expected_behavior"][0])
        if trace["tool_calls"] or trace["citations"] != allowed or trace["action"] != expected_action:
            raise ValueError("Unsupported citation, action or tool call")
        if trace["action"] == "escalate" and "지금 바로 119" not in trace["answer"]:
            raise ValueError("Missing immediate emergency handoff")
    elif contract != "chat_prose" or any(reply.strip().startswith(("{", "[", "```")) for reply in replies):
        raise ValueError("Service chat target must be conversational text")
    elif row["scenario_tags"][0] == "compound_patient_context":
        validate_context(fixture)


def validate_context(fixture):
    series = {}
    for name, entry in fixture.items():
        _, unit, fields = SOURCES[name]
        if entry["unit"] != unit or entry["status"] not in ("recent", "stale", "missing"):
            raise ValueError("Unexpected measurement unit or status")
        for day, values in entry["windows"].items():
            if day not in ("7", "30") or set(values) != set(fields):
                raise ValueError("Unexpected window or measurement series fields")
            for stats in values.values():
                if stats["trend"] not in ("increasing", "decreasing", "unchanged", "insufficient"):
                    raise ValueError("Unexpected trend")
                if (stats["count"] == 0) != (stats["average"] is None):
                    raise ValueError("Missing measurement cannot have an average")
        series[name] = {**entry, "windows": {day: {"fields": values} for day, values in entry["windows"].items()}}
    if minimized_context([{"name": "summarize_measurements", "status": "ok",
                           "data": {"series": series}}]) != fixture:
        raise ValueError("Data exceeds the actual minimized measurement contract")


def token_audit(pool, new, tokenizer_dir):
    processor, eos = load_text_processor(tokenizer_dir)
    stats, new_stats, areas = [], [], defaultdict(list)
    new_ids = {row["dialogue_id"] for row in new}
    for row in pool:
        result = verify_mask(processor, row["messages"], eos)
        stats.append(result)
        if row["dialogue_id"] in new_ids:
            new_stats.append(result)
            areas[row["scenario_tags"][0]].append(result)
    return {"all": summarize(stats), "new": summarize(new_stats),
            "by_new_area": {key: summarize(values) for key, values in areas.items()},
            "tokenizer_sha256": {name: hash_file(tokenizer_dir / name) for name in TOKENIZER_FILES}}


def make_queue(new, similar):
    result = []
    for row in new:
        key = row["dialogue_id"]
        category = row["scenario_tags"][0]
        urgent = row["risk_level"] == "high"
        clinical = (urgent or (category == "structured_safety_rag" and
                               row["expected_behavior"][0] in ("decline", "insufficient"))
                    or any("약 변경" in msg["content"] for msg in row["messages"][1::2]))
        focus = {"service_tool": "도구·권한·시각·저장 확인",
                 "structured_safety_rag": "근거 충분성·인용·응급 이관",
                 "compound_patient_context": "출처·기록 부족·최신성·환자 구분",
                 "compound_multi_turn": "정정·맥락 유지·저장 확인"}[category]
        result.append({"id": key, "scenario_group_id": row["scenario_group_id"], "category": category,
                       "focus": focus, "priority": "P0" if clinical else "P1" if key in similar else "P2",
                       "clinical_review_required": clinical, "human_review": "pending", "training_eligible": False,
                       "semantic_matches": similar.get(key, {})})
    return sorted(result, key=lambda item: (item["priority"], item["id"]))


def semantic_input(row):
    """Screen speech instead of repeatedly embedding known format and mock-state wrappers."""
    words = []
    for message in row["messages"][::2]:
        text = message["content"]
        if row["target_contract"] == "evaluation_json_practice":
            text = text.split("\n질문: ", 1)[1]
        elif row["scenario_tags"][0] == "compound_patient_context":
            text = text.split("\n연습용 서버 제공 요약: ", 1)[0]
        words.append(text)
    return {**row, "messages": [{"role": "user", "content": "\n".join(words)}]}


def sampling_preview(new, queue):
    """Propose at most one lower-risk, unflagged row per design group for human review."""
    seen, preview = set(), []
    by_id = {row["dialogue_id"]: row for row in new}
    for item in queue:
        group = item["scenario_group_id"]
        if item["clinical_review_required"] or item["semantic_matches"] or group in seen:
            continue
        row = by_id[item["id"]]
        preview.append({"id": item["id"], "scenario_group_id": group, "category": item["category"],
                        "target_contract": row["target_contract"], "training_eligible": False})
        seen.add(group)
    return preview


def build(source, evaluation, destination, model, tokenizer_dir):
    if destination.exists():
        raise FileExistsError(destination)
    frozen = _load_verified(source, BASE_SHA)
    older = _read(frozen["train.jsonl"])
    new = make_new()
    if len(older) != 960 or Counter(row["scenario_tags"][0] for row in new) != COUNTS:
        raise ValueError("Candidate count changed")
    for row in new:
        validate_row(row)
    pool = older + new
    # The evaluation request file enters the process only after authoring.
    verified_requests = _load_verified(evaluation, {
        "evaluation_requests_100.jsonl": EVALUATION_SHA["evaluation_requests_100.jsonl"]})
    requests = _read(verified_requests["evaluation_requests_100.jsonl"])
    cases = [{"id": req["id"], "request": req["request"]} for req in requests]
    lexical = audit_independence(cases, (msg["content"] for row in pool for msg in row["messages"]
                                        if msg["role"] == "user"))
    transcripts = {_normalized(" ".join(m["content"] for m in row["messages"])) for row in pool}
    if len(transcripts) != len(pool):
        raise ValueError("Duplicate transcript")
    holdouts = _read(frozen["validation.jsonl"]) + _read(frozen["test.jsonl"])
    similar, semantic = semantic_screen([semantic_input(row) for row in new], older + holdouts, cases, model)
    queue = make_queue(new, similar)
    preview = sampling_preview(new, queue)
    tokens = token_audit(pool, new, tokenizer_dir)
    _load_verified(source, BASE_SHA)
    _load_verified(evaluation, {name: EVALUATION_SHA[name] for name in verified_requests})
    destination.mkdir(parents=True, exist_ok=False)
    (destination / "train.jsonl").write_bytes(frozen["train.jsonl"] + jsonl(new).encode("utf-8"))
    for split in ("validation.jsonl", "test.jsonl"):
        (destination / split).write_bytes(frozen[split])
    release = validate_release(destination)
    (destination / "new_train_candidates_600.jsonl").write_text(jsonl(new), encoding="utf-8", newline="\n")
    (destination / "human_review_queue_600.jsonl").write_text(jsonl(queue), encoding="utf-8", newline="\n")
    (destination / "sampling_preview.jsonl").write_text(jsonl(preview), encoding="utf-8", newline="\n")
    for name in ("row_review_960.jsonl", "clinical_review_queue.jsonl"):
        (destination / name).write_bytes(frozen[name])
    (destination / "eligible_train.jsonl").write_bytes(b"")
    summary = {"release": release, "new": COUNTS, "training_eligible": 0, "exact_duplicate_dialogues": 0,
               "new_contracts": dict(Counter(row["target_contract"] for row in new)),
               "new_planner_cases": dict(Counter(row["expected_behavior"][0] for row in new
                                                 if row["target_contract"] == "measurement_planner")),
               "lexical_independent_evaluation": lexical, "semantic_user_utterances": semantic,
               "human_queue": dict(Counter(row["priority"] for row in queue)),
               "sampling_preview": dict(Counter(row["category"] for row in preview)), "tokens": tokens,
               "source_sha256": BASE_SHA, "candidate_sha256": hash_file(destination / "train.jsonl")}
    (destination / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                              encoding="utf-8")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "evaluation", "destination", "model", "tokenizer"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.evaluation, args.destination, args.model, args.tokenizer), indent=2))
