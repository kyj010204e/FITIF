"""Reviewer-supplied medical applicability and exact companion evidence."""

from dataclasses import dataclass, fields


@dataclass(frozen=True)
class MedicalContext:
    age: tuple[str, ...] = ()
    conditions: tuple[str, ...] = ()
    comorbidities: tuple[str, ...] = ()
    treatment: tuple[str, ...] = ()
    contraindications: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    evidence_grade: tuple[str, ...] = ()

    def is_valid(self) -> bool:
        return all(
            isinstance(values, tuple)
            and all(isinstance(value, str) and value.strip() for value in values)
            for values in (getattr(self, field.name) for field in fields(self))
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
