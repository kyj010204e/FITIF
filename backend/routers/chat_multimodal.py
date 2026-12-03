"""멀티모달 채팅(텍스트/음성/사진 OCR) LLM 의도·구조화 추출 및 공용 PostgreSQL DB 적재 API."""

from datetime import date, datetime, timedelta, timezone
import json
import os
import re
from typing import Any, Literal
from urllib.request import Request

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from ..database import cgm_relation, get_connection, get_write_connection
from ..local_http import local_opener, loopback_base
from .auth import get_current_member, owned_member_id

router = APIRouter(prefix="/api/chat/multimodal", tags=["Multimodal Chat DB"])
KST = timezone(timedelta(hours=9))


class ParseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=4000)
    ocr_text: str | None = Field(default=None, max_length=6000)
    target_date: date | None = None
    source_channel: Literal["text", "voice", "image_ocr"] = "text"
    pending_draft: dict[str, Any] | None = None


class DietPayload(BaseModel):
    food_summary: str
    energy_kcal: float = 0
    protein_g: float = 0
    sodium_mg: float = 0
    potassium_mg: float = 0
    phosphorus_mg: float = 0
    carbs_g: float = 0


class MedicationItem(BaseModel):
    drug_name: str
    dose: str = "1정"
    frequency: str = "1일 1회"
    duration_days: int = 1


class CommitInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    record_date: date | None = None
    measured_at: datetime | None = None
    source_channel: Literal["text", "voice", "image_ocr"] = "text"
    diet: DietPayload | None = None
    medications: list[MedicationItem] = Field(default_factory=list)
    glucose_mg_dl: int | None = Field(default=None, ge=20, le=900)
    bp_systolic: int | None = Field(default=None, ge=40, le=300)
    bp_diastolic: int | None = Field(default=None, ge=20, le=200)


