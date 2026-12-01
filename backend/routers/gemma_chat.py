"""로그인한 FITIF 사용자의 대화를 환경변수로 지정한 Gemma에 전달한다."""

import json
import os
import re
from typing import Annotated, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi import Request as APIRequest
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

from .auth import get_current_member

router = APIRouter(prefix="/api/chat", tags=["Gemma chat"])
ollama = build_opener(ProxyHandler({}))
SYSTEM_MESSAGE = """
너는 FITIF의 한국어 대화 도우미야. 이전 대화와 현재 작업을 보고 최신 발화의 decision을 먼저 선택해.
- stress_record: 오늘 스트레스 기록 시작 또는 진행 중인 스트레스 점수 입력·정정.
- condition_record: 오늘 컨디션이나 몸 상태를 기록하려는 요청. 단순히 몸 상태를 말하거나 건강에 대해 질문하면 chat을 사용해.
- glucose_record: 혈당 기록 시작 또는 진행 중인 혈당 수치 입력·정정.
- glucose_view: 혈당 기록 조회. period는 today, 3days, 7days, all 중 하나로 정해.
- cancel: 현재 진행 중인 기록 입력 취소.
- clarify: 항목, 값의 단위, 날짜나 의도가 불분명해 질문이 필요함.
- unsupported: 연결되지 않은 기능, 기존 기록의 수정·삭제, 지원하지 않는 날짜의 요청.
- chat: 그 외의 일상 대화나 일반 질문.
기록 시작 자체가 실행할 동작이야. 아직 수치가 없으면 record 결정을 내리고 value만 null로 둬.
기록 중에는 짧은 값이나 정정도 같은 항목에 적용해. 다른 항목이 명시되면 해당 항목을 우선해.
스트레스와 컨디션은 오늘 1~5 정수, 혈당은 mg/dL 단위야. 사용자가 주지 않은 값이나 단위를 추측하지 마.
현재 작업 없이 수치만 말했거나 단위가 불확실하면 clarify를 사용해. 화제가 바뀌면 새 발화 의도를 우선해.
glucose_view에서 기간을 말하지 않으면 today를 사용해. 지원하지 않는 기간은 unsupported로 응답해.
화면 동작의 응답 문구는 서버가 작성해. chat, clarify, unsupported에만 한국어 answer를 작성해.
기록이 저장됐다거나 조회 결과를 읽었다고 답하지 마. 진단이나 약 복용 변경을 지시하지 마.

응답은 JSON 객체 하나로만 반환해. 코드 블록, 해설, 쉼표로 나열한 값은 쓰지 마.
decision, value, period, answer 네 키를 항상 포함하고, 사용하지 않는 값은 null로 둬.
답변을 쓰는 decision은 chat, clarify, unsupported이고 화면 동작의 answer는 null이야.

JSON 응답 예시 (입력 → 응답)
"안녕" → {"decision":"chat","value":null,"period":null,"answer":"안녕하세요! 무엇을 도와드릴까요?"}
"혈당조회" → {"decision":"glucose_view","value":null,"period":"today","answer":null}
"최근 일주일 혈당 기록을 보여 줘" → {"decision":"glucose_view","value":null,"period":"7days","answer":null}
"스트레스 기록 시작해 줘" → {"decision":"stress_record","value":null,"period":null,"answer":null}
"오늘 몸 상태 좀 남겨둘래" → {"decision":"condition_record","value":null,"period":null,"answer":null}
"오늘 컨디션 4점으로 기록할래" → {"decision":"condition_record","value":4,"period":null,"answer":null}
스트레스 기록 중 + "응 오늘은 2점" → {"decision":"stress_record","value":2,"period":null,"answer":null}
스트레스 기록 중 + "두 점 말고 세 점으로" → {"decision":"stress_record","value":3,"period":null,"answer":null}
현재 작업 없음 + "2점" → {"decision":"clarify","value":null,"period":null,"answer":"어떤 항목을 기록할까요?"}
""".strip()

