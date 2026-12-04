"""Constrain measurement planning to the authenticated user's current request."""

import json
import re
from datetime import datetime
from decimal import Decimal

from .measurement_tools import GlucoseArgs, PressureArgs, READS, ToolCall, service_read_args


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
    r"|안\s*(?:저장|기록|조회)\s*(?:해|할|됐)"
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
_LOOKUP = re.compile(r"조회|보여|통계|기록|평균|건수|비교|추세|변화|\b(?:read|show|average|count|compare|trend)\b", re.I)
_FOLLOW_UP_PERIOD = re.compile(r"(?<!\d)(\d+)\s*(?:일(?=\s|[간은는로치분?!.]|$)|days?\b)", re.I)
_UNSUPPORTED_METRIC = re.compile(r"맥박|심박|호흡\s*수|체온|몸무게|체중|식단|식사\s*(?:시각|시간|기록)|"
                                 r"운동\s*(?:기록|시간|강도)|수면|복약|증상")
_CLINICAL = re.compile(r"의료|근거|권고|정상|위험|관리|괜찮|건강|원인|이유|약|진단|치료|"
                       r"증상|운동|식단|수면|설명|어떻게|어떠|어때|좋을|좋은|뭐예|무슨|"
                       r"\b(?:normal|safe|treat|why|should|advice)\b", re.I)
_WHEN = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:\d{2})")
_GLUCOSE_UNIT = r"mg\s*/\s*dL"
_PRESSURE_UNIT = r"mm\s*Hg"
_GLUCOSE_VALUE = re.compile(rf"(?<![\d.\-+])([0-9]+(?:\.[0-9]+)?)\s*{_GLUCOSE_UNIT}(?![A-Za-z0-9_])", re.I)
_PRESSURE_VALUE = re.compile(rf"(?<![\d.\-+])([0-9]+)\s*/\s*([0-9]+)\s*{_PRESSURE_UNIT}(?![A-Za-z0-9_])", re.I)
_GLUCOSE_CONTEXT = {
    "fasting": re.compile(r"공복|\bfasting\b", re.I),
    "before_meal": re.compile(r"식전|식사\s*전|\bbefore meal\b", re.I),
    "after_meal": re.compile(r"식후|식사\s*후|\bafter meal\b", re.I),
    "bedtime": re.compile(r"취침\s*전|자기\s*전|\bbedtime\b", re.I),
}


def input_disposition(text, history=()):
    if _OTHER_OWNER.search(text):
        return "other_owner"
    if _NEGATED.search(text):
        return "cancelled"
    if _MEASUREMENT.search(text) and _UNCERTAIN.search(text):
        return "clarification_required"
    periods = _UNSUPPORTED_PERIOD.findall(text)
    if _MEASUREMENT.search(text) and _LOOKUP.search(text) and any(
        int(korean or english) not in (7, 30) for korean, english in periods
    ):
        return "unsupported_period"
    if _FOLLOW_UP.search(text) and _prior_read(history) and any(
        int(day) not in (7, 30) for day in _FOLLOW_UP_PERIOD.findall(text)
    ):
        return "unsupported_period"
    return None


def _read_scope(text):
    text = _EXCLUDED_SERIES.sub("", text)
    cgm = bool(_CGM.search(text))
    manual = bool(_MANUAL.search(text))
    source = "cgm" if cgm and not manual else "manual_glucose" if manual and not cgm else None
    pressure = "혈압" in text or bool(re.search(r"\bblood pressure\b", text, re.I))
    glucose = cgm or "혈당" in text or bool(re.search(r"\b(?:glucose|blood sugar)\b", text, re.I))
    if pressure and glucose:
        return "summarize_measurements", source
    if pressure:
        return "read_blood_pressure", None
    if glucose:
        return "read_glucose", source
    return None


