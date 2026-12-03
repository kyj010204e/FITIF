"""Local, interactive review and fail-closed release of STEP 11-K representatives."""

import argparse
from collections import Counter
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

from .curate_step11k import SOURCE_SHA, prompt_export, row_digest
from .normalize_evaluation_response import strict_json
from .review_step11b import _safety_findings
from .step12_release import RELEASE_VERSION, SERVICE_ROUTES
from .validate_dialogue import PII


QUEUE = "human_review_queue_1560.jsonl"
PREVIEW_SHA = {
    QUEUE: "9902367e635cf114ebb9aff9e70add94713128c2e6845ade3a5821f26957b23b",
    "chat_rehearsal": "fcc0c0e11dc333a1bbdb60115f6e0a1188d16f25d1cb0b0fc34f011fd0524821",
    "measurement_planner": "8c9ffc50a961694dda551c35871d984c8f1a26262562c04e0c6b13f36a3b186d",
    "evaluation_json_practice": "b7793518b4b639dc5565cf904280e2e0b412e323d6d812540d60244ae6e7e15a",
}
CHECKS = ("dialogue", "patient_context", "expected_behavior", "medical_safety", "tool_accuracy")
CLINICAL_CHECK = "clinical_review"


def read_frozen(path, digest):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"Fingerprint mismatch: {path.name}")
    return [strict_json(line) for line in raw.decode("utf-8").splitlines()]


def unique(rows, key):
    indexed = {row[key]: row for row in rows}
    if len(indexed) != len(rows):
        raise ValueError(f"Duplicate {key}")
    return indexed


def load_packet(source, candidates):
    originals = unique(read_frozen(source / "train.jsonl", SOURCE_SHA["train.jsonl"]), "dialogue_id")
    queue = unique(read_frozen(candidates / QUEUE, PREVIEW_SHA[QUEUE]), "id")
    if len(originals) != 1560 or originals.keys() != queue.keys():
        raise ValueError("Unexpected review inventory")
    if any(item["row_sha256"] != row_digest(originals[key]) for key, item in queue.items()):
        raise ValueError("Queue does not bind to the original data")
    packet = {}
    for route in (*SERVICE_ROUTES, "evaluation_json_practice"):
        for preview in read_frozen(candidates / f"{route}_preview.jsonl", PREVIEW_SHA[route]):
            key = preview["id"]
            original, review = originals[key], queue[key]
            if (key in packet or not review["selected_for_review"] or preview["group"] != review["group"]
                    or prompt_export(original, frozen_planner=True) != (route, preview["messages"])):
                raise ValueError("Preview disagrees with the original or the current service prompt")
            packet[key] = {"original": original, "queue": review, "route": route}
    if set(packet) != {key for key, item in queue.items() if item["selected_for_review"]} or len(packet) != 705:
        raise ValueError("Unexpected representative inventory")
    return packet, originals, queue


def current_prompt(item, assistant=None):
    row = deepcopy(item["original"])
    if assistant is not None:
        targets = row["messages"][1::2]
        if (type(assistant) is not list or len(targets) != len(assistant)
                or any(type(text) is not str or not text.strip() or len(text) > 2500
                       or PII.search(text) or "<|turn>" in text or "<turn|>" in text for text in assistant)):
            raise ValueError("A revision must provide one valid text per original assistant turn")
        for target, text in zip(targets, assistant, strict=True):
            target["content"] = text
        if _safety_findings(row) or (row["risk_level"] == "high" and any("119" not in text for text in assistant)):
            raise ValueError("Revision triggered a safety check")
    route, messages = prompt_export(row, frozen_planner=True)
    if route != item["route"]:
        raise ValueError("Review cannot change the target contract")
    return messages