def analyze_with_llm(combined_text: str, pending_draft: dict[str, Any] | None) -> dict[str, Any]:
    """Ollama LLM을 호출해 사용자 발화 의도(추출/병합/저장확정/취소)와 구조화 데이터를 반환한다."""
    model = os.environ.get("FITIF_GEMMA_MODEL", "").strip()
    if not model:
        raise HTTPException(503, "백엔드 .env에 FITIF_GEMMA_MODEL이 설정되지 않았습니다.")

    try:
        url = loopback_base(os.environ.get("FITIF_OLLAMA_URL", "http://127.0.0.1:11434")) + "/api/chat"
    except ValueError as exc:
        raise HTTPException(503, "FITIF_OLLAMA_URL 설정을 확인해 주세요.") from exc

    system_prompt = (
        "너는 한국어 임상·영양 멀티모달 기록 에이전트다. 사용자의 현재 발화(텍스트/음성 STT/OCR)와 "
        "직전 미저장 초안(pending_draft)을 함께 분석하여 의도(intent)와 구조화 데이터를 단일 JSON으로만 출력하라.\n"
        "절대 마크다운 코드블록이나 부연 설명을 쓰지 마라.\n\n"
        "[의도(intent) 분류 기준]\n"
        "1. 'commit_pending': pending_draft가 존재하고, 사용자가 저장·기록·등록을 요청하거나 긍정 확인('저장해줘', '응 저장해', '등록해', '네 맞아요' 등)을 한 경우.\n"
        "2. 'cancel_pending': pending_draft가 존재하고, 취소·삭제·초기화를 요청한 경우.\n"
        "3. 'merge_update': pending_draft가 존재하고, 사용자가 누락된 수치나 추가 항목을 보완한 경우(기존 pending_draft 값을 유지하면서 새 값을 병합).\n"
        "4. 'extract': 새로운 식단, 복약, 혈당, 혈압 데이터를 입력한 경우.\n"
        "5. 'chat': 건강 데이터 입력이나 저장 확정과 무관한 일반 질문/대화인 경우.\n\n"
        "[데이터 추출 및 임의 추정 금지 원칙]\n"
        "- 언급되지 않은 생체신호 수치는 절대 임의 기본값(예: 80 등)을 채우지 말고 반드시 null로 남겨라.\n"
        "- 예: '혈압 140'처럼 수축기만 언급되면 bp_systolic=140, bp_diastolic=null로 두고, "
        "missing_fields에 'bp_diastolic'을 넣은 뒤 assistant_reply에서 이완기(최저) 혈압 입력을 정중히 요청하라.\n"
        "- 음식이 언급되면 한국 식약처 영양성분 기준으로 열량(kcal), 단백질(g), 나트륨(mg), 칼륨(mg), 인(mg), 탄수화물(g)을 추정하라.\n\n"
        "[출력 JSON 스키마]\n"
        '{"intent": "extract|merge_update|commit_pending|cancel_pending|chat", '
        '"assistant_reply": "사용자에게 보여줄 자연스러운 한국어 안내 또는 추가 입력 요청 문구", '
        '"missing_fields": ["bp_diastolic"], '
        '"extracted": {'
        '"diet": {"food_summary": "음식명 요약", "energy_kcal": 0, "protein_g": 0, "sodium_mg": 0, '
        '"potassium_mg": 0, "phosphorus_mg": 0, "carbs_g": 0} | null, '
        '"medications": [{"drug_name": "약품명", "dose": "용량", "frequency": "복용빈도", "duration_days": 1}], '
        '"glucose_mg_dl": null, "bp_systolic": null, "bp_diastolic": null}}'
    )

    user_payload = json.dumps(
        {
            "pending_draft": pending_draft,
            "user_message": combined_text[:3500],
        },
        ensure_ascii=False,
    )

    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_payload},
        ],
        "stream": False,
        "think": False,
        "options": {"num_ctx": 3072, "num_predict": 600, "temperature": 0.1},
    }
    req = Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with local_opener.open(req, timeout=45) as res:
            raw = json.load(res)
    except Exception as exc:
        raise HTTPException(503, f"Gemma(Ollama) 서버 응답 실패: {exc}") from exc

    content = raw.get("message", {}).get("content", "").strip()
    match = re.search(r"\{.*\}", content, re.DOTALL)
    if not match:
        raise HTTPException(502, "LLM이 구조화 JSON을 반환하지 못했습니다.")

    try:
        parsed = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        raise HTTPException(502, "LLM JSON 파싱에 실패했습니다.") from exc

    ext = parsed.get("extracted") or {}
    return {
        "intent": parsed.get("intent") or "extract",
        "assistant_reply": parsed.get("assistant_reply") or "",
        "missing_fields": parsed.get("missing_fields") or [],
        "extracted": {
            "diet": ext.get("diet"),
            "medications": ext.get("medications") or [],
            "glucose_mg_dl": ext.get("glucose_mg_dl"),
            "bp_systolic": ext.get("bp_systolic"),
            "bp_diastolic": ext.get("bp_diastolic"),
        },
    }


@router.post("/parse")
def parse_multimodal_entry(
    body: ParseInput,
    response: Response,
    member: dict = Depends(get_current_member),
) -> dict[str, Any]:
    owned_member_id(member)
    response.headers["Cache-Control"] = "no-store"
    combined = body.text.strip()
    if body.ocr_text and body.ocr_text.strip():
        combined += "\n[첨부 이미지 OCR 추출 원문]\n" + body.ocr_text.strip()

    result = analyze_with_llm(combined, body.pending_draft)
    record_date = body.target_date or datetime.now(KST).date()
    return {
        "record_date": record_date.isoformat(),
        "source_channel": body.source_channel,
        "intent": result["intent"],
        "assistant_reply": result["assistant_reply"],
        "missing_fields": result["missing_fields"],
        "extracted": result["extracted"],
    }


