import logging
from contextlib import closing
from datetime import date
from typing import Annotated, Any, Literal

import psycopg2
from fastapi import APIRouter, Depends, HTTPException, Path, Response
from pydantic import BaseModel, Field

from ..database import get_connection, get_write_connection
from .auth import get_current_member, owned_member_id
from .profile_health_ocr import complete_ocr_health_record, load_ocr_health_records

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/profile/health", tags=["Profile Health"])


def _ensure_profile_health_tables() -> None:
    try:
        conn = get_write_connection()
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS public.member_diagnosis_profile (
                        id BIGSERIAL PRIMARY KEY,
                        member_id BIGINT NOT NULL,
                        name VARCHAR(160) NOT NULL,
                        code VARCHAR(40),
                        recorded_on DATE NOT NULL DEFAULT CURRENT_DATE,
                        resolved_on DATE,
                        status VARCHAR(24) NOT NULL DEFAULT 'active',
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    );
                    CREATE INDEX IF NOT EXISTS idx_member_diag_profile_mid
                        ON public.member_diagnosis_profile(member_id, status);

                    CREATE TABLE IF NOT EXISTS public.member_medication_profile (
                        id BIGSERIAL PRIMARY KEY,
                        member_id BIGINT NOT NULL,
                        name VARCHAR(160) NOT NULL,
                        dose VARCHAR(80),
                        frequency VARCHAR(80),
                        started_on DATE NOT NULL DEFAULT CURRENT_DATE,
                        ends_on DATE,
                        confirmed_on DATE,
                        status VARCHAR(24) NOT NULL DEFAULT 'active',
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    );
                    CREATE INDEX IF NOT EXISTS idx_member_med_profile_mid
                        ON public.member_medication_profile(member_id, status);
                    """
                )
        finally:
            conn.close()
    except Exception as exc:
        logger.warning("Failed to ensure profile health tables: %s", exc)


class DiagnosisCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    code: str | None = Field(default=None, max_length=40)
    recorded_on: str | None = Field(default=None, max_length=20)


class MedicationCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    dose: str | None = Field(default=None, max_length=80)
    frequency: str | None = Field(default=None, max_length=80)
    started_on: str | None = Field(default=None, max_length=20)
    ends_on: str | None = Field(default=None, max_length=20)


def _fmt_date(val: Any) -> str | None:
    if val is None:
        return None
    if hasattr(val, "isoformat"):
        return val.isoformat()[:10]
    return str(val)[:10]


@router.get("")
def get_profile_health(current_member: dict[str, Any] = Depends(get_current_member)):
    _ensure_profile_health_tables()
    member_id = owned_member_id(current_member)
    diagnoses: list[dict[str, Any]] = []
    medications: list[dict[str, Any]] = []
    try:
        with closing(get_connection()) as conn, conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, name, code, recorded_on, resolved_on, status
                FROM public.member_diagnosis_profile
                WHERE member_id = %s
                ORDER BY (status = 'active') DESC, id DESC
                """,
                (member_id,),
            )
            for r in cur.fetchall():
                diagnoses.append(
                    {
                        "id": int(r[0]),
                        "name": str(r[1]),
                        "code": r[2],
                        "recorded_on": _fmt_date(r[3]) or date.today().isoformat(),
                        "resolved_on": _fmt_date(r[4]),
                        "status": str(r[5] or "active"),
                    }
                )

            cur.execute(
                """
                SELECT id, name, dose, frequency, started_on, ends_on, confirmed_on, status
                FROM public.member_medication_profile
                WHERE member_id = %s
                ORDER BY (status = 'active') DESC, id DESC
                """,
                (member_id,),
            )
            today = date.today()
            for r in cur.fetchall():
                st = str(r[7] or "active")
                ends_val = r[5]
                if st == "active" and ends_val is not None and hasattr(ends_val, "year") and ends_val < today:
                    st = "expired"
                medications.append(
                    {
                        "id": int(r[0]),
                        "name": str(r[1]),
                        "dose": r[2],
                        "frequency": r[3],
                        "started_on": _fmt_date(r[4]) or today.isoformat(),
                        "ends_on": _fmt_date(r[5]),
                        "confirmed_on": _fmt_date(r[6]),
                        "status": st,
                    }
                )
    except psycopg2.Error as exc:
        logger.warning("Failed to load profile health: %s", exc)
        raise HTTPException(status_code=500, detail="건강 정보를 불러오지 못했습니다.") from exc

    ocr_records = load_ocr_health_records(member_id)
    return {
        "diagnoses": [
            *({**record, "source": "ocr"} for record in ocr_records["diagnoses"]),
            *({**record, "source": "manual"} for record in diagnoses),
        ],
        "medications": [
            *({**record, "source": "ocr"} for record in ocr_records["medications"]),
            *({**record, "source": "manual"} for record in medications),
        ],
    }