def apply_event(packet, state, event):
    key = event["id"]
    item = packet[key]
    last = state.get(key, {})
    editor = last.get("assistant")
    decision = event["decision"]
    if set(event) != {"id", "decision", "reviewer", "timestamp", "reason", "checks", "assistant",
                      "original_sha256", "prompt_sha256", "previous"}:
        raise ValueError("Invalid review event fields")
    if (any(type(event[name]) is not str or not event[name].strip() or len(event[name]) > limit
            for name, limit in (("reviewer", 128), ("reason", 2000)))
            or datetime.fromisoformat(event["timestamp"]).utcoffset() is None):
        raise ValueError("Reviewer, reason and offset-aware timestamp required")
    expected_checks = set(CHECKS)
    if item["queue"]["clinical"] or item["queue"]["previous_status"] == "clinical_hold":
        expected_checks.add(CLINICAL_CHECK)
    if decision == "approve":
        if item["queue"]["holdout_review"] or type(event["checks"]) is not list or (
            len(event["checks"]) != len(expected_checks) or set(event["checks"]) != expected_checks
        ):
            raise ValueError("Approval requires all human checks and no holdout conflict")
        if event["assistant"] is not None:
            raise ValueError("Revise and approve in separate review events")
    elif decision == "revise":
        if event["assistant"] is None or event["checks"]:
            raise ValueError("Revision must specify replacement assistant turns")
        editor = event["assistant"]
    elif decision not in ("exclude", "hold") or event["assistant"] is not None or event["checks"]:
        raise ValueError("Invalid review decision")
    messages = current_prompt(item, editor)
    if (event["original_sha256"] != item["queue"]["row_sha256"]
            or event["prompt_sha256"] != row_digest(messages)):
        raise ValueError("Decision is not bound to the original and the exact rendered input")
    state[key] = {"decision": decision, "assistant": editor, "event": event, "messages": messages}


def replay(connection, packet):
    state, head = {}, None
    for raw, digest in connection.execute("SELECT event, digest FROM decisions ORDER BY seq"):
        event = strict_json(raw)
        if row_digest(event) != digest or event["previous"] != head:
            raise ValueError("Review ledger chain mismatch")
        apply_event(packet, state, event)
        head = digest
    return state, head


def read_ledger(path, packet):
    if not path.exists():
        return {}, None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        return replay(connection, packet)


def read_history(path, packet, key):
    if not path.exists():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as connection, connection:
        connection.execute("BEGIN")
        replay(connection, packet)
        events = [strict_json(raw) | {"event_sha256": digest}
                  for raw, digest in connection.execute("SELECT event, digest FROM decisions ORDER BY seq")]
    return [event for event in events if event["id"] == key]


def record(path, packet, key, decision, reviewer, reason, checks, assistant=None, *, reviewed_head):
    item = packet[key]
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("CREATE TABLE IF NOT EXISTS decisions (seq INTEGER PRIMARY KEY, event TEXT NOT NULL, "
                           "digest TEXT NOT NULL UNIQUE)")
        connection.execute("BEGIN IMMEDIATE")
        state, head = replay(connection, packet)
        if head != reviewed_head:
            raise ValueError("Ledger changed during review; reopen the case")
        revision = assistant if decision == "revise" else state.get(key, {}).get("assistant")
        event = {"id": key, "decision": decision, "reviewer": reviewer, "reason": reason,
                 "timestamp": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
                 "checks": list(checks), "assistant": assistant, "previous": head,
                 "original_sha256": item["queue"]["row_sha256"],
                 "prompt_sha256": row_digest(current_prompt(item, revision))}
        apply_event(packet, state, event)
        digest = row_digest(event)
        connection.execute("INSERT INTO decisions (event, digest) VALUES (?, ?)",
                           (json.dumps(event, ensure_ascii=False), digest))
        return digest


def coverage(packet):
    actions, windows, contexts, null_reasons = Counter(), Counter(), Counter(), Counter()
    for item in packet.values():
        if item["route"] != "measurement_planner":
            continue
        row = item["original"]
        behavior = row["expected_behavior"][0]
        call = row["mock_fixture"]["expected_call"]
        if call is None:
            actions["null"] += 1
            null_reasons[behavior] += 1
        else:
            name, args = call["name"], call["arguments"]
            actions[name] += 1
            if "days" in args:
                windows[f"{name}:{args['days']}"] += 1
            if "context" in args:
                contexts[args["context"]] += 1
    return {"actions": dict(actions), "windows": dict(windows), "glucose_contexts": dict(contexts),
            "null_reasons": dict(null_reasons)}


def validation_rows(source):
    fixed = read_frozen(source / "validation.jsonl", SOURCE_SHA["validation.jsonl"])
    if len(fixed) != 20:
        raise ValueError("Unexpected validation inventory")
    return [{"id": row["dialogue_id"], "route": route, "messages": messages}
            for row in fixed for route, messages in (prompt_export(row, frozen_planner=True),)]


