"""Trusted, versioned parser settings. Resolving a profile grants no access."""

from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal

from .pdf_layout import RegionKind

if TYPE_CHECKING:
    from .document_profiles import DocumentProfile


DOCUMENT_ID = "ada-easd-type2-diabetes-consensus-2026-diabetologia"
DOI = "10.1007/s00125-026-06855-7"
REFERENCES_START_PAGE = 39
PAGE_REVIEW_REASONS = MappingProxyType({
    **{page: "image_dominant" for page in (3, 11, 12, 21, 35)},
    **{page: "rotated_table_1" for page in range(6, 10)},
    13: "figure_3_caption_and_body",
    32: "mixed_figure_and_body",
    39: "references_boundary",
})


@dataclass(frozen=True)
class ParserProfile:
    profile_id: str
    config_version: str
    document_id: str
    edition_id: str
    language: Literal["ko", "en"]
    identifier_kind: Literal["doi", "electronic_isbn", "print_isbn"]
    identifier: str
    physical_page_count: int
    required_references_bookmark: tuple[str, int] | None
    page_review_reasons: tuple[tuple[int, str], ...]
    columns: Literal[1, 2] | None = None
    page_region_kinds: tuple[tuple[int, RegionKind], ...] = ()
    verified_source_url: str | None = None
    verified_source_sha256: str | None = None
    layout_preview: bool = False

    def classify_page(self, page_number: int) -> Literal["body", "visual_review", "references"]:
        if type(page_number) is not int or not 1 <= page_number <= self.physical_page_count:
            raise ValueError("Invalid physical page number")
        if self.required_references_bookmark and page_number >= self.required_references_bookmark[1]:
            return "references"
        if page_number in dict(self.page_review_reasons):
            return "visual_review"
        return "body"


ADA_EASD_PROFILE = ParserProfile(
    profile_id="ada-easd-diabetologia-2026",
    config_version="1",
    document_id=DOCUMENT_ID,
    edition_id=f"{DOCUMENT_ID}:vor-2026-10-02",
    language="en",
    identifier_kind="doi",
    identifier=DOI,
    physical_page_count=57,
    required_references_bookmark=("References", REFERENCES_START_PAGE),
    page_review_reasons=tuple(sorted(PAGE_REVIEW_REASONS.items())),
    columns=2,
    page_region_kinds=(
        *((page, "table") for page in range(6, 10)),
        *((page, "figure") for page in (3, 11, 12, 21, 35)),
    ),
)

# These two local editions were matched to WHO's publication records using the
# title and electronic ISBN printed on the copyright page. Pin the verified
# bytes because neither PDF exposes that ISBN in the supported metadata.
_WHO_2020 = ParserProfile(
    "who-activity-2020", "1", "who-physical-activity-sedentary-behaviour-2020",
    "who-physical-activity-sedentary-behaviour-2020:isbn-9789240015128",
    "en", "electronic_isbn", "978-92-4-001512-8", 104, None, (),
    verified_source_url="https://www.who.int/publications-detail-redirect/9789240015128",
    verified_source_sha256="50b66c44e7083cc3752849f301ae1d60d9360d511e34c0c948b39bdf6e13dc88",
    layout_preview=True,
)
_WHO_2023 = ParserProfile(
    "who-activity-toolkit-2023", "1", "who-physical-activity-older-people-toolkit-2023",
    "who-physical-activity-older-people-toolkit-2023:isbn-9789240076648",
    "en", "electronic_isbn", "978-92-4-007664-8", 40, ("References", 37), (),
    verified_source_url="https://www.who.int/publications/i/item/9789240076648",
    verified_source_sha256="1972c6b2c97a13571d8512e2dc20d412bed3f6dd947a692c5d328df6a25885dd",
    layout_preview=True,
)
_PROFILES = MappingProxyType({
    (profile.profile_id, profile.config_version): profile
    for profile in (ADA_EASD_PROFILE, _WHO_2020, _WHO_2023)
})


def resolve_parser_profile(document: "DocumentProfile") -> ParserProfile:
    """Resolve only an explicit, trusted setting bound to this catalog edition."""
    from .document_profiles import DocumentProfile

    if not isinstance(document, DocumentProfile) or document.source_kind != "pdf":
        raise ValueError("A PDF document profile is required")
    key = (document.parser_profile, document.parser_config_version)
    if any(type(value) is not str or not value for value in key) or key not in _PROFILES:
        raise ValueError("Missing or unregistered parser profile and version")
    profile = _PROFILES[key]
    identifier = getattr(document, profile.identifier_kind)
    if profile.identifier_kind == "doi" and isinstance(identifier, str):
        identifier = identifier.casefold()
    if (
        (document.document_id, document.edition_id, document.language, identifier)
        != (profile.document_id, profile.edition_id, profile.language, profile.identifier)
        or (profile.verified_source_sha256 is not None and (
            document.source_url != profile.verified_source_url
            or document.source_file_sha256 != profile.verified_source_sha256
        ))
        or (document.physical_page_count is not None and (
            type(document.physical_page_count) is not int
            or document.physical_page_count != profile.physical_page_count
        ))
    ):
        raise ValueError("Parser profile does not match the document edition")
    return profile