# 기능을 직접 지정한 짧은 시작 명령과, 이미 열려 있는 초안의 짧은 수치 응답을 우선 처리한다.
RECORD_REQUEST = re.compile(
    r"(스트레스|혈당|컨디션|몸\s*상태)(?:를|을)?\s*(?:기록|저장)\s*(?:하자|할래|해\s*(?:줘(?:요)?|주세요)|ㄱ)?"
)
STRESS_VALUE = re.compile(
    r"(?:(?:응|네|아니(?:다|야|요)?)[,\s]+)?(?:오늘(?:은)?\s*)?"
    r"(?:(?:[1-5]|한|두|세|네|다섯)\s*점\s*말고\s*)?"
    r"([1-5]|한|두|세|네|다섯)\s*(점)?"
    r"(?:\s*(?:이야|이에요|입니다|이요|으로|로))?(?:\s*오늘(?:은)?)?"
)
STRESS_WORDS = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5}
GLUCOSE_VALUE = re.compile(r"(\d{1,4}(?:\.\d)?)(?:\s*mg\s*/\s*dL)?", re.IGNORECASE)


class HealthAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric: Literal["stress", "glucose", "condition"]
    operation: Literal["record", "view", "cancel"]
    value: Annotated[float, Field(strict=True, gt=0, le=1000, allow_inf_nan=False)] | None = None
    period: Literal["today", "3days", "7days", "all"] | None = None

    @model_validator(mode="after")
    def validate_fields(self):
        if self.operation == "view":
            if self.metric != "glucose" or self.value is not None or self.period is None:
                raise ValueError("invalid view")
        elif self.operation == "cancel":
            if self.value is not None or self.period is not None:
                raise ValueError("invalid cancellation")
        elif self.period is not None:
            raise ValueError("record does not accept a report period")
        elif self.value is not None:
            if self.metric in {"stress", "condition"} and (not self.value.is_integer() or self.value > 5):
                raise ValueError("invalid check-in score")
            if self.metric == "glucose" and round(self.value, 1) != self.value:
                raise ValueError("invalid glucose precision")
        return self


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2500)]


class ChatInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    messages: Annotated[list[ChatMessage], Field(min_length=1, max_length=11)]
    context: HealthAction | None = None


class ChatOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2500)]
    action: HealthAction | None


class ModelDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["stress_record", "condition_record", "glucose_record", "glucose_view", "cancel", "clarify", "unsupported", "chat"]
    value: Annotated[float, Field(strict=True, allow_inf_nan=False)] | None
    period: Literal["today", "3days", "7days", "all"] | None
    answer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2500)] | None


OUTPUT_SCHEMA = ModelDecision.model_json_schema()


def explicit_action(text: str, context: HealthAction | None) -> HealthAction | None:
    text = text.rstrip(".!?。！？ ").strip()
    if match := RECORD_REQUEST.fullmatch(text):
        metric = {"스트레스": "stress", "혈당": "glucose"}.get(match[1], "condition")
        return HealthAction(metric=metric, operation="record")
    if context is None or context.operation != "record":
        return None
    if context.metric in {"stress", "condition"} and (match := STRESS_VALUE.fullmatch(text)):
        score = match[1]
        if score in STRESS_WORDS and not match[2]:
            return None
        value = STRESS_WORDS[score] if score in STRESS_WORDS else int(score)
        return HealthAction(metric=context.metric, operation="record", value=value)
    if context.metric == "glucose" and (match := GLUCOSE_VALUE.fullmatch(text)):
        value = float(match[1])
        if 0 < value <= 1000:
            return HealthAction(metric="glucose", operation="record", value=value)
    return None


def get_chat_output(message: object, context: HealthAction | None) -> ChatOutput:
    content = message.get("content") if isinstance(message, dict) else None
    try:
        output = ModelDecision.model_validate_json(content) if isinstance(content, str) else None
        if output:
            match output.decision:
                case "stress_record" | "glucose_record" | "condition_record":
                    metric = output.decision.removesuffix("_record")
                    action = HealthAction(metric=metric, operation="record", value=output.value)
                case "glucose_view":
                    action = HealthAction(metric="glucose", operation="view", period=output.period or "today")
                case "cancel":
                    if context is None or context.operation != "record":
                        return ChatOutput(answer="현재 취소할 기록 입력이 없어요.", action=None)
                    action = HealthAction(metric=context.metric, operation="cancel")
                case _:
                    if output.answer:
                        return ChatOutput(answer=output.answer, action=None)
                    return ChatOutput(answer="어떤 항목을 조회하거나 기록할지 말씀해 주세요.", action=None)
            return action_reply(action)
    except ValidationError:
        pass
    return ChatOutput(answer="어떤 항목을 조회하거나 기록할지 다시 말씀해 주세요.", action=None)


