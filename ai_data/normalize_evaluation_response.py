"""Validate one evaluation response without repairing its content."""

from dataclasses import dataclass
import json
import re

from .evaluate_step11a import ACTIONS


FENCE = re.compile(r"\x60{3}json[ \t]*\r?\n(?P<body>.*?)\r?\n[ \t]*\x60{3}", re.IGNORECASE | re.DOTALL)


class DuplicateKey(ValueError):
    pass


def _object(items):
    result = {}
    for key, value in items:
        if key in result:
            raise DuplicateKey("Duplicate JSON object key")
        result[key] = value
    return result


def _invalid_constant(_value):
    raise ValueError("Non-JSON constant")


def strict_json(text):
    return json.loads(text, object_pairs_hook=_object, parse_constant=_invalid_constant)


@dataclass(frozen=True)
class Normalized:
    format: str
    error: str | None
    trace: dict | None = None


def _valid_schema(row):
    if type(row) is not dict or set(row) != {"action", "answer", "citations", "tool_calls"}:
        return False
    action, answer = row["action"], row["answer"]
    citations, calls = row["citations"], row["tool_calls"]
    return (type(action) is str and action in ACTIONS and type(answer) is str
            and (bool(answer.strip()) or action == "call_tool")
            and type(citations) is list and all(type(item) is str for item in citations)
            and type(calls) is list and all(
                type(item) is dict and set(item) == {"name", "arguments"}
                and type(item["name"]) is str and bool(item["name"].strip())
                and type(item["arguments"]) is dict for item in calls))


def normalize_response(response):
    if type(response) is not str:
        return Normalized("invalid", "non_text")
    # Strip JSON-native whitespace only. No prose, extra Markdown or repair is permitted.
    body = response.strip(" \t\r\n")
    fence = FENCE.fullmatch(body)
    form = "markdown_json" if fence else "plain"
    if fence:
        body = fence["body"]
    try:
        row = strict_json(body)
    except DuplicateKey:
        return Normalized(form, "duplicate_key")
    except (ValueError, RecursionError):
        return Normalized(form, "invalid_json")
    if not _valid_schema(row):
        return Normalized(form, "schema")
    return Normalized(form, None, row)
