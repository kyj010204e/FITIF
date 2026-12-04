"""멀티모달 채팅(텍스트/음성/사진 OCR) LLM 구조화 추출 및 측정 기록 저장 제안 API."""

from datetime import date, datetime, timedelta, timezone
import json
import re
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from ..measurement_planner import input_disposition
from ..measurement_tools import ToolCall, execute_tool
from .auth import get_current_member, owned_member_id
from .gemma_chat import (ChatInput, URGENT, _invalid_json_constant, _unique_json_object, call_ollama, chat)

router = APIRouter(prefix="/api/chat/multimodal", tags=["Multimodal Chat DB"])
KST = timezone(timedelta(hours=9))
_ENTRY = re.compile(
    r"혈당\s*(?:이|은|을)?\s*\d|혈압\s*(?:이|은|을)?\s*\d|mg\s*/\s*dL|mm\s*Hg|"
    r"(?:먹었|복용했|복약했|식사했|식단.{0,12}기록)", re.I
)
_READ = re.compile(r"조회|보여|통계|내역|평균")
_ADVICE = re.compile(r"해도\s*(?:돼|되|괜찮)|정상|위험|원인|진단|치료|권고|어떻게|"
                     r"어때|부작용|용량|약.{0,12}(?:늘려|줄여|바꿔|끊어)")
_GLUCOSE = re.compile(r"(?<![\d.\-+])([0-9]{1,4}(?:\.[0-9]+)?)\s*mg\s*/\s*dL(?![A-Za-z0-9_])", re.I)
_PRESSURE = re.compile(r"(?<![\d.\-+])([0-9]{1,3})\s*[/에]\s*([0-9]{1,3})\s*mm\s*Hg(?![A-Za-z0-9_])", re.I)
_SYSTOLIC = re.compile(r"(?:혈압|수축기|최고)\s*(?:은|는|이|가)?\s*([0-9]{1,3})(?![0-9.])(?!(?:\s*[/에]\s*\d))")
_DIASTOLIC = re.compile(r"(?:이완기|최저)\s*(?:은|는|이|가)?\s*([0-9]{1,3})(?![0-9.])")
_INDIRECT_READING = re.compile(
    r"(?:잰|쟀|재\s*(?:봤|보니|보고))[^!\n?]{0,42}"
    r"(?:[0-9]+|[일이삼사오육칠팔구십백천]+)\s*(?:이|가|이었|였|나왔|나오)"
)
_SPOKEN_READING = re.compile(r"(?:혈당|혈압)\s*[이가은는,:]?\s*[일이삼사오육칠팔구십백천]*[십백천][일이삼사오육칠팔구십백천]*")
_OTHER_PERSON_READING = re.compile(
    r"(?:남편|아내|어머니|아버지|엄마|아들|딸|보호자)(?:이|가|의|는|은|\s)"
    r"[^.!?\n]{0,12}(?:혈당|혈압|측정값|수치)"
)
_CORRECTION = re.compile(r"(?:^|[.!?…]\s*|,\s*)아니(?:지|요)?(?:[,\s]|$)|정정|잘못\s*(?:봤|말했)|다시\s*보니까")
_INTENTS = ("extract", "merge_update", "commit_pending", "cancel_pending", "chat")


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

    content = call_ollama([{"role": "system", "content": system_prompt},
                           {"role": "user", "content": user_payload}], response_format="json")
    try:
        parsed = json.loads(content, object_pairs_hook=_unique_json_object, parse_constant=_invalid_json_constant)
        if (not isinstance(parsed, dict) or parsed.get("intent") not in _INTENTS
                or not isinstance(parsed.get("extracted"), dict)):
            raise ValueError("Unknown draft intent")
        ext = ExtractedDraft.model_validate(parsed["extracted"])
    except (ValueError, RecursionError):
        raise HTTPException(502, "추출한 기록 형식을 확인하지 못했어요.") from None
    return {"intent": parsed["intent"], "extracted": ext.model_dump()}