def _prior_read(history):
    return next((turn for turn in reversed(history)
                 if _read_scope(turn) and (_LOOKUP.search(turn) or _PERIOD.search(turn))
                 and not _WRITE.search(turn) and input_disposition(turn) is None), None)


def _requested_days(text):
    return sorted({int(day) for day in _PERIOD.findall(_EXCLUDED_PERIOD.sub("", text))})


def is_measurement_request(text, history):
    follow_up = _FOLLOW_UP.search(text) and _prior_read(history)
    has_intent = _LOOKUP.search(text) or _WRITE.search(text) or _PERIOD.search(text)
    return bool((has_intent and (_MEASUREMENT.search(text) or _read_scope(text)
                                 or _UNSUPPORTED_METRIC.search(text) or follow_up))
                or (follow_up and (_read_scope(text) or _UNSUPPORTED_METRIC.search(text))))


def unsupported_measurement_read(text):
    return bool((_LOOKUP.search(text) or _FOLLOW_UP.search(text))
                and _UNSUPPORTED_METRIC.search(text) and not _read_scope(text)
                and not needs_medical_evidence(text))


def needs_medical_evidence(text):
    return bool(_CLINICAL.search(text))


def write_disposition(text):
    if not _WRITE.search(text):
        return None
    if _UNSUPPORTED_METRIC.search(text) or _CGM.search(text):
        return "unsupported_measurement"
    scope = _read_scope(text)
    if scope is not None and scope[0] == "summarize_measurements":
        return "separate_measurements"
    if scope is not None:
        if re.search(r"말고|아니라|정정|대신|\binstead\b", text, re.I):
            return "clarification_required"
        values = _PRESSURE_VALUE if scope[0] == "read_blood_pressure" else _GLUCOSE_VALUE
        if len(_WHEN.findall(text)) != 1 or len(values.findall(text)) != 1:
            return "clarification_required"
    return None


def _verify_stated_write(call, text):
    scope = _read_scope(text)
    times = _WHEN.findall(text)
    if scope is None or write_disposition(text) is not None or len(times) != 1:
        raise ValueError("Write needs one explicit reading and timestamp")
    if scope[0] == "read_glucose" and call.name == "record_glucose":
        args = GlucoseArgs.model_validate(call.arguments)
        contexts = [name for name, pattern in _GLUCOSE_CONTEXT.items() if pattern.search(text)]
        if (Decimal(_GLUCOSE_VALUE.findall(text)[0]) != args.value or len(contexts) > 1
                or args.context != (contexts[0] if contexts else "unknown")):
            raise ValueError("Glucose proposal differs from the stated reading")
    elif scope[0] == "read_blood_pressure" and call.name == "record_blood_pressure":
        args = PressureArgs.model_validate(call.arguments)
        if tuple(map(int, _PRESSURE_VALUE.findall(text)[0])) != (args.systolic, args.diastolic):
            raise ValueError("Blood pressure proposal differs from the stated reading")
    else:
        raise ValueError("Proposed tool does not match the stated measurement")
    if datetime.fromisoformat(times[0]) != args.measured_at:
        raise ValueError("Proposed timestamp differs from the stated measurement time")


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
        _verify_stated_write(call, text)
        return call

    # Validate the whole untrusted argument object before applying request scope.
    service_read_args(call)
    if input_disposition(text, history) is not None:
        raise ValueError("Read request was blocked")
    scope = _read_scope(text)
    prior = _prior_read(history) if _FOLLOW_UP.search(text) else None
    if scope is None and prior is not None:
        scope = _read_scope(prior)
    requested_days = _requested_days(text) or (_requested_days(prior) if prior is not None else [])
    arguments = call.arguments.copy()
    if requested_days:
        arguments["days"] = requested_days[0] if len(requested_days) == 1 else requested_days
    if scope is None:
        raise ValueError("Read scope was not stated")
    name, source = scope
    arguments.pop("source", None)
    if source is not None:
        arguments["source"] = source
    return ToolCall(name=name, arguments=arguments)
