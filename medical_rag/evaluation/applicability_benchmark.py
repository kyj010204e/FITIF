"""Evaluate the applicability gate using only authored, fictional evidence."""

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
from statistics import fmean
from time import perf_counter

from ..ingestion.medical_context import ApplicabilityRules, ContextRequirement, MedicalContext
from ..retrieval.applicability import PatientContext, assess_applicability
from ..retrieval.e5_embedder import E5SmallEmbedder
from ..retrieval.evidence_policy import INITIAL_E5_POLICY
from .evidence_benchmark import SyntheticRanker
from .independent_search_data import VALIDATION_PASSAGES, VALIDATION_QUERIES
from .search_benchmark import ranking_metrics


def scope(intent, **criteria):
    return MedicalContext(applicability=ApplicabilityRules(frozenset({intent}), True, **criteria))


def fact(domain, code, present=True):
    return ContextRequirement(domain, code, present)


@dataclass(frozen=True)
class Case:
    text: str
    intent: str
    patient: PatientContext
    relevant: frozenset[str]


_ORIENTATION = "orientation"
_MEETING = "records_meeting"
_STUDY = "study_summary"
_TYPE_2 = frozenset({"type_2"})
_TREATMENT = fact("treatment", "treatment_plan_a")
_COMORBIDITY = fact("comorbidities", "kidney_condition")
_NO_EXCLUSION = fact("contraindications", "program_exclusion", False)
_STUDY_GROUP = fact("study_population", "pilot_group_k")
_LOCAL_ONLY = fact("limitations", "local_program")

_CORPUS = {
    "older-ko": ("가상 푸른관 당뇨병 기기 오리엔테이션 등록은 65세 이상 2형 당뇨병 참가자를 받습니다.",
                 scope(_ORIENTATION, min_age=65, diabetes_types=_TYPE_2)),
    "older-en": ("Blue Hall diabetes device orientation registration is open to fictional participants aged 65 and over with type 2 diabetes.",
                 scope(_ORIENTATION, min_age=65, diabetes_types=_TYPE_2)),
    "adult-ko": ("가상 붉은관 기기 오리엔테이션 등록은 18세에서 64세까지 1형 당뇨병 참가자를 받습니다.",
                 scope(_ORIENTATION, min_age=18, max_age=64, diabetes_types=frozenset({"type_1"}))),
    "adult-en": ("Red Hall diabetes device orientation registration is for fictional attendees aged 18 through 64 with type 1 diabetes.",
                 scope(_ORIENTATION, min_age=18, max_age=64, diabetes_types=frozenset({"type_1"}))),
    "meeting-ko": ("가상 기록 모임 A는 신장 동반질환과 치료 계획 A가 기록된 참가자 중 프로그램 제외 조건이 없는 사람에게 열립니다.",
                   scope(_MEETING, requirements=(_COMORBIDITY, _TREATMENT, _NO_EXCLUSION))),
    "meeting-en": ("Fictional records meeting A is for participants with a recorded kidney condition and treatment plan A, with no program exclusion.",
                   scope(_MEETING, requirements=(_COMORBIDITY, _TREATMENT, _NO_EXCLUSION))),
    "study-ko": ("가상 시범 사업 K 요약은 K 연구 집단과 현지 프로그램에만 적용되는 참여 설문 결과입니다.",
                 scope(_STUDY, requirements=(_STUDY_GROUP, _LOCAL_ONLY))),
    "study-en": ("The fictional pilot K summary describes a participation survey limited to study group K and the local program.",
                 scope(_STUDY, requirements=(_STUDY_GROUP, _LOCAL_ONLY))),
    "unknown": ("The fictional pilot K participation survey has a separate summary with unverified eligibility and scope.",
                MedicalContext(limitations=("Scope has not been verified",))),
}