def action_reply(action: HealthAction) -> ChatOutput:
    label = {"stress": "스트레스", "glucose": "혈당", "condition": "컨디션"}[action.metric]
    if action.operation == "cancel":
        return ChatOutput(answer=f"{label} 기록 입력을 취소했어요.", action=action)
    if action.operation == "view":
        return ChatOutput(answer="혈당 기록 내역을 열게요.", action=action)
    if action.value is None:
        if action.metric == "condition":
            return ChatOutput(answer="오늘 컨디션을 기록할 수 있도록 화면을 열게요.", action=action)
        question = "오늘 스트레스는 몇 점이었어요?" if action.metric == "stress" else "혈당이 몇 mg/dL이었어요?"
        return ChatOutput(answer=question, action=action)
    return ChatOutput(answer=f"{label} 기록 화면에서 입력값을 확인하고 저장해 주세요.", action=action)


def ollama_endpoint() -> str:
    base = os.environ.get("FITIF_OLLAMA_URL", "http://127.0.0.1:11434")
    try:
        candidate = urlsplit(base)
        if (
            candidate.scheme == "http" and candidate.hostname in {"127.0.0.1", "localhost", "::1"}
            and not candidate.username and not candidate.password
            and candidate.path in {"", "/"} and not candidate.query and not candidate.fragment
            and candidate.port is not None
        ):
            return base.rstrip("/") + "/api/chat"
    except ValueError:
        pass
    raise HTTPException(503, "Gemma 연결 설정을 확인해 주세요.")


@router.post("", dependencies=[Depends(get_current_member)], response_model_exclude_none=True)
def chat(payload: ChatInput, response: Response, request: APIRequest) -> ChatOutput:
    result = build_chat_reply(payload, response)
    if result.action is not None:
        action = result.action
        operation = "record_draft" if action.operation == "record" else action.operation
        request.state.audit_operation = f"{action.metric}.{operation}"
    return result


def build_chat_reply(payload: ChatInput, response: Response) -> ChatOutput:
    if payload.messages[-1].role != "user":
        raise HTTPException(422, "마지막 메시지는 질문이어야 해요.")
    # 현재 초안이 있는 경우에만 짧은 숫자를 해당 기록값으로 사용한다.
    context = payload.context if payload.context and payload.context.operation != "cancel" else None
    response.headers["Cache-Control"] = "no-store"
    if action := explicit_action(payload.messages[-1].content, context):
        return action_reply(action)

    model = os.environ.get("FITIF_GEMMA_MODEL", "").strip()
    if not model:
        raise HTTPException(503, "3060 백엔드에 Gemma 모델 이름을 설정해 주세요.")

    # 모델 서버는 로컬 주소 또는 루프백 SSH 터널로 연결한다.
    context_json = context.model_dump_json(exclude_none=True) if context else "null"
    system = f"{SYSTEM_MESSAGE}\n현재 작업: {context_json}"
    incoming = [{"role": "system", "content": system}]
    incoming.extend(message.model_dump() for message in payload.messages)
    body = {
        "model": model,
        "messages": incoming,
        "format": OUTPUT_SCHEMA,
        "stream": False,
        "think": False,
        "keep_alive": 0,
        "options": {"num_ctx": 4096, "num_predict": 384, "temperature": 0},
    }
    request = Request(
        ollama_endpoint(),
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with ollama.open(request, timeout=120) as result:
            data = json.load(result)
    except HTTPError as error:
        with error:
            if error.code == 404:
                raise HTTPException(503, "설정한 Gemma 모델을 Ollama에서 찾지 못했어요.") from None
        raise HTTPException(502, "Gemma가 답변을 생성하지 못했어요. Ollama 서버 로그를 확인해 주세요.") from None
    except TimeoutError:
        raise HTTPException(504, "Gemma 응답 시간이 초과됐어요.") from None
    except URLError as error:
        if isinstance(error.reason, TimeoutError):
            raise HTTPException(504, "Gemma 응답 시간이 초과됐어요.") from None
        raise HTTPException(503, "Gemma 서버에 연결할 수 없어요.") from None
    except OSError:
        raise HTTPException(503, "Gemma 서버에 연결할 수 없어요.") from None
    except ValueError:
        raise HTTPException(502, "Gemma 응답을 읽을 수 없어요.") from None

    message = data.get("message") if isinstance(data, dict) else None
    return get_chat_output(message, context)
