"""OCR 진단·처방 조회 및 완료 상태 저장."""

import logging
from contextlib import closing
from typing import Literal

from fastapi import HTTPException
from psycopg2 import Error
from psycopg2.extras import RealDictCursor

from ..database import get_write_connection

logger = logging.getLogger(__name__)

DIAGNOSES = """
    SELECT d.diagnosis_id AS id,
           COALESCE(NULLIF(btrim(s.disease_name_ko), ''), s.disease_name, s.icd_code) AS name,
           s.icd_code AS code,
           COALESCE(d.diagnosed_date, e.visit_date) AS recorded_on,
           r.resolved_on,
           CASE
               WHEN r.resolved_on IS NOT NULL THEN 'resolved'
               WHEN row_number() OVER (
                   PARTITION BY d.disease_id
                   ORDER BY COALESCE(d.diagnosed_date, e.visit_date) DESC, d.diagnosis_id DESC
               ) > 1 THEN 'prior'
               ELSE 'active'
           END AS status
    FROM public.diagnosis d
    JOIN public.encounter e ON e.encounter_id = d.encounter_id
    JOIN public.disease s ON s.disease_id = d.disease_id
    LEFT JOIN public.profile_diagnosis_resolution r ON r.diagnosis_id = d.diagnosis_id
    WHERE e.member_id = %s
"""

# 진료일을 복용 시작으로 간주하며, 1일 처방은 진료 당일까지다.
MEDICATIONS = """
    SELECT rx.id, rx.name, rx.dose, rx.frequency, rx.started_on, rx.ends_on, rx.confirmed_on,
           CASE
               WHEN rx.confirmed_on IS NOT NULL THEN 'finished'
               WHEN rx.started_on > rx.today THEN 'scheduled'
               WHEN rx.ends_on IS NULL THEN 'unknown'
               WHEN rx.ends_on < rx.today THEN 'expired'
               ELSE 'active'
           END AS status
    FROM (
        SELECT p.prescription_id AS id, m.drug_name AS name, p.dose, p.frequency,
               e.visit_date AS started_on,
               CASE WHEN p.duration_days > 0 THEN e.visit_date + (p.duration_days - 1) END AS ends_on,
               c.confirmed_on, (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul')::date AS today
        FROM public.prescription p
        JOIN public.encounter e ON e.encounter_id = p.encounter_id
        JOIN public.drug m ON m.drug_id = p.drug_id
        LEFT JOIN public.profile_medication_completion c ON c.prescription_id = p.prescription_id
        WHERE e.member_id = %s
    ) AS rx
"""


def load_ocr_health_records(member_id: int):
    try:
        with closing(get_write_connection()) as conn, conn, conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(f"SELECT * FROM ({DIAGNOSES}) AS records ORDER BY recorded_on DESC, id DESC", (member_id,))
            diagnoses = cursor.fetchall()
            cursor.execute(f"SELECT * FROM ({MEDICATIONS}) AS records ORDER BY started_on DESC, id DESC", (member_id,))
            medications = cursor.fetchall()
    except (Error, RuntimeError):
        logger.warning("Could not load member health profile")
        raise HTTPException(503, "건강 정보를 불러오지 못했어요.") from None
    return {"diagnoses": diagnoses, "medications": medications}


def complete_ocr_health_record(
    record_type: Literal["diagnoses", "medications"],
    record_id: int,
    member_id: int,
):
    if record_type == "diagnoses":
        records, table, column = DIAGNOSES, "profile_diagnosis_resolution", "diagnosis_id"
        allowed, message = ("active", "resolved"), "현재 진단 기록만 완치로 표시할 수 있어요."
    else:
        records, table, column = MEDICATIONS, "profile_medication_completion", "prescription_id"
        allowed, message = ("expired", "finished"), "처방상 복용 기간이 지난 약물만 종료할 수 있어요."

    try:
        with closing(get_write_connection()) as conn, conn, conn.cursor() as cursor:
            cursor.execute(
                f"""
                WITH record AS (
                    SELECT id, status FROM ({records}) AS records WHERE id = %s
                ), completion AS (
                    INSERT INTO public.{table} ({column})
                    SELECT id FROM record WHERE status IN %s
                    ON CONFLICT ({column}) DO NOTHING
                )
                SELECT status FROM record
                """,
                (member_id, record_id, allowed),
            )
            row = cursor.fetchone()
    except (Error, RuntimeError):
        logger.warning("Could not save health record completion")
        raise HTTPException(503, "상태를 저장하지 못했어요. 다시 시도해 주세요.") from None

    if row is None:
        raise HTTPException(404, "기록을 찾을 수 없어요.")
    if row[0] not in allowed:
        raise HTTPException(409, message)