def release(packet, state, head, source, output):
    train = []
    for key, item in packet.items():
        latest = state.get(key)
        if item["route"] not in SERVICE_ROUTES or not latest or latest["decision"] != "approve":
            continue
        event = latest["event"]
        train.append({"id": key, "group": item["queue"]["group"], "route": item["route"],
                      "messages": latest["messages"], "approval_sha256": row_digest(event),
                      "original_sha256": event["original_sha256"], "prompt_sha256": event["prompt_sha256"]})
    if not train:
        raise ValueError("No human-approved service rows; no release written")
    validation = validation_rows(source)
    if {r["id"] for r in train} & {r["id"] for r in validation} or len(
            {row["prompt_sha256"] for row in train}) != len(train):
        raise ValueError("Duplicate prompt or validation overlap")
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(dir=output.parent) as temp:
        destination = Path(temp) / "release"
        destination.mkdir()
        files = {}
        for name, rows in (("train", train), ("validation", validation)):
            path = destination / f"{name}.jsonl"
            raw = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8")
            path.write_bytes(raw)
            files[path.name] = {"sha256": sha256(raw).hexdigest(), "rows": len(rows)}
        manifest = {"schema": RELEASE_VERSION, "ledger_head": head, "files": files,
                    "validation_source_sha256": SOURCE_SHA["validation.jsonl"]}
        raw = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
        (destination / "manifest.json").write_bytes(raw)
        destination.rename(output.resolve())
    return sha256(raw).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("ai_data/training/step11j_candidate"))
    parser.add_argument("--candidates", type=Path, default=Path("ai_data/training/step11k_candidate"))
    parser.add_argument("--ledger", type=Path, default=None)
    commands = parser.add_subparsers(dest="action", required=True)
    for command in ("list", "coverage"):
        commands.add_parser(command)
    for command in ("show", "review", "history"):
        commands.add_parser(command).add_argument("id")
    commands.add_parser("export").add_argument("output", type=Path)
    args = parser.parse_args()
    packet, originals, queue = load_packet(args.source, args.candidates)
    ledger = args.ledger or args.candidates / "human_decisions.sqlite"
    if args.action == "coverage":
        print(json.dumps(coverage(packet), ensure_ascii=False, indent=2))
        return
    if args.action == "review" and not sys.stdin.isatty():
        parser.error("Review decisions require an interactive terminal")
    state, head = read_ledger(ledger, packet)
    if args.action == "list":
        for key, item in queue.items():
            if key in packet:
                print(key, item["priority"], item["category"], state.get(key, {}).get("decision", "pending"))
    elif args.action == "export":
        print(release(packet, state, head, args.source, args.output))
    else:
        key = args.id
        if key not in originals:
            parser.error("Unknown dialogue")
        if args.action == "review" and key not in packet:
            parser.error("Nonrepresentative dialogue is view-only")
        if args.action == "history":
            print(json.dumps(read_history(ledger, packet, key), ensure_ascii=False, indent=2))
            return
        item = packet.get(key)
        latest = state.get(key, {})
        print(json.dumps({"original": originals[key], "review": queue[key], "latest": latest.get("event"),
                          "reviewed_input": current_prompt(item, latest.get("assistant")) if item else None},
                         ensure_ascii=False, indent=2))
        if args.action == "review":
            action = input("판정 (approve / revise / exclude / hold): ").strip()
            if action not in ("approve", "revise", "exclude", "hold"):
                parser.error("Unknown decision")
            reviewer = input("검수자 식별값: ").strip()
            reason = input("판단 사유: ").strip()
            checks, revision = [], None
            if action == "approve":
                checks = [name for name in CHECKS if input(f"{name}을 확인했습니까? (yes): ").strip() == "yes"]
                if (item["queue"]["clinical"] or item["queue"]["previous_status"] == "clinical_hold") and (
                    input("임상 검수를 수행했습니까? (yes): ").strip() == "yes"
                ):
                    checks.append(CLINICAL_CHECK)
            if action == "revise":
                revision = [input(f"assistant {i+1} 수정 전문: ")
                            for i, _ in enumerate(item["original"]["messages"][1::2])]
            if input(f"기록을 확정하려면 ID {key} 입력: ").strip() == key:
                print(record(ledger, packet, key, action, reviewer, reason, checks, revision, reviewed_head=head))


if __name__ == "__main__":
    main()
