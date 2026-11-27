"""Reviewer-supplied medical applicability and exact companion evidence."""

from dataclasses import dataclass, fields
import re


FACT_DOMAINS = frozenset({"comorbidities", "treatment", "contraindications", "study_population", "limitations"})
DIABETES_TYPES = frozenset({"type_1", "type_2", "gestational", "other", "none"})
_CODE = re.compile(r"[a-z][a-z0-9_]*")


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

    def is_valid(self) -> bool:
        return all(
            isinstance(values, tuple)
            and all(isinstance(value, str) and value.strip() for value in values)
            for values in (getattr(self, field.name) for field in fields(self) if field.name != "applicability")
        ) and (
            self.applicability is None
            or isinstance(self.applicability, ApplicabilityRules) and self.applicability.is_valid()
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
