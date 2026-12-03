"""Standalone loader for a locally reviewed service training release."""

from hashlib import sha256
import json
import re

from .normalize_evaluation_response import strict_json


RELEASE_VERSION = "fitif-step12-service-v1"
SERVICE_ROUTES = ("measurement_planner", "chat_rehearsal")
VALIDATION_SHA = "370eeda0ad6e8bb0ed08ba04e99ca80a2e9797274586c5cb46099dfc64da9cf6"
HEX = re.compile(r"[0-9a-f]{64}")


def digest(value):
    return type(value) is str and HEX.fullmatch(value) is not None


def load_release(directory, expected_manifest):
    raw_manifest = (directory / "manifest.json").read_bytes()
    if not digest(expected_manifest) or sha256(raw_manifest).hexdigest() != expected_manifest:
        raise ValueError("Release manifest differs from the operator-approved SHA-256")
    manifest = strict_json(raw_manifest.decode("utf-8"))
    if (manifest["schema"] != RELEASE_VERSION or not digest(manifest["ledger_head"])
            or manifest["validation_source_sha256"] != VALIDATION_SHA
            or set(manifest["files"]) != {"train.jsonl", "validation.jsonl"}):
        raise ValueError("Invalid release manifest")
    splits = {}
    for split in ("train", "validation"):
        name = f"{split}.jsonl"
        data = (directory / name).read_bytes()
        descriptor = manifest["files"][name]
        if sha256(data).hexdigest() != descriptor["sha256"]:
            raise ValueError(f"Release file changed: {name}")
        rows = [strict_json(line) for line in data.decode("utf-8").splitlines()]
        if not rows or type(descriptor["rows"]) is not int or descriptor["rows"] != len(rows):
            raise ValueError("Empty split or incorrect row count")
        for row in rows:
            fields = {"id", "route", "messages"}
            if split == "train":
                fields |= {"group", "approval_sha256", "original_sha256", "prompt_sha256"}
            if set(row) != fields or row["route"] not in SERVICE_ROUTES:
                raise ValueError("Unexpected row or non-service route")
            turns = row["messages"]
            if (type(turns) is not list or len(turns) < 3 or any(
                    type(message) is not dict or set(message) != {"role", "content"}
                    or type(message["content"]) is not str or not message["content"].strip()
                    for message in turns) or turns[0]["role"] != "system"):
                raise ValueError("Missing service prompt")
            for field in ("id", "group") if split == "train" else ("id",):
                if type(row[field]) is not str or not row[field]:
                    raise ValueError("Invalid dialogue or group ID")
            if split == "train" and (not all(digest(row[field]) for field in (
                "approval_sha256", "original_sha256", "prompt_sha256"
            )) or sha256(json.dumps(turns, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
                    != row["prompt_sha256"]):
                raise ValueError("Missing review provenance or changed prompt")
        if len({row["id"] for row in rows}) != len(rows):
            raise ValueError("Duplicate release ID")
        splits[split] = rows
    train, validation = splits["train"], splits["validation"]
    if (len(validation) != 20 or {r["id"] for r in train} & {r["id"] for r in validation}
            or len({row["group"] for row in train}) != len(train)
            or len({row["prompt_sha256"] for row in train}) != len(train)):
        raise ValueError("Fixed validation or unique training-group check failed")
    return splits, manifest
