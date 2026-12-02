"""검수된 의료문서의 매핑, 저장과 기록 조회."""
import hashlib
import json
import logging
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg2
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from psycopg2.extras import RealDictCursor
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator
from starlette.concurrency import run_in_threadpool

from ..database import get_connection, get_write_connection
from .auth import get_current_member
from .document_drug_match import find_drug_matches

router = APIRouter(prefix="/api/documents", tags=["Document review"])
logger = logging.getLogger("uvicorn.error")
SEOUL = ZoneInfo("Asia/Seoul")
MAX_JSON_BYTES = 32 * 1024
HISTORY_OWNER = """
    e.member_id = %s AND EXISTS (
        SELECT 1 FROM public.ocr_review_submission r
        WHERE r.member_id = e.member_id AND r.encounter_id = e.encounter_id
    )
"""

Term = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
LabValue = Annotated[Decimal, Field(ge=0, max_digits=10, decimal_places=3)]


class ReviewModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Lookup(ReviewModel):
    kind: Literal["diagnosis", "drug"]
    term: Term
    include_review_candidates: bool = False


class MasterMatch(ReviewModel):
    id: int
    code: str
    name: str
    requires_review: bool = False


class Prescription(ReviewModel):
    drug_id: int = Field(gt=0)
    dose: ShortText | None = None
    frequency: ShortText | None = None
    duration_days: int | None = Field(default=None, ge=1, le=32767)


class Measurement(ReviewModel):
    measured_at: AwareDatetime
    systolic: int | None = Field(default=None, gt=0, le=32767)
    diastolic: int | None = Field(default=None, gt=0, le=32767)
    glucose: LabValue | None = None
    egfr: LabValue | None = None

    @model_validator(mode="after")
    def check_values(self):
        if (self.systolic is None) != (self.diastolic is None):
            raise ValueError("혈압은 수축기와 이완기 모두 입력해야 합니다.")
        if self.systolic is None and self.glucose is None and self.egfr is None:
            raise ValueError("측정값이 비어 있습니다.")
        return self


class SavedReview(ReviewModel):
    encounter_id: int


class ReviewHistoryItem(SavedReview):
    visit_date: date


class ReviewHistory(ReviewModel):
    items: list[ReviewHistoryItem]
    has_more: bool


class HistoryCode(ReviewModel):
    code: str | None
    name: str | None


class HistoryPrescription(HistoryCode):
    dose: str | None
    frequency: str | None
    duration_days: int | None


class HistoryBloodPressure(ReviewModel):
    measured_at: datetime
    systolic: int
    diastolic: int


class HistoryLab(ReviewModel):
    measured_at: datetime
    code: str
    value: Decimal
    unit: str


class ReviewHistoryDetail(ReviewHistoryItem):
    diagnoses: list[HistoryCode]
    prescriptions: list[HistoryPrescription]
    blood_pressure: list[HistoryBloodPressure]
    labs: list[HistoryLab]


class Review(ReviewModel):
    review_id: UUID
    confirmed: Literal[True]
    visit_date: date
    diagnosis_ids: list[Annotated[int, Field(gt=0)]] = Field(max_length=30)
    prescriptions: list[Prescription] = Field(max_length=30)
    measurement: Measurement | None = None

    @model_validator(mode="after")
    def check_review(self):
        now = datetime.now(SEOUL)
        if self.visit_date > now.date() or (
            self.measurement and self.measurement.measured_at > now
        ):
            raise ValueError("미래 날짜나 시각은 저장할 수 없습니다.")
        if not (self.diagnosis_ids or self.prescriptions or self.measurement):
            raise ValueError("검수된 항목이 없습니다.")
        return self


async def read_validated(request: Request, model):
    # 검증 오류 응답에 사용자가 보낸 의료정보 원문을 포함하지 않는다.
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_JSON_BYTES:
            raise HTTPException(413, "요청이 너무 커요.")
        body.extend(chunk)
    try:
        return model.model_validate_json(body)
    except ValidationError as error:
        raise HTTPException(422, "검수 여부와 입력한 날짜, 항목, 단위를 확인해 주세요.") from error


def find_matches(query: Lookup):
    with closing(get_connection()) as conn, conn.cursor() as cursor:
        if query.kind == "diagnosis":
            cursor.execute(
                """
                SELECT disease_id, icd_code, COALESCE(NULLIF(disease_name_ko, ''), disease_name)
                FROM public.disease
                WHERE NULLIF(BTRIM(icd_code), '') IS NOT NULL
                  AND (
                    upper(replace(icd_code, '.', '')) = upper(replace(%s, '.', ''))
                    OR lower(btrim(disease_name)) = lower(%s)
                    OR lower(btrim(disease_name_ko)) = lower(%s)
                  )
                ORDER BY icd_code, disease_id
                LIMIT 21
                """,
                (query.term, query.term, query.term),
            )
            rows = [(*row, False) for row in cursor.fetchall()]
        else:
            rows = find_drug_matches(cursor, query.term, query.include_review_candidates)

    if len(rows) > 20:
        raise HTTPException(422, "같은 이름의 후보가 많아요. 문서에 적힌 코드를 입력해 주세요.")
    return [
        MasterMatch(id=id_, code=code.strip(), name=name or code, requires_review=requires_review)
        for id_, code, name, requires_review in rows
    ]


