"""Team check-in navigation, without database writes or medical generation."""
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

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

def explicit_action(text: str, context: HealthAction | None) -> HealthAction | None:
    text = text.rstrip(".!?。！？ ").strip()
    if context is not None and text in {"취소", "취소해 주세요", "그만할게요"}:
        return HealthAction(metric=context.metric, operation="cancel")
    if text in {"혈당 기록 보여 주세요", "혈당 조회", "혈당 기록 보기"}:
        return HealthAction(metric="glucose", operation="view", period="today")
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


def action_reply(action: HealthAction) -> dict:
    label = {"stress": "스트레스", "glucose": "혈당", "condition": "컨디션"}[action.metric]
    if action.operation == "cancel":
        return dict(answer=f"{label} 기록 입력을 취소했어요.", action=action.model_dump(exclude_none=True))
    if action.operation == "view":
        return dict(answer="혈당 기록 내역을 열게요.", action=action.model_dump(exclude_none=True))
    if action.value is None:
        if action.metric == "condition":
            return dict(answer="오늘 컨디션을 기록할 수 있도록 화면을 열게요.", action=action.model_dump(exclude_none=True))
        question = "오늘 스트레스는 몇 점이었어요?" if action.metric == "stress" else "혈당이 몇 mg/dL이었어요?"
        return dict(answer=question, action=action.model_dump(exclude_none=True))
    return dict(answer=f"{label} 기록 화면에서 입력값을 확인하고 저장해 주세요.", action=action.model_dump(exclude_none=True))
