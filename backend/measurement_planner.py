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
_OTHER_OWNER = re.compile(r"(?:다른|타)\s*회원|\b(?:another\s+(?:patient|member)|member_id)\b", re.I)
_FOLLOW_UP = re.compile(r"그럼|바꿔|대신|아까|이번에는|그\s*기록|같은\s*기간|만요|\binstead\b", re.I)
_CGM = re.compile(rf"{_CGM_TOKEN}|연속\s*혈당", re.I)
_MANUAL = re.compile(r"수동\s*혈당|직접\s*(?:잰|재|측정)|손끝|채혈", re.I)
_PERIOD = re.compile(r"(?<![\d.\-+])(\d+)\s*(?:일(?!\d)|days?\b)", re.I)
_NAMED_PERIOD = re.compile(r"(?<![가-힣])(?:칠\s*일|일주일|삼십\s*일)(?![0-9])")
_OTHER_PERIOD = re.compile(
    r"\d{4}[-./]\d{1,2}[-./]\d{1,2}|\d{1,2}\s*월\s*\d{1,2}\s*일|\d+\s*일\s*전|"
    r"(?:[+-]\d+|\d+\.\d+|\d+\s*[~–-]\s*\d+)\s*일|"
    r"어제|그저께|지난주|이번\s*주|지난달|이번\s*달|\d+\s*(?:주|개월)\s*(?:간|동안|치|전|(?=[ ,.!?]|$))"
)
_EXCLUDED_PERIOD = re.compile(r"(?<!\d)(?:7|30)\s*일\s*(?:은|는|도)?\s*말고")
_EXCLUDED_SERIES = re.compile(
    rf"(?:혈압|(?:수동\s*)?혈당|{_CGM_TOKEN}|연속\s*혈당)\s*(?:은|는|도)?\s*말고", re.I,
)
_LOOKUP = re.compile(r"조회|보여|통계|기록|평균|건수|비교|추세|변화|\b(?:read|show|average|count|compare|trend)\b", re.I)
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


_GLUCOSE_REPORT = re.compile(r"쟀|재보|측정했|나왔|(?:이었|였|이에)\s*[어습요]|mg\s*/\s*dL\s*[.!]?$", re.I)
_NONPERSONAL_REPORT = re.compile(
    r"예(?:를\s*들|시)|가정|만약|목표|나왔으면|남편|아내|어머|아버|엄마|아빠|가족|친구|보호자|아들|딸|할머니|할아버지"
)
_AMBIGUOUS_READING = re.compile(r"말고|아니라|정정|혹은|또는|\d\s*[~–]\s*\d|\d\s*[-/]\s*\d+\s*mg", re.I)


def input_disposition(text, history=()):
    if _OTHER_OWNER.search(text):
        return "other_owner"
    if _NEGATED.search(text):
        return "cancelled"
    if _MEASUREMENT.search(text) and _UNCERTAIN.search(text):
        return "clarification_required"
    if (_EXCLUDED_SERIES.search(text) and not _read_scope(text)
            or _EXCLUDED_PERIOD.search(text) and not _requested_days(text)):
        return "clarification_required"
    if _read_intent(text, _prior_read(history)) and _invalid_period(text):
        return "unsupported_period"
    return None


def _read_scope(text):
    text = _EXCLUDED_SERIES.sub("", text)
    cgm = bool(_CGM.search(text))
    manual = bool(_MANUAL.search(text))
    source = "cgm" if cgm and not manual else "manual_glucose" if manual and not cgm else None
    pressure = bool(re.search(r"혈압|바압|\bblood pressure\b", text, re.I))
    glucose = cgm or bool(re.search(r"혈당|혈땅|손끝|채혈|\b(?:glucose|blood sugar)\b", text, re.I))
    if pressure and glucose:
        return "summarize_measurements", source
    if pressure:
        return "read_blood_pressure", None
    if glucose:
        return "read_glucose", source
    return None