@router.post("/review/matches", response_model=list[MasterMatch])
async def review_matches(
    request: Request, _member: dict = Depends(get_current_member),
):
    query = await read_validated(request, Lookup)
    try:
        return await run_in_threadpool(find_matches, query)
    except (psycopg2.Error, RuntimeError) as error:
        logger.warning("document.review.matches error=%s", getattr(error, "pgcode", None))
        raise HTTPException(503, "진단·약품 코드를 조회할 수 없어요.") from error


def save_review(member_id: int, review: Review) -> SavedReview:
    # 같은 요청을 다시 보내도 한 번만 적재하고, 원문은 DB에 보관하지 않는다.
    payload = review.model_dump(mode="json", exclude={"review_id", "confirmed"})
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    with closing(get_write_connection()) as conn, conn, conn.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO public.ocr_review_submission (member_id, review_id, payload_hash)
            VALUES (%s, %s, %s) ON CONFLICT (member_id, review_id) DO NOTHING
            RETURNING review_id
            """,
            (member_id, str(review.review_id), fingerprint),
        )
        if cursor.fetchone() is None:
            cursor.execute(
                """
                SELECT encounter_id, payload_hash FROM public.ocr_review_submission
                WHERE member_id = %s AND review_id = %s
                """,
                (member_id, str(review.review_id)),
            )
            previous_id, previous_hash = cursor.fetchone()
            if previous_hash != fingerprint:
                raise HTTPException(409, "이미 저장한 검수 건이에요. 새 문서로 시작해 주세요.")
            return SavedReview(encounter_id=previous_id)

        diagnosis_ids = list(dict.fromkeys(review.diagnosis_ids))
        if diagnosis_ids:
            cursor.execute(
                """
                SELECT disease_id FROM public.disease
                WHERE disease_id = ANY(%s) AND NULLIF(BTRIM(icd_code), '') IS NOT NULL
                FOR SHARE
                """,
                (diagnosis_ids,),
            )
            if len(cursor.fetchall()) != len(diagnosis_ids):
                raise HTTPException(422, "진단 코드 매핑이 바뀌었어요. 다시 조회해 주세요.")

        drug_ids = list(dict.fromkeys(row.drug_id for row in review.prescriptions))
        if drug_ids:
            cursor.execute(
                """
                SELECT drug_id FROM public.drug
                WHERE drug_id = ANY(%s) AND NULLIF(BTRIM(edi_code), '') IS NOT NULL
                FOR SHARE
                """,
                (drug_ids,),
            )
            if len(cursor.fetchall()) != len(drug_ids):
                raise HTTPException(422, "약품 코드 매핑이 바뀌었어요. 다시 조회해 주세요.")

        cursor.execute(
            """
            INSERT INTO public.encounter (member_id, visit_date, source_type)
            VALUES (%s, %s, 'OCR') RETURNING encounter_id
            """,
            (member_id, review.visit_date),
        )
        encounter_id = cursor.fetchone()[0]

        for disease_id in diagnosis_ids:
            cursor.execute(
                """
                INSERT INTO public.diagnosis (encounter_id, disease_id, diagnosed_date)
                VALUES (%s, %s, %s)
                """,
                (encounter_id, disease_id, review.visit_date),
            )
        for row in review.prescriptions:
            cursor.execute(
                """
                INSERT INTO public.prescription (encounter_id, drug_id, dose, frequency, duration_days)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (encounter_id, row.drug_id, row.dose, row.frequency, row.duration_days),
            )

        measurement = review.measurement
        if measurement and measurement.systolic is not None:
            cursor.execute(
                """
                INSERT INTO public.vital_sign (member_id, encounter_id, measured_at, bp_systolic, bp_diastolic, source)
                VALUES (%s, %s, %s, %s, %s, 'OCR')
                """,
                (member_id, encounter_id, measurement.measured_at, measurement.systolic, measurement.diastolic),
            )
        if measurement:
            for code, value, unit in (
                ("GLUCOSE", measurement.glucose, "mg/dL"),
                ("EGFR", measurement.egfr, "mL/min/1.73m2"),
            ):
                if value is not None:
                    cursor.execute(
                        """
                        INSERT INTO public.lab_result
                            (member_id, encounter_id, test_code, test_value, unit, collected_at, available_at, source)
                        VALUES (%s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP, 'OCR')
                        """,
                        (member_id, encounter_id, code, value, unit, measurement.measured_at),
                    )

        cursor.execute(
            """
            UPDATE public.ocr_review_submission SET encounter_id = %s
            WHERE member_id = %s AND review_id = %s
            """,
            (encounter_id, member_id, str(review.review_id)),
        )
    return SavedReview(encounter_id=encounter_id)