def _ground_measurements(text, previous, draft):
    """Keep explicitly stated readings and unchanged values from a prior draft."""
    baseline = previous or ExtractedDraft()
    glucose = {float(value) for value in _GLUCOSE.findall(text)}
    if draft.glucose_mg_dl not in glucose and draft.glucose_mg_dl != baseline.glucose_mg_dl:
        draft.glucose_mg_dl = None
    pressure = {tuple(map(int, pair)) for pair in _PRESSURE.findall(text)}
    pair = (draft.bp_systolic, draft.bp_diastolic)
    if not pressure:
        stated_systolic = {int(value) for value in _SYSTOLIC.findall(text)}
        stated_diastolic = {int(value) for value in _DIASTOLIC.findall(text)}
        if draft.bp_systolic in stated_systolic and draft.bp_diastolic not in stated_diastolic:
            draft.bp_diastolic = None
        if (draft.bp_systolic in stated_systolic or draft.bp_systolic == baseline.bp_systolic) and (
            draft.bp_diastolic is None or draft.bp_diastolic in stated_diastolic
        ):
            return draft
    if pair not in pressure and pair != (baseline.bp_systolic, baseline.bp_diastolic):
        draft.bp_systolic = draft.bp_diastolic = None
    return draft


@router.post("/parse")
def parse_multimodal_entry(
    body: ParseInput,
    request: Request,
    response: Response,
    member: dict = Depends(get_current_member),
) -> dict[str, Any]:
    owned_member_id(member)
    response.headers["Cache-Control"] = "no-store"
    combined = body.text.strip()
    if body.ocr_text and body.ocr_text.strip():
        combined += "\n[첨부 이미지 OCR 추출 원문]\n" + body.ocr_text.strip()

    urgent = URGENT.search(body.text)
    today = datetime.now(KST).date()
    record_date = body.target_date or today
    if record_date > today and not urgent:
        raise HTTPException(422, "미래 날짜에는 기록할 수 없어요.")
    base = {
        "record_date": record_date.isoformat(),
        "source_channel": body.source_channel,
    }
    is_recording = body.ocr_text or body.pending_draft or _ENTRY.search(combined)
    bypass_draft = urgent or _ADVICE.search(body.text) or _READ.search(body.text)
    # Do not offer a stale or guessed reading when ownership or the current value is unclear.
    if not bypass_draft:
        disposition = input_disposition(body.text)
        notice = None
        if disposition == "other_owner" or _OTHER_PERSON_READING.search(body.text):
            notice = "로그인한 회원 본인의 기록만 저장할 수 있어요."
        elif disposition == "cancelled":
            return base | {"intent": "cancel_pending", "assistant_reply": "기록 초안을 취소했어요.",
                           "missing_fields": [], "extracted": ExtractedDraft().model_dump()}
        elif (disposition == "clarification_required" or _SPOKEN_READING.search(body.text)
              or not is_recording and _INDIRECT_READING.search(body.text)
              or is_recording and (_CORRECTION.search(body.text)
                                   or len(set(_GLUCOSE.findall(combined))) > 1
                                   or len(set(_PRESSURE.findall(combined))) > 1)):
            notice = "어떤 항목인지와 최종 측정값·단위를 다시 말씀해 주시겠어요?"
        if notice:
            return base | {"intent": "extract", "assistant_reply": notice, "missing_fields": [],
                           "extracted": ExtractedDraft().model_dump()}
    if bypass_draft or not is_recording:
        result = {"intent": "chat"}
    else:
        previous = body.pending_draft.model_dump() if body.pending_draft else None
        result = analyze_with_llm(combined, previous)
    if result["intent"] == "chat":
        start = urgent.start() if urgent else 0
        reply = chat(ChatInput(messages=[{"role": "user", "content": body.text[start:start + 2500]}],
                               use_health_tools=bool(_READ.search(body.text))), request, response, member)
        return base | reply | {"intent": "chat", "assistant_reply": reply["answer"],
                               "extracted": ExtractedDraft().model_dump()}
    draft = _ground_measurements(combined, body.pending_draft,
                                 ExtractedDraft.model_validate(result["extracted"]))
    if result["intent"] == "cancel_pending":
        draft = ExtractedDraft()
        notice = "기록 초안을 취소했어요."
    elif any(value is not None for value in (draft.glucose_mg_dl, draft.bp_systolic, draft.bp_diastolic)):
        notice = "측정값·단위·시각을 확인한 뒤 별도로 저장해 주세요."
    else:
        notice = "측정값과 단위를 다시 확인해 주세요."
    if draft.diet or draft.medications:
        notice += " 식단과 약품명은 초안에만 표시되며 저장되지 않습니다."
    missing = []
    if draft.bp_systolic is not None and draft.bp_diastolic is None:
        missing = ["bp_diastolic"]
    elif draft.bp_systolic is None and draft.bp_diastolic is not None:
        missing = ["bp_systolic"]
    return base | {"intent": result["intent"], "assistant_reply": notice,
                   "missing_fields": missing, "extracted": draft.model_dump()}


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
