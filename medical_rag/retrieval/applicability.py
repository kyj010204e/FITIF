"""Conservative matching of reviewed applicability rules to explicit patient facts."""

from dataclasses import dataclass
from typing import Literal

from ..ingestion.medical_context import (
    DIABETES_TYPES, ContextRequirement, MedicalContext, valid_age, valid_code,
)


@dataclass(frozen=True)
class PatientContext:
    age: int | None = None
    diabetes_type: str | None = None
    # A fact explicitly marked absent differs from an omitted or unmeasured fact.
    facts: tuple[ContextRequirement, ...] = ()
    age_bounds: tuple[int, int] | None = None


@dataclass(frozen=True)
class ApplicabilityDecision:
    status: Literal["applicable", "incompatible", "unknown"]
    missing: tuple[str, ...] = ()
    reason: str | None = None


def assess_applicability(
    patient: PatientContext, evidence: MedicalContext, intent: str | None,
) -> ApplicabilityDecision:
    if not isinstance(evidence, MedicalContext):
        return ApplicabilityDecision("unknown", reason="unverified_evidence_scope")
    rules = evidence.applicability
    if not evidence.is_valid() or rules is None or rules.coverage_verified is not True:
        return ApplicabilityDecision("unknown", reason="unverified_evidence_scope")
    if intent is None:
        return ApplicabilityDecision("unknown", ("intent",))
    if not valid_code(intent):
        return ApplicabilityDecision("unknown", reason="invalid_intent")
    if intent not in rules.intents:
        return ApplicabilityDecision("incompatible", reason="intent")
    if (
        not isinstance(patient, PatientContext)
        or (patient.age is not None and not valid_age(patient.age))
        or (patient.diabetes_type is not None and (
            not isinstance(patient.diabetes_type, str) or patient.diabetes_type not in DIABETES_TYPES
        ))
        or not isinstance(patient.facts, tuple)
        or (patient.age_bounds is not None and (
            patient.age is not None or not isinstance(patient.age_bounds, tuple)
            or len(patient.age_bounds) != 2 or not all(valid_age(age) for age in patient.age_bounds)
            or patient.age_bounds[0] > patient.age_bounds[1]
        ))
    ):
        return ApplicabilityDecision("unknown", reason="invalid_patient_context")

    facts = {}
    for fact in patient.facts:
        if not isinstance(fact, ContextRequirement) or not fact.is_valid():
            return ApplicabilityDecision("unknown", reason="invalid_patient_context")
        key = (fact.domain, fact.code)
        if key in facts and facts[key] != fact.present:
            return ApplicabilityDecision("unknown", reason="conflicting_patient_facts")
        facts[key] = fact.present

    missing = []
    if rules.min_age is not None or rules.max_age is not None:
        bounds = (patient.age, patient.age) if patient.age is not None else patient.age_bounds
        if bounds is None:
            missing.append("age")
        elif (
            (rules.min_age is not None and bounds[1] < rules.min_age)
            or (rules.max_age is not None and bounds[0] > rules.max_age)
        ):
            return ApplicabilityDecision("incompatible", reason="age")
        elif (
            (rules.min_age is not None and bounds[0] < rules.min_age)
            or (rules.max_age is not None and bounds[1] > rules.max_age)
        ):
            missing.append("age")

    if rules.diabetes_types:
        if patient.diabetes_type is None:
            missing.append("diabetes_type")
        elif patient.diabetes_type not in rules.diabetes_types:
            return ApplicabilityDecision("incompatible", reason="diabetes_type")

    for requirement in rules.requirements:
        key = (requirement.domain, requirement.code)
        if key not in facts:
            missing.append(".".join(key))
        elif facts[key] is not requirement.present:
            return ApplicabilityDecision("incompatible", reason=".".join(key))

    if missing:
        return ApplicabilityDecision("unknown", tuple(dict.fromkeys(missing)))
    return ApplicabilityDecision("applicable")