@router.post("/review", status_code=201, response_model=SavedReview)
async def store_review(request: Request, member: dict = Depends(get_current_member)):
    request.state.audit_operation = "document.review.save"
    review = await read_validated(request, Review)
    try:
        return await run_in_threadpool(save_review, member["member_id"], review)
    except (psycopg2.Error, RuntimeError) as error:
        logger.warning("document.review.save error=%s", getattr(error, "pgcode", None))
        raise HTTPException(503, "DB에 저장하지 못했어요. 잠시 후 다시 시도해 주세요.") from error


def history_error(error: Exception) -> HTTPException:
    logger.warning("document.review.history error=%s", getattr(error, "pgcode", None))
    return HTTPException(503, "검수 기록을 불러오지 못했어요. 잠시 후 다시 시도해 주세요.")


@router.get("/review/history", response_model=ReviewHistory)
def list_review_history(
    response: Response,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
    member: dict = Depends(get_current_member),
):
    response.headers["Cache-Control"] = "no-store"
    try:
        with closing(get_connection()) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""
                SELECT e.encounter_id, e.visit_date
                FROM public.encounter e WHERE {HISTORY_OWNER}
                ORDER BY e.visit_date DESC, e.encounter_id DESC
                LIMIT %s OFFSET %s
                """,
                (member["member_id"], limit + 1, offset),
            )
            rows = cur.fetchall()
        return {"items": rows[:limit], "has_more": len(rows) > limit}
    except (psycopg2.Error, RuntimeError) as error:
        raise history_error(error) from error


@router.get("/review/history/{encounter_id}", response_model=ReviewHistoryDetail)
def read_review_history(
    encounter_id: Annotated[int, Path(gt=0, le=2_147_483_647)],
    response: Response,
    member: dict = Depends(get_current_member),
):
    response.headers["Cache-Control"] = "no-store"
    member_id = member["member_id"]
    try:
        with closing(get_connection()) as conn:
            conn.set_session(isolation_level="REPEATABLE READ", readonly=True)
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(
                    f"""
                    SELECT e.encounter_id, e.visit_date
                    FROM public.encounter e WHERE e.encounter_id = %s AND {HISTORY_OWNER}
                    """,
                    (encounter_id, member_id),
                )
                result = cur.fetchone()
                if result is None:
                    raise HTTPException(404, "저장한 검수 기록을 찾지 못했어요.",
                                        headers={"Cache-Control": "no-store"})

                cur.execute(
                    """
                    SELECT d.icd_code AS code, COALESCE(NULLIF(d.disease_name_ko, ''), d.disease_name) AS name
                    FROM public.diagnosis a JOIN public.disease d ON d.disease_id = a.disease_id
                    WHERE a.encounter_id = %s ORDER BY a.diagnosis_id
                    """,
                    (encounter_id,),
                )
                result["diagnoses"] = cur.fetchall()
                cur.execute(
                    """
                    SELECT d.edi_code AS code, d.drug_name AS name, p.dose, p.frequency, p.duration_days
                    FROM public.prescription p JOIN public.drug d ON d.drug_id = p.drug_id
                    WHERE p.encounter_id = %s ORDER BY p.prescription_id
                    """,
                    (encounter_id,),
                )
                result["prescriptions"] = cur.fetchall()
                cur.execute(
                    """
                    SELECT measured_at, bp_systolic AS systolic, bp_diastolic AS diastolic
                    FROM public.vital_sign
                    WHERE member_id = %s AND encounter_id = %s AND source = 'OCR'
                      AND bp_systolic IS NOT NULL AND bp_diastolic IS NOT NULL
                    ORDER BY measured_at
                    """,
                    (member_id, encounter_id),
                )
                result["blood_pressure"] = cur.fetchall()
                cur.execute(
                    """
                    SELECT collected_at AS measured_at, test_code AS code, test_value AS value, unit
                    FROM public.lab_result
                    WHERE member_id = %s AND encounter_id = %s AND source = 'OCR'
                      AND test_code IN ('GLUCOSE', 'EGFR')
                    ORDER BY collected_at, test_code
                    """,
                    (member_id, encounter_id),
                )
                result["labs"] = cur.fetchall()
        return result
    except (psycopg2.Error, RuntimeError) as error:
        raise history_error(error) from error
