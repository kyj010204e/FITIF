"""Authenticated manual glucose, blood pressure and measurement history APIs."""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from .auth import get_current_member, owned_member_id
from ..health_records import Series, create_record, list_records, record_by_id
from ..measurement_summary import load_summary
from ..patient_context import load_measurement_history


def no_store(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(tags=["Health measurements"], dependencies=[Depends(no_store)])
Member = Annotated[dict, Depends(get_current_member)]
ReadingID = Annotated[int, Path(gt=0, le=2**63 - 1)]
Limit = Annotated[int, Query(ge=1, le=500)]
MemberID = Annotated[int | None, Query(gt=0)]


class Measurement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    member_id: Annotated[int | None, Field(gt=0, strict=True)] = None
    measured_at: AwareDatetime
    note: str | None = Field(default=None, max_length=500)


class Glucose(Measurement):
    glucose_mg_dl: Decimal = Field(gt=0, le=1000, max_digits=6, decimal_places=1, allow_inf_nan=False)
    measurement_context: Literal["fasting", "before_meal", "after_meal", "bedtime", "other", "unknown"] = "unknown"
    measurement_method: Literal["fingerstick", "other", "unknown"] = "unknown"


class GlucoseCreate(Glucose):
    measured_at: AwareDatetime | None = None
    input_method: Literal["manual", "voice"] = "manual"


class Pressure(Measurement):
    systolic_mm_hg: int = Field(gt=0, le=500, strict=True)
    diastolic_mm_hg: int = Field(gt=0, le=500, strict=True)

    @model_validator(mode="after")
    def validate_pair(self):
        if self.diastolic_mm_hg >= self.systolic_mm_hg:
            raise ValueError("이완기 혈압은 수축기 혈압보다 낮아야 합니다.")
        return self


def _list(series, member, member_id, limit, before, *, start=None):
    owner = owned_member_id(member, member_id)
    if start is not None and before is not None and start >= before:
        raise HTTPException(422, "시작 시각은 종료 시각보다 빨라야 합니다.")
    readings = list_records(series, owner, limit, start=start, before=before)
    return {"member_id": owner, "count": len(readings), "readings": readings}


def _save(series, member, body, reading_id=None):
    owner = owned_member_id(member, body.member_id)
    values = body.model_dump(exclude={"member_id"})
    if reading_id is None:
        if values["measured_at"] is None:
            values["measured_at"] = datetime.now(timezone.utc)
        return {"member_id": owner, **create_record(series, owner, values)}
    if series is Series.GLUCOSE and values["measured_at"] > datetime.now(timezone.utc):
        raise HTTPException(422, "미래 시각은 입력할 수 없습니다.")
    return {"member_id": owner, **record_by_id(series, owner, reading_id, updates=values)}


@router.get("/api/glucose/readings")
def glucose_list(member: Member, member_id: MemberID = None, limit: Limit = 100,
                 start_at: AwareDatetime | None = None, end_at: AwareDatetime | None = None):
    return {"source": "manual_glucose", "start_at": start_at, "end_at": end_at, "limit": limit,
            **_list(Series.GLUCOSE, member, member_id, limit, end_at, start=start_at)}


@router.post("/api/glucose/readings", status_code=201)
def glucose_create(body: GlucoseCreate, member: Member):
    return {"status": "created", **_save(Series.GLUCOSE, member, body)}


@router.get("/api/glucose/readings/{reading_id}")
def glucose_read(reading_id: ReadingID, member: Member):
    return record_by_id(Series.GLUCOSE, owned_member_id(member), reading_id)


@router.put("/api/glucose/readings/{reading_id}")
def glucose_update(reading_id: ReadingID, body: Glucose, member: Member):
    return _save(Series.GLUCOSE, member, body, reading_id)


@router.delete("/api/glucose/readings/{reading_id}", status_code=204)
def glucose_delete(reading_id: ReadingID, member: Member):
    record_by_id(Series.GLUCOSE, owned_member_id(member), reading_id, delete=True)
    return Response(status_code=204)


@router.get("/api/blood-pressure/readings")
def pressure_list(member: Member, member_id: MemberID = None, limit: Limit = 100,
                  before: AwareDatetime | None = None):
    return _list(Series.PRESSURE, member, member_id, limit, before)


@router.post("/api/blood-pressure/readings", status_code=201)
def pressure_create(body: Pressure, member: Member):
    return _save(Series.PRESSURE, member, body)


@router.get("/api/blood-pressure/readings/{reading_id}")
def pressure_read(reading_id: ReadingID, member: Member):
    return record_by_id(Series.PRESSURE, owned_member_id(member), reading_id)


@router.put("/api/blood-pressure/readings/{reading_id}")
def pressure_update(reading_id: ReadingID, body: Pressure, member: Member):
    return _save(Series.PRESSURE, member, body, reading_id)


@router.delete("/api/blood-pressure/readings/{reading_id}", status_code=204)
def pressure_delete(reading_id: ReadingID, member: Member):
    record_by_id(Series.PRESSURE, owned_member_id(member), reading_id, delete=True)
    return Response(status_code=204)


@router.get("/api/patient/measurements")
def patient_history(response: Response, member: Member, limit: Annotated[int, Query(ge=1, le=100)] = 10,
                    before: AwareDatetime | None = None):
    response.headers["Cache-Control"] = "no-store"
    return load_measurement_history(owned_member_id(member), limit=limit, before=before)


@router.get("/api/patient/measurements/summary")
def patient_summary(member: Member):
    return load_summary(owned_member_id(member), sources=("manual_glucose", "cgm", "blood_pressure"))
