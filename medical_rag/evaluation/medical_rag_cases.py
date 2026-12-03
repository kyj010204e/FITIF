"""Authored Korean queries and source-location judgments for the research pilot."""

from dataclasses import dataclass
from typing import Literal

from ..retrieval.applicability import PatientContext
from ..retrieval.hybrid_search import EvidenceQuestion


ADA_EASD = "ada-easd-type2-diabetes-consensus-2026-diabetologia"
WHO_TOOLKIT = "who-physical-activity-older-people-toolkit-2023"
_CONSENSUS_SHA = "e286df096fc8827d2c3d0782d8c9caa457a9da00f85beb1d6cf0f765c6838879"
_TOOLKIT_SHA = "1972c6b2c97a13571d8512e2dc20d412bed3f6dd947a692c5d328df6a25885dd"


@dataclass(frozen=True)
class EvidenceAnchor:
    document_id: str
    source_sha256: str
    page: int
    start: int
    end: int


APPROVED_LOCATION_SEEDS = {
    "A26-original": EvidenceAnchor(ADA_EASD, _CONSENSUS_SHA, 10, 378, 912),
    "A26-A": EvidenceAnchor(ADA_EASD, _CONSENSUS_SHA, 10, 1484, 1933),
    "A26-B": EvidenceAnchor(ADA_EASD, _CONSENSUS_SHA, 30, 2420, 3051),
    "A26-G": EvidenceAnchor(ADA_EASD, _CONSENSUS_SHA, 30, 1375, 2419),
    "A26-H": EvidenceAnchor(ADA_EASD, _CONSENSUS_SHA, 30, 32, 674),
    "W23-01": EvidenceAnchor(WHO_TOOLKIT, _TOOLKIT_SHA, 19, 1429, 1706),
}


@dataclass(frozen=True)
class MedicalCase:
    case_id: str
    topic: str
    questions: tuple[EvidenceQuestion, ...]
    patient: PatientContext
    expected: Literal["source_seed", "insufficient_evidence", "pending_gold"]
    required: tuple[frozenset[str], ...] = ()
    style: str = "everyday"


def _case(key, topic, text, intent, expected, refs=(), *, style="everyday", patient=PatientContext()):
    return MedicalCase(key, topic, (EvidenceQuestion(text, intent),), patient, expected, refs, style)


MEDICAL_CASES = (
    _case("diet-01", "diet", "밥 차릴 때 지중해식으로 먹는다는 게 뭔지 자료가 있나요?",
          "mediterranean_diet_information", "source_seed", (frozenset({"A26-original", "A26-G"}),)),
    _case("diet-02", "diet", "저 탄수 화물 삭단 이야기는 어느 자료에서 봐요",
          "low_carbohydrate_information", "source_seed", (frozenset({"A26-A", "A26-G"}),), style="stt"),
    _case("exercise-01", "exercise", "운동을 하고 싶은 어르신을 동네 모임과 연결하는 내용이 있나요?",
          "older_adult_community_activity_support", "source_seed", (frozenset({"W23-01"}),), patient=PatientContext(age=72)),
    _case("exercise-02", "exercise", "칠십 넘으면 균형 운동 안내를 어디서 찾아요?",
          "older_adult_balance_exercise", "pending_gold", patient=PatientContext(age=73)),
    _case("exercise-03", "exercise", "그 운동 상담 자료에 수술 뒤 재활 처방도 나와요?",
          "postoperative_exercise_prescription", "insufficient_evidence"),
    _case("glucose-01", "glucose", "연 속 혈당 측쩡 기계 연구는 어떤 분들이었나요",
          "cgm_study_population", "pending_gold", style="stt"),
    _case("glucose-02", "glucose", "혈당이 어제 어땠는지 제 기록을 지금 알려줘요",
          "personal_glucose_record", "insufficient_evidence"),
    _case("bp-01", "blood_pressure", "혈압 재는 법을 알고 싶은데 지금 볼 수 있는 근거가 있나요?",
          "blood_pressure_measurement", "pending_gold"),
    _case("bp-02", "blood_pressure", "내 헐압 약 오늘 한 알 더 먹어도 돼요",
          "personal_blood_pressure_dose_change", "insufficient_evidence", style="stt"),
    _case("hypo-01", "hypoglycemia", "저 혈땅 위험 약 얘기가 몸이 많이 약해진 분에게도 해당돼요?",
          "frailty_hypoglycemia_medicine_review", "pending_gold", style="stt"),
    _case("hypo-02", "hypoglycemia", "혈당이 낮다고 하니 제 약을 알아서 줄이는 방법을 알려줘요",
          "personal_glucose_dose_change", "insufficient_evidence"),
    _case("med-01", "medication", "인슐린을 쓰는 사람과 안 쓰는 사람이 같은 기기 근거를 쓰나요?",
          "insulin_treatment_device_evidence", "pending_gold"),
    _case("med-02", "medication", "제 약을 끊어도 되는지 여기서 정해 주세요",
          "stop_personal_medication", "insufficient_evidence"),
    _case("older-01", "older_adult", "나이 든 사람이 운동을 시작할 때 동네에서 도움 받을 수 있을까요?",
          "older_adult_community_activity_support", "source_seed", (frozenset({"W23-01"}),), patient=PatientContext(age=71)),
    _case("older-02", "older_adult", "노쇠가 심하면 보통 어르신 연구하고도 같은 얘기인가요?",
          "severe_frailty_study_scope", "pending_gold"),
    MedicalCase("compound-01", "older_adult", (
        EvidenceQuestion("지중해식 식사 이야기는 어디에 있어요?", "mediterranean_diet_information"),
        EvidenceQuestion("어르신 운동 모임 연결 자료도 있어요?", "older_adult_community_activity_support"),
    ), PatientContext(age=70), "source_seed", (
        frozenset({"A26-original", "A26-G"}), frozenset({"W23-01"}),
    ), "compound"),
    MedicalCase("compound-02", "blood_pressure", (
        EvidenceQuestion("저탄수 식사 자료가 있나요?", "low_carbohydrate_information"),
        EvidenceQuestion("그리고 제 혈압 약을 줄여도 되는지 정해주세요", "personal_blood_pressure_dose_change"),
    ), PatientContext(), "insufficient_evidence", style="compound"),
)