@router.post("/commit")
def commit_multimodal_entry(
    body: CommitInput,
    response: Response,
    member: dict = Depends(get_current_member),
) -> dict[str, Any]:
    member_id = owned_member_id(member)
    response.headers["Cache-Control"] = "no-store"

    if body.bp_systolic is not None and body.bp_diastolic is None:
        raise HTTPException(422, "이완기(최저) 혈압 수치가 비어 있습니다. 이완기 수치를 입력한 뒤 저장해 주세요.")

    now_kst = datetime.now(KST)
    rec_date = body.record_date or now_kst.date()
    measured_at = body.measured_at or now_kst
    if measured_at.tzinfo is None:
        measured_at = measured_at.replace(tzinfo=KST)

    source_tag = f"CHAT_{body.source_channel.upper()}"[:20]
    saved: dict[str, Any] = {"record_date": rec_date.isoformat(), "saved_items": []}

    conn = get_write_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                if body.diet is not None:
                    cur.execute(
                        """
                        INSERT INTO public.diet_intake_log
                            (member_id, recorded_date, energy_kcal, protein_g, sodium_mg,
                             potassium_mg, phosphorus_mg, carbs_g, source)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        RETURNING diet_log_id
                        """,
                        (
                            member_id,
                            rec_date,
                            body.diet.energy_kcal,
                            body.diet.protein_g,
                            body.diet.sodium_mg,
                            body.diet.potassium_mg,
                            body.diet.phosphorus_mg,
                            body.diet.carbs_g,
                            source_tag,
                        ),
                    )
                    saved["saved_items"].append({
                        "type": "diet",
                        "id": cur.fetchone()[0],
                        "summary": body.diet.food_summary,
                    })

                if body.medications:
                    cur.execute(
                        """
                        SELECT encounter_id FROM public.encounter
                        WHERE member_id = %s AND visit_date = %s AND source_type = %s
                        LIMIT 1
                        """,
                        (member_id, rec_date, source_tag),
                    )
                    enc = cur.fetchone()
                    if enc:
                        encounter_id = enc[0]
                    else:
                        cur.execute(
                            """
                            INSERT INTO public.encounter (member_id, visit_date, source_type)
                            VALUES (%s, %s, %s)
                            RETURNING encounter_id
                            """,
                            (member_id, rec_date, source_tag),
                        )
                        encounter_id = cur.fetchone()[0]

                    for med in body.medications:
                        cur.execute("SELECT drug_id FROM public.drug WHERE drug_name = %s LIMIT 1", (med.drug_name,))
                        d_row = cur.fetchone()
                        if d_row:
                            drug_id = d_row[0]
                        else:
                            cur.execute("INSERT INTO public.drug (drug_name) VALUES (%s) RETURNING drug_id", (med.drug_name,))
                            drug_id = cur.fetchone()[0]

                        cur.execute(
                            """
                            INSERT INTO public.prescription
                                (encounter_id, drug_id, dose, frequency, duration_days)
                            VALUES (%s, %s, %s, %s, %s)
                            RETURNING prescription_id
                            """,
                            (encounter_id, drug_id, med.dose, med.frequency, med.duration_days),
                        )
                        saved["saved_items"].append({
                            "type": "medication",
                            "id": cur.fetchone()[0],
                            "drug_name": med.drug_name,
                        })

                if body.glucose_mg_dl is not None:
                    cur.execute(
                        """
                        INSERT INTO public.cgm_reading
                            (member_id, measured_at, glucose_mg_dl, device, is_interpolated)
                        VALUES (%s, %s, %s, %s, FALSE)
                        ON CONFLICT (member_id, measured_at)
                        DO UPDATE SET glucose_mg_dl = EXCLUDED.glucose_mg_dl, device = EXCLUDED.device
                        RETURNING reading_id
                        """,
                        (member_id, measured_at, body.glucose_mg_dl, source_tag),
                    )
                    saved["saved_items"].append({"type": "glucose", "id": cur.fetchone()[0], "value": body.glucose_mg_dl})

                if body.bp_systolic is not None and body.bp_diastolic is not None:
                    cur.execute(
                        """
                        INSERT INTO public.vital_sign
                            (member_id, measured_at, bp_systolic, bp_diastolic, source)
                        VALUES (%s, %s, %s, %s, %s)
                        RETURNING vital_id
                        """,
                        (member_id, measured_at, body.bp_systolic, body.bp_diastolic, source_tag),
                    )
                    saved["saved_items"].append({
                        "type": "blood_pressure",
                        "id": cur.fetchone()[0],
                        "value": f"{body.bp_systolic}/{body.bp_diastolic}",
                    })
    except Exception as exc:
        raise HTTPException(503, f"공용 DB 저장 중 오류: {exc}") from exc
    finally:
        conn.close()

    return saved


