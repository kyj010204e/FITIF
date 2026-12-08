"""Validate model-proposed measurement calls and separately confirmed writes."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hmac
import json
import re
from typing import Annotated, Literal
from uuid import UUID

from fastapi import HTTPException
import jwt
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator

from .health_records import Series, confirm_record
from .measurement_summary import load_summary
from .routers.auth import get_jwt_secret


READS = {
    "read_glucose": ("manual_glucose", "cgm"),
    "read_blood_pressure": ("blood_pressure",),
    "summarize_measurements": ("manual_glucose", "cgm", "blood_pressure"),
}
WRITES = {"record_glucose": Series.GLUCOSE, "record_blood_pressure": Series.PRESSURE}
AUDIENCE = "fitif-measurement-confirmation"
EXPLICIT_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?(?:Z|[+-][0-9]{2}:[0-9]{2})"
)


class StrictObject(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ToolCall(StrictObject):
    name: Literal["read_glucose", "read_blood_pressure", "summarize_measurements",
                  "record_glucose", "record_blood_pressure"]
    arguments: dict


class ReadArgs(StrictObject):
    days: Annotated[int, Field(strict=True)] | None = None

    @model_validator(mode="after")
    def validate_days(self):
        if self.days not in (None, 7, 30):
            raise ValueError("invalid window")
        return self


class ServiceReadArgs(StrictObject):
    days: Annotated[int, Field(strict=True)] | list[Annotated[int, Field(strict=True)]] | None = None
    source: Literal["manual_glucose", "cgm"] | None = None

    @model_validator(mode="after")
    def validate_days(self):
        if self.days is None or self.days in (7, 30, [7, 30], [30, 7]):
            return self
        raise ValueError("invalid window")


def service_read_args(call):
    args = ServiceReadArgs.model_validate(call.arguments)
    if "source" in args.model_fields_set and call.name not in ("read_glucose", "summarize_measurements"):
        raise ValueError("source filter is only supported for glucose")
    return args


class WriteArgs(StrictObject):
    measured_at: AwareDatetime

    @model_validator(mode="before")
    @classmethod
    def require_timestamp_string(cls, data):
        if not isinstance(data, dict) or type(data.get("measured_at")) is not str:
            raise ValueError("explicit timestamp required")
        timestamp = data["measured_at"]
        if not EXPLICIT_TIMESTAMP.fullmatch(timestamp) or datetime.fromisoformat(timestamp).utcoffset() is None:
            raise ValueError("ISO datetime with explicit offset required")
        return data


class GlucoseArgs(WriteArgs):
    value: Annotated[Decimal, Field(gt=0, le=1000, max_digits=6, decimal_places=1, allow_inf_nan=False)]
    unit: Literal["mg/dL"]
    context: Literal["fasting", "before_meal", "after_meal", "bedtime", "other", "unknown"]


class PressureArgs(WriteArgs):
    systolic: Annotated[int, Field(strict=True, gt=0, le=500)]
    diastolic: Annotated[int, Field(strict=True, gt=0, le=500)]
    unit: Literal["mmHg"]

    @model_validator(mode="after")
    def validate_pair(self):
        if self.diastolic >= self.systolic:
            raise ValueError("invalid pressure pair")
        return self


class Confirmation(StrictObject):
    confirmed: Literal[True]
    token: Annotated[str, Field(min_length=1, max_length=2048)]
    proposal: ToolCall

    @model_validator(mode="before")
    @classmethod
    def require_boolean(cls, data):
        if not isinstance(data, dict) or data.get("confirmed") is not True:
            raise ValueError("explicit confirmation required")
        return data


def _write_values(call, now):
    if call.name not in WRITES:
        raise HTTPException(422, "저장 제안만 확인할 수 있습니다.")
    try:
        if call.name == "record_glucose":
            args = GlucoseArgs.model_validate(call.arguments)
            values = {"glucose_mg_dl": args.value, "measurement_context": args.context,
                      "measurement_method": "unknown", "input_method": "manual"}
        else:
            args = PressureArgs.model_validate(call.arguments)
            values = {"systolic_mm_hg": args.systolic, "diastolic_mm_hg": args.diastolic}
    except ValidationError:
        raise HTTPException(422, "측정값·단위·시각을 확인해 주세요.") from None
    if args.measured_at > now or args.measured_at.year < 1900:
        raise HTTPException(422, "측정 시각을 확인해 주세요.")
    return values | {"measured_at": args.measured_at.astimezone(timezone.utc), "note": None}


def _digest(call):
    serial = json.dumps(call.model_dump(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hmac.digest(_signing_key(), b"proposal:" + serial.encode(), "sha256").hex()


def _signing_key():
    return hmac.digest(get_jwt_secret().encode(), b"fitif-measurement-confirmation-v1", "sha256")


def execute_tool(member_id, call, *, now=None):
    now = now or datetime.now(timezone.utc)
    if call.name in READS:
        try:
            args = service_read_args(call)
        except ValueError:
            raise HTTPException(422, "조회 기간을 확인해 주세요.") from None
        days = (args.days,) if isinstance(args.days, int) else (7, 30)
        sources = READS[call.name]
        if args.source:
            sources = tuple(source for source in sources if source in (args.source, "blood_pressure"))
        return {"name": call.name, "status": "ok", "data": load_summary(
            member_id, sources=sources, days=days, now=now)}
    values = _write_values(call, now)
    canonical = {key: str(value.normalize()) if isinstance(value, Decimal) else str(value)
                 for key, value in values.items()}
    record_key = json.dumps([member_id, call.name, canonical], sort_keys=True).encode()
    confirmation_id = UUID(bytes=hmac.digest(_signing_key(), b"receipt:" + record_key, "sha256")[:16])
    expires_at = (now + timedelta(minutes=5)).replace(microsecond=0)
    token = jwt.encode({"sub": str(member_id), "aud": AUDIENCE, "exp": expires_at,
                        "jti": str(confirmation_id), "digest": _digest(call)}, _signing_key(), algorithm="HS256")
    return {"name": call.name, "status": "confirmation_required", "proposal": call.model_dump(),
            "token": token, "expires_at": expires_at}


def save_confirmed(member_id, confirmation):
    try:
        claims = jwt.decode(confirmation.token, _signing_key(), algorithms=["HS256"], audience=AUDIENCE,
                            options={"require": ["sub", "aud", "exp", "jti", "digest"]})
        confirmation_id = str(UUID(claims["jti"]))
        if claims["sub"] != str(member_id) or not hmac.compare_digest(claims["digest"], _digest(confirmation.proposal)):
            raise ValueError("owner or proposal mismatch")
    except (jwt.PyJWTError, ValueError, TypeError):
        raise HTTPException(403, "유효한 본인 저장 확인이 필요합니다.") from None
    call = confirmation.proposal
    values = _write_values(call, datetime.now(timezone.utc))
    return confirm_record(WRITES[call.name], member_id, values, confirmation_id)


def minimized_context(results):
    """Model context is restricted to selected, descriptive aggregate fields."""
    output = {}
    for result in results:
        if result["name"] not in READS or result["status"] != "ok":
            continue
        for name, series in result["data"]["series"].items():
            output[name] = {"unit": series["unit"], "status": series["status"], "windows": {
                days: {key: {field: stats[field] for field in ("count", "missing", "average", "trend")}
                       for key, stats in window["fields"].items()}
                for days, window in series["windows"].items()
            }}
    return output