@router.post("/diagnoses")
def add_diagnosis(req: DiagnosisCreateRequest, current_member: dict[str, Any] = Depends(get_current_member)):
    _ensure_profile_health_tables()
    member_id = owned_member_id(current_member)
    name = req.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="질환명을 입력해 주세요.")
    rec_date = req.recorded_on.strip() if req.recorded_on and req.recorded_on.strip() else date.today().isoformat()
    try:
        with closing(get_write_connection()) as conn, conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.member_diagnosis_profile (member_id, name, code, recorded_on, status)
                VALUES (%s, %s, %s, %s, 'active')
                RETURNING id
                """,
                (member_id, name, (req.code or "").strip() or None, rec_date),
            )
            new_id = int(cur.fetchone()[0])
    except psycopg2.Error as exc:
        raise HTTPException(status_code=500, detail=f"질환 저장 실패: {exc}") from exc
    return {"status": "ok", "id": new_id}


@router.post("/medications")
def add_medication(req: MedicationCreateRequest, current_member: dict[str, Any] = Depends(get_current_member)):
    _ensure_profile_health_tables()
    member_id = owned_member_id(current_member)
    name = req.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="약물명을 입력해 주세요.")
    start_date = req.started_on.strip() if req.started_on and req.started_on.strip() else date.today().isoformat()
    end_date = req.ends_on.strip() if req.ends_on and req.ends_on.strip() else None
    try:
        with closing(get_write_connection()) as conn, conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.member_medication_profile (member_id, name, dose, frequency, started_on, ends_on, status)
                VALUES (%s, %s, %s, %s, %s, %s, 'active')
                RETURNING id
                """,
                (member_id, name, (req.dose or "").strip() or None, (req.frequency or "").strip() or None, start_date, end_date),
            )
            new_id = int(cur.fetchone()[0])
    except psycopg2.Error as exc:
        raise HTTPException(status_code=500, detail=f"약물 저장 실패: {exc}") from exc
    return {"status": "ok", "id": new_id}


@router.put("/{collection}/{item_id}/completion")
def complete_profile_health_item(
    collection: Literal["diagnoses", "medications"],
    item_id: Annotated[int, Path(gt=0, le=9223372036854775807)],
    current_member: dict[str, Any] = Depends(get_current_member),
    source: Literal["ocr", "manual"] = "ocr",
):
    member_id = owned_member_id(current_member)
    # 출처를 보내지 않는 기존 클라이언트는 OCR 완료 API를 사용한다.
    if source == "ocr":
        complete_ocr_health_record(collection, item_id, member_id)
        return Response(status_code=204)

    _ensure_profile_health_tables()
    if collection == "diagnoses":
        sql = """
            UPDATE public.member_diagnosis_profile
            SET status = 'resolved', resolved_on = COALESCE(resolved_on, CURRENT_DATE)
            WHERE id = %s AND member_id = %s AND status IN ('active', 'resolved')
            RETURNING id
        """
    else:
        sql = """
            UPDATE public.member_medication_profile
            SET status = 'finished', confirmed_on = COALESCE(confirmed_on, CURRENT_DATE)
            WHERE id = %s AND member_id = %s AND status IN ('active', 'finished')
            RETURNING id
        """

    try:
        with closing(get_write_connection()) as conn, conn, conn.cursor() as cur:
            cur.execute(sql, (item_id, member_id))
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="항목을 찾을 수 없거나 이미 종료되었습니다.")
    except HTTPException:
        raise
    except (psycopg2.Error, RuntimeError):
        logger.warning("Could not complete manual health record")
        raise HTTPException(status_code=503, detail="상태를 저장하지 못했어요.") from None
    return {"status": "ok", "id": item_id}


@router.delete("/{collection}/{item_id}")
def delete_profile_health_item(
    collection: Literal["diagnoses", "medications"],
    item_id: Annotated[int, Path(gt=0, le=9223372036854775807)],
    source: Literal["manual"],
    current_member: dict[str, Any] = Depends(get_current_member),
):
    _ensure_profile_health_tables()
    member_id = owned_member_id(current_member)
    table = (
        "public.member_diagnosis_profile"
        if collection == "diagnoses"
        else "public.member_medication_profile"
    )
    try:
        with closing(get_write_connection()) as conn, conn, conn.cursor() as cur:
            cur.execute(f"DELETE FROM {table} WHERE id = %s AND member_id = %s", (item_id, member_id))
            if cur.rowcount == 0:
                raise HTTPException(status_code=404, detail="기록을 찾을 수 없어요.")
    except (psycopg2.Error, RuntimeError):
        logger.warning("Could not delete manual health record")
        raise HTTPException(status_code=503, detail="기록을 삭제하지 못했어요.") from None
    return {"status": "ok", "deleted_id": item_id}
