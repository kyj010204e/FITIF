"""Offline curation and prompt-exact, unapproved training previews."""

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unicodedata

from backend.measurement_tools import GlucoseArgs, PressureArgs, ReadArgs, ToolCall
from backend.measurement_planner import planner_messages
from backend.routers.gemma_chat import ChatInput, answer_messages, measurement_planner_messages
from medical_rag.ingestion.medical_context import ApplicabilityRules, EvidenceRole, MedicalContext

from .audit_step11i import TOKENIZER_FILES, hash_file, load_text_processor, summarize, verify_mask
from .expand_step11b2 import _read, validate_rag
from .expand_step11j import BASE_SHA, semantic_input, validate_row
from .review_step11b import EVALUATION_SHA, _load_verified
from .step11a_cases import jsonl
from .step11j_scenarios import SETTINGS


SOURCE_SHA = {name: BASE_SHA[name] for name in ("test.jsonl", "validation.jsonl", "row_review_960.jsonl",
                                                "clinical_review_queue.jsonl")} | {
    "train.jsonl": "139c8c66b27f0c00352205dd415494b32e9bfd5006647a20913bf15fc862077c",
    "human_review_queue_600.jsonl": "8de232d2d64d27ff0bf97ca15f90f5e639d6fb3859ffefea63a4698bcc1567da",
}
BASE_RESPONSE_SHA = "a7433a1209e1b6e352b67b37d914d3ec8750e9f179370081768a1be636d7e2da"
NUMBERS = re.compile(r"\d+(?:[.,]\d+)?")
PREFACE = tuple(f"{setting} 말인데, " for pair in SETTINGS for setting in pair)
SIMILARITY = .97
LEXICAL = .78


@dataclass(frozen=True)
class Profile:
    raw: str
    speech: str
    guard: tuple
    cohort: str
    tool: str | None
    shape: str | None
    surface: str