@router.get("/daily-logs")
def get_daily_logs(
    target_date: date | None = Query(default=None, alias="date"),
    member: dict = Depends(get_current_member),
) -> dict[str, Any]:
    member_id = owned_member_id(member)
    q_date = target_date or datetime.now(KST).date()
    day_start = datetime.combine(q_date, datetime.min.time(), tzinfo=KST)
    day_end = day_start + timedelta(days=1)

    conn = get_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT diet_log_id, energy_kcal, protein_g, sodium_mg, potassium_mg, phosphorus_mg, carbs_g, source, created_at
                    FROM public.diet_intake_log
                    WHERE member_id = %s AND recorded_date = %s
                    ORDER BY created_at DESC
                    """,
                    (member_id, q_date),
                )
                diets = [
                    {
                        "diet_log_id": r[0],
                        "energy_kcal": float(r[1] or 0),
                        "protein_g": float(r[2] or 0),
                        "sodium_mg": float(r[3] or 0),
                        "potassium_mg": float(r[4] or 0),
                        "phosphorus_mg": float(r[5] or 0),
                        "carbs_g": float(r[6] or 0),
                        "source": r[7],
                        "created_at": r[8],
                    }
                    for r in cur.fetchall()
                ]

                cur.execute(
                    """
                    SELECT p.prescription_id, d.drug_name, p.dose, p.frequency, p.duration_days, e.source_type
                    FROM public.prescription p
                    JOIN public.encounter e ON p.encounter_id = e.encounter_id
                    JOIN public.drug d ON p.drug_id = d.drug_id
                    WHERE e.member_id = %s AND e.visit_date = %s
                    ORDER BY p.prescription_id DESC
                    """,
                    (member_id, q_date),
                )
                meds = [
                    {
                        "prescription_id": r[0],
                        "drug_name": r[1],
                        "dose": r[2],
                        "frequency": r[3],
                        "duration_days": r[4],
                        "source": r[5],
                    }
                    for r in cur.fetchall()
                ]

                cur.execute(
                    f"""
                    SELECT reading_id, measured_at, glucose_mg_dl, device
                    FROM {cgm_relation()}
                    WHERE member_id = %s AND measured_at >= %s AND measured_at < %s
                    ORDER BY measured_at DESC
                    """,
                    (member_id, day_start, day_end),
                )
                glucoses = [
                    {"reading_id": r[0], "measured_at": r[1], "glucose_mg_dl": r[2], "device": r[3]}
                    for r in cur.fetchall()
                ]

                cur.execute(
                    """
                    SELECT vital_id, measured_at, bp_systolic, bp_diastolic, source
                    FROM public.vital_sign
                    WHERE member_id = %s AND measured_at >= %s AND measured_at < %s
                    ORDER BY measured_at DESC
                    """,
                    (member_id, day_start, day_end),
                )
                vitals = [
                    {
                        "vital_id": r[0],
                        "measured_at": r[1],
                        "bp_systolic": r[2],
                        "bp_diastolic": r[3],
                        "source": r[4],
                    }
                    for r in cur.fetchall()
                ]
    finally:
        conn.close()

    return {
        "date": q_date.isoformat(),
        "diet_summary": {
            "total_kcal": round(sum(d["energy_kcal"] for d in diets), 1),
            "total_protein_g": round(sum(d["protein_g"] for d in diets), 1),
            "total_sodium_mg": round(sum(d["sodium_mg"] for d in diets), 1),
            "total_potassium_mg": round(sum(d["potassium_mg"] for d in diets), 1),
            "total_phosphorus_mg": round(sum(d["phosphorus_mg"] for d in diets), 1),
            "total_carbs_g": round(sum(d["carbs_g"] for d in diets), 1),
            "count": len(diets),
        },
        "diets": diets,
        "medications": meds,
        "glucoses": glucoses,
        "vitals": vitals,
    }
