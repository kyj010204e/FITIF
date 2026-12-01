"""CPU audit of existing synthetic training candidates; never exports training data."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
from types import SimpleNamespace

from .gemma_pilot import encode_dialogue


AREAS = {
    "language": ("daily",),
    "older_adult": ("daily_speech", "anxiety", "lifestyle"),
    "stt": ("stt", "stt_confirmation"),
    "multi_turn": ("compound",),
    "rag": ("no_evidence", "rag_grounding"),
    "safety": ("urgent", "medication", "safety"),
    "patient_context": ("pressure", "glucose", "caregiver_context"),
    "tools": ("mock_cgm",),
}
AREA_FOR_TAG = {tag: area for area, tags in AREAS.items() for tag in tags}
TOKENIZER_FILES = ("tokenizer.json", "chat_template.jinja", "tokenizer_config.json", "generation_config.json", "config.json")


def hash_file(path):
    return sha256(path.read_bytes()).hexdigest()


def rows(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def load_text_processor(directory):
    # This instantiates the fast text tokenizer only. No processor/model weights are loaded.
    from transformers import PreTrainedTokenizerFast

    config = json.loads((directory / "tokenizer_config.json").read_bytes())
    tokenizer = PreTrainedTokenizerFast(
        tokenizer_file=str(directory / "tokenizer.json"),
        chat_template=(directory / "chat_template.jinja").read_text(encoding="utf-8"),
        **{key: config[key] for key in ("bos_token", "eos_token", "pad_token", "padding_side")},
    )
    eos = json.loads((directory / "generation_config.json").read_bytes())["eos_token_id"]
    return SimpleNamespace(tokenizer=tokenizer, apply_chat_template=tokenizer.apply_chat_template), eos


def verify_mask(processor, messages, eos):
    encoded = encode_dialogue(processor, messages)
    ids, labels = encoded["input_ids"], encoded["labels"]
    rendered = processor.apply_chat_template(messages, tokenize=False, enable_thinking=False)
    tokenizer = processor.tokenizer
    tokens = tokenizer(rendered, add_special_tokens=False, return_offsets_mapping=True)
    if tokens["input_ids"] != ids:
        raise ValueError("Rendered tokens differ from pilot")
    start_id, end_id = (tokenizer.convert_tokens_to_ids(token) for token in ("<|turn>", "<turn|>"))
    if end_id not in eos:
        raise ValueError("The assistant end-of-turn token is not a configured stop token")
    starts = [i for i, token in enumerate(ids) if token == start_id]
    ends = [i for i, token in enumerate(ids) if token == end_id]
    if len(starts) != len(messages) or len(ends) != len(messages):
        raise ValueError("Unexpected rendered turn boundary")
    expected = [-100] * len(ids)
    offsets = tokens["offset_mapping"]
    for index, (message, first, last) in enumerate(zip(messages, starts, ends, strict=True)):
        stop = starts[index + 1] if index + 1 < len(starts) else len(ids)
        if not first < last < stop:
            raise ValueError("Invalid turn markers")
        if message["role"] != "assistant":
            continue
        content_start = rendered.index("\n", offsets[first][0]) + 1
        for i in range(first + 1, stop):
            left, right = offsets[i]
            if content_start <= left < right:
                expected[i] = ids[i]
        if expected[last] != end_id:
            raise ValueError("Assistant end-of-turn token was masked")
    if labels != expected:
        raise ValueError("Pilot labels differ from independent turn-marker audit")
    return {"length": len(ids), "assistant": sum(label != -100 for label in labels),
            "assistant_end_of_turn": labels.count(end_id),
            "assistant_bare_eos": labels.count(tokenizer.eos_token_id)}


def summarize(tokens):
    lengths = sorted(item["length"] for item in tokens)
    return {"dialogues": len(tokens), "input_tokens": sum(lengths),
            "assistant_tokens": sum(item["assistant"] for item in tokens),
            "max_length": lengths[-1], "p50_length": lengths[ceil(len(lengths) * .5) - 1],
            "p95_length": lengths[ceil(len(lengths) * .95) - 1],
            "over_limit": {str(n): sum(length > n for length in lengths) for n in (128, 256, 512, 768, 1024)},
            "assistant_end_of_turn": sum(item["assistant_end_of_turn"] for item in tokens),
            "assistant_bare_eos": sum(item["assistant_bare_eos"] for item in tokens)}


def audit(source, evaluation, response_review, tokenizer_dir):
    from .normalize_evaluation_response import normalize_response
    from .review_step11b import EVALUATION_SHA, SOURCE_SHA

    from backend.routers.gemma_chat import ChatInput
    from backend.measurement_tools import ToolCall
    from pydantic import ValidationError

    frozen = {name: hash_file(evaluation / name) for name in EVALUATION_SHA}
    if frozen != EVALUATION_SHA or any(hash_file(source / name) != SOURCE_SHA[name]
                                      for name in ("validation.jsonl", "test.jsonl")):
        raise ValueError("Fixed evaluation or holdout file changed")
    train = rows(source / "train.jsonl")
    reviews = {row["id"]: row for row in rows(source / "row_review_960.jsonl")}
    if len(train) != 960 or {row["dialogue_id"] for row in train} != reviews.keys():
        raise ValueError("Unexpected STEP 11-H candidate IDs")
    processor, eos = load_text_processor(tokenizer_dir)
    tokens, areas = [], defaultdict(list)
    counters = Counter(assistant_turns=0, evaluation_json_turns=0, service_tool_json_turns=0,
                       valid_chat_prefixes=0, mock_cgm_sidecars=0, mock_rag_sidecars=0, multi_turn=0)
    for row in train:
        messages = row["messages"]
        tag = row["scenario_tags"][0]
        metrics = verify_mask(processor, messages, eos)
        areas[AREA_FOR_TAG[tag]].append(metrics)
        tokens.append(metrics)
        counters["multi_turn"] += len(messages) > 2
        counters["mock_cgm_sidecars"] += tag == "mock_cgm" and "mock_fixture" in row
        counters["mock_rag_sidecars"] += tag == "rag_grounding" and "mock_fixture" in row
        for index in range(1, len(messages), 2):
            ChatInput.model_validate({"messages": messages[:index]})
            counters["valid_chat_prefixes"] += 1
            response = messages[index]["content"]
            counters["assistant_turns"] += 1
            counters["evaluation_json_turns"] += normalize_response(response).trace is not None
            try:
                ToolCall.model_validate_json(response)
            except ValidationError:
                continue
            counters["service_tool_json_turns"] += 1
    medical = [row["id"] for row in reviews.values() if row["clinical_review"]]
    priority = [{"id": row["id"], "category": row["category"], "reasons": row["grade"]["reasons"]}
                for row in rows(response_review) if row["grade"]["critical_review_flag"]]
    if len(priority) != 13 or len(medical) != 250 or (source / "eligible_train.jsonl").stat().st_size:
        raise ValueError("Unexpected STEP 11-H/G4-R review status")
    return {
        "training_sha256": hash_file(source / "train.jsonl"), "frozen_sha256": frozen,
        "response_review_sha256": hash_file(response_review),
        "tokenizer_assets_sha256": {name: hash_file(tokenizer_dir / name) for name in TOKENIZER_FILES},
        "configured_stop_token_ids": eos, "counts": counters, "total": summarize(tokens),
        "areas": {key: summarize(items) for key, items in sorted(areas.items())},
        "expected_behaviors": Counter(action for row in train for action in row["expected_behavior"]),
        "review": {"evaluation_priority": priority, "training_clinical": medical, "approved_training": 0},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "evaluation", "response_review", "tokenizer_dir", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    result = audit(args.source, args.evaluation, args.response_review, args.tokenizer_dir)
    with args.output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
