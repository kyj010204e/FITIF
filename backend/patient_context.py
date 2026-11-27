"""Retrieve only facts supported by the current member schema."""

from contextlib import closing
from datetime import datetime, timedelta, timezone

import psycopg2
from fastapi import HTTPException

from medical_rag.retrieval.applicability import PatientContext
from .database import get_connection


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