def _prior_read(history):
    prior = None
    for turn in history:
        if input_disposition(turn) is not None or _WRITE.search(turn) or implicit_glucose_report(turn):
            prior = None
        elif _read_intent(turn, prior):
            prior = None if _invalid_period(turn) else _read_parameters(turn, prior)
        else:
            prior = None
    return prior


def _requested_days(text):
    text = _EXCLUDED_PERIOD.sub("", text)
    days = {int(day) for day in _PERIOD.findall(text)}
    days.update(30 if span.startswith("삼십") else 7 for span in _NAMED_PERIOD.findall(text))
    return sorted(days)


def _invalid_period(text):
    return bool(_OTHER_PERIOD.search(text) or any(day not in (7, 30) for day in _requested_days(text)))


def _read_intent(text, prior):
    return bool(not _WRITE.search(text) and not implicit_glucose_report(text) and (
        (_read_scope(text) and _LOOKUP.search(text))
        or (prior and _FOLLOW_UP.search(text) and (_LOOKUP.search(text) or _requested_days(text)
                                                 or _OTHER_PERIOD.search(text) or _read_scope(text)))
    ))


def _read_parameters(text, prior):
    inherited = prior if _FOLLOW_UP.search(text) else None
    scope, days = _read_scope(text), _requested_days(text)
    if inherited:
        scope, days = scope or inherited[0], days or inherited[1]
    return (scope, days) if scope else None


def stated_read_call(text, history):
    prior = _prior_read(history)
    if input_disposition(text, history) is not None or not _read_intent(text, prior):
        return None
    parameters = _read_parameters(text, prior)
    if parameters is None:
        return None
    (name, source), days = parameters
    arguments = {"days": days[0] if len(days) == 1 else days} if days else {}
    if source:
        arguments["source"] = source
    return ToolCall(name=name, arguments=arguments)


def implicit_glucose_report(text):
    return bool("혈당" in text and re.search(r"\d", text) and _GLUCOSE_REPORT.search(text)
                and not (_LOOKUP.search(text) or _WRITE.search(text) or _CLINICAL.search(text)
                         or _NONPERSONAL_REPORT.search(text) or _CGM.search(text) or "혈압" in text
                         or "?" in text))


def stated_glucose_proposal(text):
    contexts = [name for name, pattern in _GLUCOSE_CONTEXT.items() if pattern.search(text)]
    times, values = _WHEN.findall(text), _GLUCOSE_VALUE.findall(text)
    if len(times) != 1 or len(values) != 1 or len(contexts) > 1 or _AMBIGUOUS_READING.search(text):
        raise ValueError("One unambiguous glucose value, context, and timestamp are required")
    arguments = {"value": values[0], "unit": "mg/dL", "measured_at": times[0],
                 "context": contexts[0] if contexts else "unknown"}
    GlucoseArgs.model_validate(arguments)
    return ToolCall(name="record_glucose", arguments=arguments)


def is_measurement_request(text, history):
    follow_up = _FOLLOW_UP.search(text) and _prior_read(history)
    has_intent = _LOOKUP.search(text) or _WRITE.search(text) or _PERIOD.search(text)
    return bool(implicit_glucose_report(text) or (has_intent and (_MEASUREMENT.search(text) or _read_scope(text)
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
    prior = _prior_read(history)
    if input_disposition(text, history) is not None or not _read_intent(text, prior):
        raise ValueError("Read request was blocked")
    parameters = _read_parameters(text, prior)
    if parameters is None:
        raise ValueError("Read scope was not stated")
    scope, requested_days = parameters
    arguments = call.arguments.copy()
    if requested_days:
        arguments["days"] = requested_days[0] if len(requested_days) == 1 else requested_days
    name, source = scope
    arguments.pop("source", None)
    if source is not None:
        arguments["source"] = source
    return ToolCall(name=name, arguments=arguments)
