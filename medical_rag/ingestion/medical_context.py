"""Reviewer-supplied medical applicability and exact companion evidence."""

from dataclasses import dataclass, fields
from enum import StrEnum
import re


FACT_DOMAINS = frozenset({"comorbidities", "treatment", "contraindications", "study_population", "limitations"})
DIABETES_TYPES = frozenset({"type_1", "type_2", "gestational", "other", "none"})
_CODE = re.compile(r"[a-z][a-z0-9_]*")


class EvidenceRole(StrEnum):
    DIRECT_RECOMMENDATION = "direct_recommendation"
    STUDY_RESULT = "study_result"
    SUPPORTING = "supporting"
    METHODOLOGY = "methodology"
    LIMITATION = "limitation"


def valid_code(value: object) -> bool:
    return isinstance(value, str) and _CODE.fullmatch(value) is not None


def valid_age(value: object) -> bool:
    return type(value) is int and 0 <= value <= 130


@dataclass(frozen=True)
class ContextRequirement:
    domain: str
    code: str
    present: bool = True

    def is_valid(self) -> bool:
        return isinstance(self.domain, str) and self.domain in FACT_DOMAINS and valid_code(self.code) and type(self.present) is bool


@dataclass(frozen=True)
class ApplicabilityRules:
    """Reviewer-attested structured coverage of the evidence's material conditions."""

    intents: frozenset[str]
    coverage_verified: bool = False
    min_age: int | None = None
    max_age: int | None = None
    diabetes_types: frozenset[str] = frozenset()
    requirements: tuple[ContextRequirement, ...] = ()

    def is_valid(self) -> bool:
        if (
            type(self.coverage_verified) is not bool
            or not isinstance(self.intents, frozenset)
            or not self.intents
            or not all(valid_code(code) for code in self.intents)
            or not isinstance(self.diabetes_types, frozenset)
            or not self.diabetes_types <= DIABETES_TYPES
            or any(value is not None and not valid_age(value) for value in (self.min_age, self.max_age))
            or (self.min_age is not None and self.max_age is not None and self.min_age > self.max_age)
            or not isinstance(self.requirements, tuple)
            or not all(isinstance(item, ContextRequirement) and item.is_valid() for item in self.requirements)
        ):
            return False
        seen = {}
        for item in self.requirements:
            key = (item.domain, item.code)
            if key in seen and seen[key] != item.present:
                return False
            seen[key] = item.present
        return True


@dataclass(frozen=True)
class MedicalContext:
    age: tuple[str, ...] = ()
    conditions: tuple[str, ...] = ()
    comorbidities: tuple[str, ...] = ()
    treatment: tuple[str, ...] = ()
    contraindications: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    evidence_grade: tuple[str, ...] = ()
    applicability: ApplicabilityRules | None = None
    evidence_role: EvidenceRole | None = None
    supplemental_intents: frozenset[str] = frozenset()

    def supports_primary_answer(self, intent: str | None) -> bool:
        """A reviewed companion may contribute context without satisfying a clause."""
        return (
            self.is_valid() and (intent is None or valid_code(intent))
            and intent not in self.supplemental_intents
            and self.evidence_role not in (EvidenceRole.SUPPORTING, EvidenceRole.LIMITATION)
        )

    def is_valid(self) -> bool:
        return all(
            isinstance(values, tuple)
            and all(isinstance(value, str) and value.strip() for value in values)
            for values in (getattr(self, field.name) for field in fields(self)
                           if field.name not in {"applicability", "evidence_role", "supplemental_intents"})
        ) and (
            self.applicability is None
            or isinstance(self.applicability, ApplicabilityRules) and self.applicability.is_valid()
        ) and (
            (self.evidence_role is None or isinstance(self.evidence_role, EvidenceRole))
            and isinstance(self.supplemental_intents, frozenset)
            and (not self.supplemental_intents or self.applicability is not None
                 and self.supplemental_intents <= self.applicability.intents)
        )


@dataclass(frozen=True)
class EvidenceRef:
    document_id: str
    version: str
    source_file_sha256: str
    pdf_page: int
    start: int
    end: int
    range_sha256: str