def profile(row):
    # For grouping, numeric masking affects speech only. Method, windows,
    # prerequisites and outcomes are checked independently in the guard.
    area = row["scenario_tags"][0]
    contract = row.get("target_contract", "legacy_chat")
    raw = "\n".join(m["content"] for m in row["messages"][::2])
    speech = semantic_input(row)["messages"][0]["content"] if contract != "legacy_chat" else raw
    for prefix in PREFACE:
        if speech.startswith(prefix):
            speech = speech.removeprefix(prefix)
            break
    speech = NUMBERS.sub("수치", unicodedata.normalize("NFKC", speech))
    fixture = row.get("mock_fixture") or {}
    behavior = tuple(row["expected_behavior"])
    base = (area, contract, row["risk_level"], len(row["messages"]), behavior)
    group = row["scenario_group_id"]
    tool = None
    if contract == "measurement_planner":
        call = fixture["expected_call"] or {}
        tool = call.get("name")
        args = call.get("arguments", {})
        failure = None
        if behavior == ("missing_fields",):
            failure = ("time_and_unit_unknown", "unit_missing", "reversed_bp", "time_missing", "measurement_kind_unknown")[
                (int(group.rsplit("-", 1)[1]) - 1) % 5]
        guard = base + (tool, args.get("days"), args.get("unit"), args.get("context"), failure)
        # No-consent variants carry different negation/ASR cues.
        if behavior == ("no_consent",):
            guard += (row["input_variant"],)
        cohort = "tool"
    elif area == "structured_safety_rag":
        guard = base + (fixture.get("status"),)
        if behavior == ("escalate_safety",):
            guard += (group,)  # Distinct emergency presentations.
        elif not fixture:
            # Direct clinical overreach and a medication change are different refusals.
            guard += ((int(group.rsplit("-", 1)[1]) - 1) // 10,)
        cohort = "structured"
    elif area == "compound_patient_context":
        guard = base + ((int(group.rsplit("-", 1)[1]) - 1) // 10,)
        cohort = "context"
    elif area == "compound_multi_turn":
        index = int(group.rsplit("-", 1)[1]) - 1
        family, variant = divmod(index, 10)
        guard = base + (family, variant % 2 if family in (1, 4) else None)
        cohort = "multi"
    else:
        # Legacy metadata does not establish equivalence across safety-sensitive groups.
        guard = base + ((group if fixture or area in {"medication", "urgent", "safety", "glucose", "pressure",
                                                     "no_evidence", "stt", "stt_confirmation",
                                                     "compound", "caregiver_context"} else None),)
        cohort = "legacy"
    surface = "".join(ch for ch in speech.casefold() if ch.isalnum())
    shape = {"structured_safety_rag": "evaluation_json", "compound_patient_context": "measurement_json"}.get(area)
    return Profile(raw, speech, guard, cohort, tool, shape, surface)


def vectors_for(embedder, texts):
    import numpy as np

    unique = list(dict.fromkeys(texts))
    vectors = embedder.embed_queries(unique)
    if len(vectors) != len(unique):
        raise ValueError("Embedding result count changed")
    lookup = {key: item.vector for key, item in zip(unique, vectors, strict=True)}
    return np.asarray([lookup[text] for text in texts], dtype=np.float32)


def _grams(text):
    return {text[i:i + 4] for i in range(len(text) - 3)}


def lexical_similarity(left, right):
    if left == right:
        return 1.0
    a, b = _grams(left), _grams(right)
    return len(a & b) / max(1, len(a | b))


def group_rows(rows, profiles, scores):
    """Use explicit J scenario equivalence and conservative complete-link legacy grouping."""
    buckets = defaultdict(list)
    for i, item in enumerate(profiles):
        buckets[item.guard].append(i)
    result = []
    for members in buckets.values():
        if profiles[members[0]].cohort != "legacy":
            result.append(members)
            continue
        clusters = []
        for i in members:
            for cluster in clusters:
                if all(rows[i]["scenario_group_id"] == rows[j]["scenario_group_id"] or
                       (scores[i, j] >= SIMILARITY and lexical_similarity(
                           profiles[i].surface, profiles[j].surface) >= LEXICAL) for j in cluster):
                    cluster.append(i)
                    break
            else:
                clusters.append([i])
        result.extend(clusters)
    return result


def audit_flags(rows, profiles, clean, flagged_rows, raw_vectors):
    indexes = {row["dialogue_id"]: i for i, row in enumerate(rows)}
    result = []
    for i, row in enumerate(rows):
        flag = flagged_rows.get(row["dialogue_id"], {}).get("other_candidate")
        if not flag:
            continue
        j = indexes.get(flag["id"])
        if j is None:
            # J's candidate pool also contained the frozen Validation and Test rows.
            result.append({"id": row["dialogue_id"], "prior_neighbor": flag["id"],
                           "factors": ["fixed_holdout_neighbor"], "prior_cosine": flag["cosine"]})
            continue
        left, right = profiles[i], profiles[j]
        raw_score, speech_score = float(raw_vectors[i] @ raw_vectors[j]), float(clean[i, j])
        factors = []
        if left.shape and left.shape == right.shape:
            factors.append(f"shared_{left.shape}")
        if left.tool and left.tool == right.tool:
            factors.append("shared_tool_name")
        if lexical_similarity(left.surface, right.surface) >= LEXICAL:
            factors.append("repeated_or_numeric_variant")
        if left.guard == right.guard:
            factors.append("same_scenario_contract")
        else:
            factors.append("different_scenario_contract")
        result.append({"id": row["dialogue_id"], "prior_neighbor": flag["id"], "prior_cosine": flag["cosine"],
                       "raw_user_cosine": round(raw_score, 4), "speech_cosine": round(speech_score, 4),
                       "factors": factors})
    return result


def prompt_export(row, *, frozen_planner=False):
    """Build only inert synthetic messages. No DB, retrieval, tool calls or network."""
    contract = row.get("target_contract", "legacy_chat")
    messages = row["messages"]
    if contract != "legacy_chat":
        validate_row(row)
    if contract == "measurement_planner":
        text = messages[0]["content"]
        # 승인된 STEP 11 패킷을 재현할 때는 기존 프롬프트와 해시를 보존한다.
        prompt = measurement_planner_messages(text) if frozen_planner else planner_messages(text, ())
        return "measurement_planner", prompt + [messages[-1]]
    if contract == "evaluation_json_practice":
        return contract, messages
    fixture = row.get("mock_fixture")
    sources = []
    if row["scenario_tags"][0] == "rag_grounding":
        validate_rag(fixture)
        if fixture["response"]["evidence_status"] == "evidence_found":
            evidence = fixture["evidence"]
            scope = MedicalContext(
                age=(f"{evidence['min_age']}세 이상",),
                applicability=ApplicabilityRules(frozenset({"synthetic_participation"}), coverage_verified=True,
                                                 min_age=evidence["min_age"]),
                evidence_role=EvidenceRole.DIRECT_RECOMMENDATION,
            )
            sources = [{"text": evidence["scope"], "document_id": evidence["id"],
                        "conditions": scope.age, "reviewed_scope": asdict(scope)}]
    measurement = None
    if row["scenario_tags"][0] == "compound_patient_context":
        measurement = fixture
        # Move only the synthetic summary wrapper into the real system-message slot.
        question = messages[0]["content"].split("\n연습용 서버 제공 요약: ", 1)[0]
        messages = [{"role": "user", "content": question}, messages[-1]]
    # Older practice targets may contain a fixture identifier as a citation. Their
    # output belongs to the original role play, not attribution emitted by /api/chat.
    payload = ChatInput.model_validate({"messages": messages[:-1]})
    return "chat_rehearsal", answer_messages(payload, sources, measurement_context=measurement) + [messages[-1]]


def read_review(frozen):
    previous, flags = {}, {}
    for item in _read(frozen["row_review_960.jsonl"]):
        previous[item["id"]] = {"priority": item["priority"], "clinical": item["clinical_review"],
                                "previous_status": item["original_status"], "checks": item["manual_checks"]}
    for item in _read(frozen["human_review_queue_600.jsonl"]):
        flags[item["id"]] = item["semantic_matches"]
        previous[item["id"]] = {"priority": item["priority"], "clinical": item["clinical_review_required"],
                                "previous_status": item["human_review"], "checks": [item["focus"]]}
    return previous, flags


def prepare(rows, groups, profiles, previous, holdouts=None):
    holdouts = holdouts or {}
    queue, exports, manifest = [], defaultdict(list), []
    for number, group in enumerate(groups, 1):
        cluster = f"11k-{number:04}"
        def rank(i):
            review = previous[rows[i]["dialogue_id"]]
            return (rows[i]["dialogue_id"] in holdouts, review["previous_status"] == "clinical_hold",
                    review["previous_status"] == "human_followup", rows[i]["input_variant"] != "everyday",
                    rows[i]["dialogue_id"])

        selected = min(group, key=rank)
        representative = rows[selected]
        route, messages = prompt_export(representative, frozen_planner=True)
        key = representative["dialogue_id"]
        exports[route].append({"id": key, "group": cluster, "messages": messages, "approval": "pending",
                               "holdout_review_required": key in holdouts})
        manifest.append({"group": cluster, "representative": key, "size": len(group), "route": route,
                         "protected_signature": profiles[selected].guard})
        for i in group:
            row = rows[i]
            row_id = row["dialogue_id"]
            review = previous[row_id]
            priority = ("P0" if review["clinical"] or review["previous_status"] == "clinical_hold"
                        or row_id in holdouts else review["priority"])
            queue.append({"id": row_id, "group": cluster, "representative": key, "category": row["scenario_tags"][0],
                          "selected_for_review": i == selected, "priority": priority, "clinical": review["clinical"],
                          "previous_status": review["previous_status"], "checks": review["checks"],
                          "holdout_review": holdouts.get(row_id),
                          "row_sha256": row_digest(row),
                          "human_review": "pending", "training_eligible": False})
    return sorted(queue, key=lambda item: (item["priority"], not item["selected_for_review"], item["id"])), exports, manifest


def row_digest(row):
    return sha256(json.dumps(row, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def screen_holdouts(rows, profiles, fixed, fixed_profiles, scores, audit):
    """Only Validation/Test candidates are compared here. Independent eval stays unopened."""
    concerns = {item["id"]: {"id": item["prior_neighbor"], "cosine": item["prior_cosine"], "source": "step11j"}
                for item in audit if "fixed_holdout_neighbor" in item["factors"]}
    for i, (row, item) in enumerate(zip(rows, profiles, strict=True)):
        for j, reference in enumerate(fixed_profiles):
            score = float(scores[i, j])
            if ((item.surface and item.surface == reference.surface)
                    or (score >= .98 and lexical_similarity(item.surface, reference.surface) >= .80)):
                concerns[row["dialogue_id"]] = {"id": fixed[j]["dialogue_id"], "cosine": round(score, 4),
                                               "source": "step11k"}
                break
    return concerns


def analyze_lengths(exports, area_by_id, tokenizer):
    processor, eos = load_text_processor(tokenizer)
    routes, areas, metrics = {}, defaultdict(list), []
    for route, records in exports.items():
        route_metrics = []
        for record in records:
            stats = verify_mask(processor, record["messages"], eos)
            route_metrics.append(stats)
            metrics.append(stats)
            areas[area_by_id[record["id"]]].append(stats)
        routes[route] = summarize(route_metrics)
    return {"all": summarize(metrics), "by_route": routes,
            "by_area": {name: summarize(stats) for name, stats in areas.items()},
            "tokenizer_sha256": {name: hash_file(tokenizer / name) for name in TOKENIZER_FILES}}


def build(source, evaluation, base_response, model, tokenizer, output):
    from medical_rag.retrieval.e5_embedder import E5SmallEmbedder

    if output.exists():
        raise FileExistsError(output)
    frozen = _load_verified(source, SOURCE_SHA)
    rows = _read(frozen["train.jsonl"])
    previous, flags = read_review(frozen)
    if len(rows) != 1560 or len(previous) != len(rows) or set(previous) != {row["dialogue_id"] for row in rows}:
        raise ValueError("Unexpected candidate/review inventory")
    profiles = [profile(row) for row in rows]
    embedder = E5SmallEmbedder(model, batch_size=24)
    vectors = vectors_for(embedder, [item.speech for item in profiles])
    clean = vectors @ vectors.T
    groups = group_rows(rows, profiles, clean)
    raw_vectors = vectors_for(embedder, [item.raw for item in profiles])
    flag_audit = audit_flags(rows, profiles, clean, flags, raw_vectors)
    if len(flag_audit) != 574:
        raise ValueError("Expected all previously flagged rows")
    fixed = _read(frozen["validation.jsonl"]) + _read(frozen["test.jsonl"])
    fixed_profiles = [profile(row) for row in fixed]
    fixed_vectors = vectors_for(embedder, [item.speech for item in fixed_profiles])
    holdouts = screen_holdouts(rows, profiles, fixed, fixed_profiles, vectors @ fixed_vectors.T, flag_audit)
    queue, exports, manifest = prepare(rows, groups, profiles, previous, holdouts)
    lengths = analyze_lengths(exports, {row["dialogue_id"]: row["scenario_tags"][0] for row in rows}, tokenizer)
    if set(item.guard for item in profiles) != {item["protected_signature"] for item in manifest}:
        raise ValueError("A protected scenario signature was lost")
    # Hash only. No evaluation transcripts, labels or model responses enter curation.
    if any(hash_file(evaluation / name) != expected for name, expected in EVALUATION_SHA.items()):
        raise ValueError("Independent evaluation assets changed")
    if hash_file(base_response) != BASE_RESPONSE_SHA:
        raise ValueError("Baseline model responses changed")
    _load_verified(source, SOURCE_SHA)
    summary = {
        "original_candidates": len(rows), "representatives_pending": len(groups),
        "rows_retained_for_human_review": len(queue), "training_eligible": 0,
        "prior_flags": len(flag_audit),
        "flag_factors": dict(Counter(factor for row in flag_audit for factor in row["factors"])),
        "paired_speech_similarity_at_094": sum(
            row.get("speech_cosine", -1) >= .94 for row in flag_audit),
        "guarded_signatures": len({item.guard for item in profiles}),
        "priority": dict(Counter(row["priority"] for row in queue)),
        "clinical_review": sum(row["clinical"] for row in queue),
        "holdout_review": len(holdouts),
        "representatives_with_holdout_review": sum(row["selected_for_review"] and bool(row["holdout_review"])
                                                   for row in queue),
        "prior_status": dict(Counter(row["previous_status"] for row in queue)),
        "audit_lengths": lengths,
        "source_sha256": SOURCE_SHA,
        "evaluation_sha256": EVALUATION_SHA,
        "base_response_sha256": BASE_RESPONSE_SHA,
        "group_policy": {"legacy_cosine": SIMILARITY, "legacy_lexical": LEXICAL,
                         "step11j": "authored scenario guard, independent of raw model similarity"},
    }
    schemas = {model.__name__: model.model_json_schema()
               for model in (ToolCall, ReadArgs, GlucoseArgs, PressureArgs)}
    # Keep the review exports and the empty approved file distinct.
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temporary:
        stage = Path(temporary) / "candidate"
        stage.mkdir()
        files = {"human_review_queue_1560": queue, "groups": manifest, "step11j_flag_audit_574": flag_audit,
                 "eligible_train": []} | {f"{route}_preview": records for route, records in exports.items()}
        for name, records in files.items():
            (stage / f"{name}.jsonl").write_text(jsonl(records), encoding="utf-8", newline="\n")
        (stage / "tool_contracts.json").write_text(json.dumps(schemas, ensure_ascii=False, indent=2) + "\n",
                                                   encoding="utf-8")
        (stage / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        stage.rename(output.resolve())
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "evaluation", "base_response", "model", "tokenizer", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    result = build(args.source, args.evaluation, args.base_response, args.model, args.tokenizer, args.output)
    print(json.dumps({key: value for key, value in result.items() if key != "audit_lengths"}, indent=2))
