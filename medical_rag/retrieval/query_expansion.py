"""Offline Korean terminology expansion for an approval-gated search backend."""

import re
import unicodedata
from dataclasses import dataclass
from typing import Protocol

from .corpus import ContextualSearchHit


_TOKENS = re.compile(r"[가-힣]+|[^\W_가-힣]+")
_PARTICLES = ("", "은", "는", "이", "가", "을", "를", "의", "에", "에서", "도", "과", "와", "으로", "로")
# English entries are search terms, not translations of a recommendation.
_TERMS = (
    (("지중해 식단", "지중해식 식단", "지중해식", "지중해 식사"), ("mediterranean",)),
    (("저탄수화물 식단", "저탄수화물", "저탄수 식단"), ("low-carbohydrate",)),
    (("케톤 식단", "케톤식", "키토 식단", "케토제닉"), ("ketogenic",)),
    (("연속 혈당 측정", "연속혈당측정", "연속 혈당 모니터링"), ("CGM", "continuous glucose monitoring")),
    (("자동 인슐린 전달", "자동인슐린전달"), ("AID", "automated insulin delivery")),
    (("저혈당",), ("hypoglycemia", "hypoglycaemia")),
    (("고혈당",), ("hyperglycemia", "hyperglycaemia")),
    (("고혈압",), ("hypertension",)),
    (("혈당",), ("glucose", "glycaemic", "glycemic")),
    (("노쇠",), ("frailty", "frail")),
    (("낙상 예방", "낙상예방"), ("falls",)),
    (("좌식 행동", "좌식행동"), ("sedentary",)),
    (("금연", "흡연"), ("smoking",)),
    (("행동 목표", "스마트 목표"), ("SMART",)),
    (("신체 활동", "신체활동"), ("physical activity",)),
    (("맞춤 상담", "맞춤형 상담", "개인별 상담", "운동 상담"), ("counselling", "counseling")),
)
_ALIASES = tuple(sorted(
    ((tuple(alias.split()), terms) for aliases, terms in _TERMS for alias in aliases),
    key=lambda item: -len(item[0]),
))


@dataclass(frozen=True)
class QueryPlan:
    original: str
    expansions: tuple[str, ...]

    @property
    def lexical_query(self) -> str:
        return " ".join((self.original, *self.expansions)).strip()


def expand_korean_query(query: str) -> QueryPlan:
    """Match whole Korean terms, preferring the longest phrase at each position."""
    words = _TOKENS.findall(unicodedata.normalize("NFKC", query))
    expansions: dict[str, None] = {}
    index = 0
    while index < len(words):
        for alias, terms in _ALIASES:
            window = words[index:index + len(alias)]
            if (
                len(window) == len(alias)
                and tuple(window[:-1]) == alias[:-1]
                and window[-1].startswith(alias[-1])
                and window[-1][len(alias[-1]):] in _PARTICLES
            ):
                expansions.update(dict.fromkeys(terms))
                index += len(alias)
                break
        else:
            index += 1
    return QueryPlan(query, tuple(expansions))


class ContextSearchBackend(Protocol):
    """Authorized retrieval boundary, also implementable by a future hybrid backend."""

    def search(self, query: str, top_k: int = 5) -> tuple[ContextualSearchHit, ...]: ...


class KoreanMedicalSearch:
    def __init__(self, backend: ContextSearchBackend) -> None:
        self._backend = backend

    def search(self, query: str, top_k: int = 5) -> tuple[ContextualSearchHit, ...]:
        return self._backend.search(expand_korean_query(query).lexical_query, top_k=top_k)
