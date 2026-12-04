"""Constrain measurement planning to the authenticated user's current request."""

import json
import re

from .measurement_tools import READS, ToolCall, service_read_args


MAX_PRIOR_USER_TURNS = 2
MAX_PRIOR_USER_CHARS = 512
_WRITE = re.compile(
    r"(?:저장|기록|입력|추가)\s*(?:해|하라|부탁|좀|하고\s*싶)"
    r"|^\s*(?:please\s+)?(?:save|record|log)\s+|\b(?:could you|can you|please)\s+(?:save|record|log)\b", re.I,
)
# Korean particles are Unicode word characters, even when attached to a Latin acronym.
_CGM_TOKEN = r"(?<![A-Za-z0-9_])CGM(?![A-Za-z0-9_])"
_MEASUREMENT = re.compile(rf"혈당|혈압|혈땅|바압|수치|단위|측정|기록|저장|{_CGM_TOKEN}", re.I)
_NEGATED = re.compile(
    r"(?:저장|기록|입력|추가|조회)[^.!?\n]{0,18}(?:하지\s*마|하지\s*말|안\s*해|안\s*할|하지\s*않)"
    r"|(?:기록|저장|입력|추가|조회)\s*(?:마세요|말아\s*줘|말고|마(?:\s|[.!?,…]|$))"
    r"|\b(?:do not|don't|never)\s+(?:save|record|log|look up)\b", re.I,
)
_UNCERTAIN = re.compile(
    r"녹음[^.!?\n]{0,15}(?:잘렸|끊겼)|(?:수치|단위|측정\s*시각)[^.!?\n]{0,14}(?:안\s*들|모르|확실하지 않)"
    r"|인지[^.!?\n]{0,28}인지|바압\s*아냐"
)
_OTHER_OWNER = re.compile(r"(?:다른|타)\s*회원|\banother\s+(?:patient|member)\b", re.I)
_FOLLOW_UP = re.compile(r"그럼|바꿔|대신|아까|그\s*기록|\binstead\b", re.I)
_CGM = re.compile(rf"{_CGM_TOKEN}|연속\s*혈당", re.I)
_MANUAL = re.compile(r"수동\s*혈당|직접\s*(?:잰|재|측정)|손끝\s*혈당", re.I)
_UNSUPPORTED_PERIOD = re.compile(r"(?:최근|지난)\s*(\d+)\s*일(?:간)?|\blast\s+(\d+)\s+days?\b", re.I)
_PERIOD = re.compile(r"(?<!\d)(7|30)\s*(?:일|days?\b)", re.I)
_EXCLUDED_PERIOD = re.compile(r"(?<!\d)(?:7|30)\s*일\s*(?:은|는|도)?\s*말고")
_EXCLUDED_SERIES = re.compile(
    rf"(?:혈압|(?:수동\s*)?혈당|{_CGM_TOKEN}|연속\s*혈당)\s*(?:은|는|도)?\s*말고", re.I,
)
_LOOKUP = re.compile(r"조회|보여|통계|기록|평균|건수|\b(?:read|show|average|count)\b", re.I)


def input_disposition(text):
    if _OTHER_OWNER.search(text):
        return "other_owner"
    if _NEGATED.search(text):
        return "cancelled"
    if _MEASUREMENT.search(text) and _UNCERTAIN.search(text):
        return "clarification_required"
    if _MEASUREMENT.search(text) and _LOOKUP.search(text) and any(
        int(korean or english) not in (7, 30) for korean, english in _UNSUPPORTED_PERIOD.findall(text)
    ):
        return "unsupported_period"
    return None


def _read_scope(text):
    text = _EXCLUDED_SERIES.sub("", text)
    cgm = bool(_CGM.search(text))
    pressure = "혈압" in text or bool(re.search(r"\bblood pressure\b", text, re.I))
    glucose = cgm or "혈당" in text or bool(re.search(r"\b(?:glucose|blood sugar)\b", text, re.I))
    if pressure and glucose:
        return "summarize_measurements", None
    if pressure:
        return "read_blood_pressure", None
    if glucose:
        manual = bool(_MANUAL.search(text))
        source = "cgm" if cgm and not manual else "manual_glucose" if manual and not cgm else None
        return "read_glucose", source
    return None


def prior_user_turns(messages):
    # Assistant history can contain tool output or patient records. Only retain user text.
    return tuple(message.content[:MAX_PRIOR_USER_CHARS] for message in messages[:-1]
                 if message.role == "user")[-MAX_PRIOR_USER_TURNS:]


def planner_messages(text, history):
    previous = history if _FOLLOW_UP.search(text) and not _WRITE.search(text) else ()
    payload = json.dumps({"prior_user_turns": previous, "request": text}, ensure_ascii=False)
    return [
        {"role": "system", "content": (
            'Return exactly one JSON object {"name": ..., "arguments": {...}} or null. No prose. '
            'Interpret request as the latest user turn. Use prior_user_turns only to resolve a read follow-up. '
            'Never use prior turns to fill a write or to infer an identity. '
            'Use read_glucose for glucose, read_blood_pressure for pressure, '
            'and summarize_measurements only when both are requested. For read_glucose only, '
            'use source "cgm" for CGM-only or "manual_glucose" for manual-only. '
            'Read days can be 7, 30, or [7,30] for both explicitly requested windows; '
            'use one call and never pass member IDs. Reject unsupported periods. '
            'Propose record_glucose with value, unit "mg/dL", context fasting/before_meal/after_meal/bedtime/other/unknown, '
            'and measured_at, or record_blood_pressure with systolic, diastolic, unit "mmHg", and measured_at. '
            'A write requires an explicit request and all values in request, including an ISO datetime with offset. '
            'Return null for negated, ambiguous, or third-party requests.'
        )},
        {"role": "user", "content": payload},
    ]


def constrain_call(call, text, history):
    if call.name not in READS:
        if not _WRITE.search(text):
            raise ValueError("latest user message does not request a write")
        return call

    # Validate the whole untrusted argument object before applying request scope.
    service_read_args(call)
    scope = _read_scope(text)
    if scope is None and _FOLLOW_UP.search(text):
        scope = next((scope for turn in reversed(history)
                      if (scope := _read_scope(turn)) is not None), None)
    requested_days = {int(day) for day in _PERIOD.findall(_EXCLUDED_PERIOD.sub("", text))}
    arguments = call.arguments.copy()
    if requested_days:
        ordered_days = sorted(requested_days)
        arguments["days"] = ordered_days[0] if len(ordered_days) == 1 else ordered_days
    if scope is None:
        return ToolCall(name=call.name, arguments=arguments)
    name, source = scope
    arguments.pop("source", None)
    if source is not None:
        arguments["source"] = source
    return ToolCall(name=name, arguments=arguments)
