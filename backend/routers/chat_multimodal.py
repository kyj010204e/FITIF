"""멀티모달 채팅(텍스트/음성/사진 OCR) LLM 구조화 추출 및 측정 기록 저장 제안 API."""

from datetime import date, datetime, timedelta, timezone
import json
import os
import re
from typing import Any, Literal
from urllib.request import Request

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from ..measurement_tools import ToolCall, execute_tool
from ..local_http import local_opener, loopback_base
from .auth import get_current_member, owned_member_id

router = APIRouter(prefix="/api/chat/multimodal", tags=["Multimodal Chat DB"])
KST = timezone(timedelta(hours=9))


class DietPayload(BaseModel):
    food_summary: str = Field(min_length=1, max_length=500)


class MedicationItem(BaseModel):
    drug_name: str = Field(min_length=1, max_length=200)


class ExtractedDraft(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    diet: DietPayload | None = None
    medications: list[MedicationItem] = Field(default_factory=list, max_length=30)
    glucose_mg_dl: float | None = Field(default=None, gt=0, le=1000)
    bp_systolic: int | None = Field(default=None, gt=0, le=500, strict=True)
    bp_diastolic: int | None = Field(default=None, gt=0, le=500, strict=True)


class ParseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=4000)
    ocr_text: str | None = Field(default=None, max_length=6000)
    target_date: date | None = None
    source_channel: Literal["text", "voice", "image_ocr"] = "text"
    pending_draft: ExtractedDraft | None = None


class MeasurementProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    record_date: date
    measured_at: AwareDatetime
    glucose_mg_dl: float | None = Field(default=None, gt=0, le=1000)
    bp_systolic: int | None = Field(default=None, gt=0, le=500, strict=True)
    bp_diastolic: int | None = Field(default=None, gt=0, le=500, strict=True)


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
        "너는 한국어 건강 기록에서 사용자가 말한 항목을 추출하는 도우미다. 진단·치료·복약 지시를 하지 말고 약은 이름만 추출하라. 사용자의 현재 발화(텍스트/음성 STT/OCR)와 "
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
        "- 음식은 메뉴 이름만 요약하라. 영양소 수치를 추정하지 마라.\n\n"
        "[출력 JSON 스키마]\n"
        '{"intent": "extract|merge_update|commit_pending|cancel_pending|chat", '
        '"assistant_reply": "사용자에게 보여줄 자연스러운 한국어 안내 또는 추가 입력 요청 문구", '
        '"missing_fields": ["bp_diastolic"], '
        '"extracted": {'
        '"diet": {"food_summary": "음식명 요약"} | null, '
        '"medications": [{"drug_name": "약품명"}], '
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
        "format": "json",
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
        raise HTTPException(503, "Gemma 서버 응답을 받지 못했어요.") from exc

    content = raw.get("message", {}).get("content", "").strip()
    match = re.search(r"\{.*\}", content, re.DOTALL)
    if not match:
        raise HTTPException(502, "LLM이 구조화 JSON을 반환하지 못했습니다.")

    try:
        parsed = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        raise HTTPException(502, "LLM JSON 파싱에 실패했습니다.") from exc

    if not isinstance(parsed, dict):
        raise HTTPException(502, "LLM이 올바른 추출 결과를 반환하지 못했어요.")
    try:
        ext = ExtractedDraft.model_validate(parsed.get("extracted") or {})
    except ValidationError:
        raise HTTPException(502, "추출한 기록 형식을 확인하지 못했어요.") from None
    return {
        "intent": parsed.get("intent") or "extract",
        "assistant_reply": parsed.get("assistant_reply") or "",
        "missing_fields": parsed.get("missing_fields") or [],
        "extracted": ext.model_dump(),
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

    record_date = body.target_date or datetime.now(KST).date()
    if record_date > datetime.now(KST).date():
        raise HTTPException(422, "미래 날짜에는 기록할 수 없어요.")
    previous = body.pending_draft.model_dump() if body.pending_draft else None
    result = analyze_with_llm(combined, previous)
    return {
        "record_date": record_date.isoformat(),
        "source_channel": body.source_channel,
        "intent": result["intent"],
        "assistant_reply": result["assistant_reply"],
        "missing_fields": result["missing_fields"],
        "extracted": result["extracted"],
    }


@router.post("/prepare")
def prepare_multimodal_measurements(
    body: MeasurementProposal,
    response: Response,
    member: dict = Depends(get_current_member),
) -> dict[str, Any]:
    """기존 회원별 저장 확인 토큰을 발급한다. 이 요청에서는 기록을 쓰지 않는다."""
    member_id = owned_member_id(member)
    response.headers["Cache-Control"] = "no-store"
    if body.measured_at.astimezone(KST).date() != body.record_date:
        raise HTTPException(422, "선택한 날짜의 한국시간 측정 시각을 입력해 주세요.")
    if (body.bp_systolic is None) != (body.bp_diastolic is None):
        raise HTTPException(422, "수축기와 이완기 혈압을 모두 입력해 주세요.")

    measured_at = body.measured_at.isoformat()
    proposals = []
    if body.glucose_mg_dl is not None:
        proposals.append(ToolCall(name="record_glucose", arguments={
            "measured_at": measured_at, "value": body.glucose_mg_dl, "unit": "mg/dL", "context": "unknown",
        }))
    if body.bp_systolic is not None:
        proposals.append(ToolCall(name="record_blood_pressure", arguments={
            "measured_at": measured_at, "systolic": body.bp_systolic, "diastolic": body.bp_diastolic, "unit": "mmHg",
        }))
    if not proposals:
        raise HTTPException(422, "저장할 측정값을 입력해 주세요.")
    return {"proposals": [execute_tool(member_id, proposal) for proposal in proposals]}
