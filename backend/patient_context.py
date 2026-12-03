"""Retrieve explicit applicability facts and separate longitudinal observations."""

from contextlib import closing
from datetime import datetime, timedelta, timezone

import psycopg2
from fastapi import HTTPException

from medical_rag.retrieval.applicability import PatientContext
from .database import get_connection
from .health_records import Series, list_records


STALE_AFTER = timedelta(days=7)


def load_measurement_history(member_id: int, *, limit=10, before=None):
    """Return bounded history grouped by source, with descriptive freshness only."""
    now = datetime.now(timezone.utc)
    cutoff = min(before, now) if before is not None else now
    history = {}
    for name, series, unit in (
        ("manual_glucose", Series.GLUCOSE, "mg/dL"),
        ("cgm", Series.CGM, "mg/dL"),
        ("blood_pressure", Series.PRESSURE, "mmHg"),
    ):
        readings = list_records(series, member_id, limit, before=cutoff, include_notes=False)
        latest = readings[0] if readings else None
        if any(reading["measured_at"].utcoffset() is None for reading in readings):
            raise HTTPException(503, "측정 시각의 시간대를 확인할 수 없습니다.")
        history[name] = {
            "unit": unit, "latest": latest, "readings": readings,
            "status": "missing" if latest is None else
            "stale" if now - latest["measured_at"] >= STALE_AFTER else "recent",
        }
    return {"as_of": now, "before": cutoff, "stale_after_days": STALE_AFTER.days, "series": history}


def load_patient_context(member_id: int) -> PatientContext:
    try:
        with closing(get_connection()) as conn, conn, conn.cursor() as cursor:
            cursor.execute("SELECT birth_year FROM public.member WHERE member_id = %s", (member_id,))
            row = cursor.fetchone()
    except (psycopg2.Error, RuntimeError, ValueError) as exc:
        raise HTTPException(503, "환자 조건을 확인할 수 없습니다.") from exc
    today = datetime.now(timezone(timedelta(hours=9))).date()
    if not row or type(row[0]) is not int or not 0 <= today.year - row[0] <= 130:
        return PatientContext()
    maximum = today.year - row[0]
    minimum = maximum if (today.month, today.day) == (12, 31) else max(0, maximum - 1)
    return PatientContext(age_bounds=(minimum, maximum))