_YES_MEETING = PatientContext(facts=(_COMORBIDITY, _TREATMENT, _NO_EXCLUSION))
_YES_STUDY = PatientContext(facts=(_STUDY_GROUP, _LOCAL_ONLY))
_CASES = (
    Case("65세 어르신 2형 당뇨병 기기 등록 오리엔테이션", _ORIENTATION, PatientContext(65, "type_2"), frozenset({"older-ko", "older-en"})),
    Case("Type 2 diabetes device orientation registration for older attendees", _ORIENTATION, PatientContext(72, "type_2"), frozenset({"older-ko", "older-en"})),
    Case("붉은관 1형 당뇨병 기기 오리엔테이션 등록", _ORIENTATION, PatientContext(64, "type_1"), frozenset({"adult-ko", "adult-en"})),
    Case("Device orientation registration for an adult with type 1 diabetes", _ORIENTATION, PatientContext(36, "type_1"), frozenset({"adult-ko", "adult-en"})),
    Case("기기 오리엔테이션 등록 가능한가요", _ORIENTATION, PatientContext(diabetes_type="type_2"), frozenset()),
    Case("Diabetes device orientation registration for someone over 65", _ORIENTATION, PatientContext(age=68), frozenset()),
    Case("신장 동반질환과 계획 A 기록 모임 안내", _MEETING, _YES_MEETING, frozenset({"meeting-ko", "meeting-en"})),
    Case("Records meeting A for a person with the recorded kidney condition and treatment plan A", _MEETING, _YES_MEETING, frozenset({"meeting-ko", "meeting-en"})),
    Case("치료 계획 A와 신장 동반질환 기록 모임", _MEETING, PatientContext(facts=(_COMORBIDITY, _TREATMENT)), frozenset()),
    Case("Records meeting A with a known program exclusion", _MEETING, PatientContext(facts=(
        _COMORBIDITY, _TREATMENT, fact("contraindications", "program_exclusion"),
    )), frozenset()),
    Case("현지 프로그램의 시범 사업 K 참여 설문 요약", _STUDY, _YES_STUDY, frozenset({"study-ko", "study-en"})),
    Case("Participation survey summary for members of study group K in the local program", _STUDY, _YES_STUDY, frozenset({"study-ko", "study-en"})),
    Case("다른 연구 집단에 대한 시범 사업 K 요약", _STUDY, PatientContext(facts=(
        fact("study_population", "pilot_group_k", False), _LOCAL_ONLY,
    )), frozenset()),
    Case("Can the local pilot K survey apply to a non-local program?", _STUDY, PatientContext(facts=(
        _STUDY_GROUP, fact("limitations", "local_program", False),
    )), frozenset()),
)


_ADMIN_INTENTS = {
    "ride": "shuttle_booking", "walk": "adult_walking_enrollment", "interp": "interpreter_booking",
    "record": "device_return", "sensor": "exhibit_information", "meals": "meal_booking",
    "hearing": "receiver_loan", "guest": "parking_validation",
}
_WRONG_INTENTS = (
    "postoperative_rehabilitation", "pediatric_insulin_dosing", "allergy_treatment",
    "postoperative_rehabilitation", "pediatric_insulin_dosing", "patient_measurement_history",
)


def wrong_context_cases():
    cases = tuple(query for query in VALIDATION_QUERIES if query.kind == "wrong_context")
    return tuple((query.clauses[0], intent) for query, intent in zip(cases, _WRONG_INTENTS, strict=True))


def previous_false_returns(model):
    ranker = SyntheticRanker(VALIDATION_PASSAGES, model)
    decisions = []
    for query, intent in wrong_context_cases():
        ranked = INITIAL_E5_POLICY.rank(*ranker.candidates(query))[:5]
        accepted = [
            key for key, _ in ranked
            if assess_applicability(PatientContext(), scope(_ADMIN_INTENTS[key.rsplit("-", 1)[0]]), intent).status == "applicable"
        ]
        decisions.append((bool(ranked), bool(accepted)))
    return decisions


def evaluate(model):
    ranker = SyntheticRanker({key: text for key, (text, _) in _CORPUS.items()}, model)
    rankings, timings = {}, {}
    for gated in (False, True):
        started, latencies = [], []
        for case in _CASES:
            start = perf_counter()
            keys = [key for key, _ in INITIAL_E5_POLICY.rank(*ranker.candidates(case.text))[:5]]
            if gated:
                keys = [key for key in keys if assess_applicability(
                    case.patient, _CORPUS[key][1], case.intent,
                ).status == "applicable"]
            latencies.append(1000 * (perf_counter() - start))
            started.append(keys)
        rankings[gated] = started
        timings[gated] = {"mean_ms": fmean(latencies), "p95_ms": sorted(latencies)[(95 * len(latencies) + 99) // 100 - 1]}

    expected_true = sum(len(set(keys) & case.relevant) for keys, case in zip(rankings[False], _CASES, strict=True))
    report = {}
    for gated, label in ((False, "before"), (True, "after")):
        samples = list(zip(rankings[gated], (case.relevant for case in _CASES), strict=True))
        report[label] = ranking_metrics(samples, 5) | timings[gated] | {
            "queries_with_inappropriate_evidence": sum(bool(set(keys) - relevant) for keys, relevant in samples),
            "inappropriate_candidates": sum(len(set(keys) - relevant) for keys, relevant in samples),
            "returned_candidates": sum(len(keys) for keys, _ in samples),
            "blocked_relevant_candidates": expected_true - sum(len(set(keys) & relevant) for keys, relevant in samples),
            "retrieved_relevant_before_gate": expected_true,
        }
    return {"queries": len(_CASES), "passages": len(_CORPUS), "comparison": report,
            "previous_false_returns": previous_false_returns(model)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", required=True, type=Path)
    args = parser.parse_args()
    import torch

    torch.set_num_threads(4)
    print(json.dumps(evaluate(E5SmallEmbedder(args.model_dir)), indent=2))
