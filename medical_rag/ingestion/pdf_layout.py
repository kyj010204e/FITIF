"""Conservative layout hints with offsets into unchanged extracted text."""

import re
from dataclasses import dataclass
from typing import Literal


RegionKind = Literal["body", "table", "figure", "caption", "footnote", "references", "unknown"]

_LABELS: tuple[tuple[RegionKind, re.Pattern[str]], ...] = (
    ("caption", re.compile(r"(?:Table|Fig(?:ure)?\.?|표|그림)\s+\d", re.IGNORECASE)),
    ("footnote", re.compile(r"(?:Footnotes?|각주)\s*[:：]", re.IGNORECASE)),
    ("references", re.compile(r"(?:References|참고문헌)\s*[:：]?\s*$", re.IGNORECASE)),
)


@dataclass(frozen=True)
class PdfRegion:
    kind: RegionKind
    start: int
    end: int


def describe_regions(text: str, page_kind: RegionKind) -> tuple[PdfRegion, ...]:
    """Mark configured page regions and recognizable labels as review hints.

    A caption label identifies only its own line. Its continuation and the
    scope of a footnote cannot be inferred safely from plain text.
    """
    if not text:
        return ()
    if page_kind != "body":
        return (PdfRegion(page_kind, 0, len(text)),)

    regions = []
    offset = 0
    kind: RegionKind = "body"
    for line in text.splitlines(keepends=True):
        end = offset + len(line)
        label = next((kind for kind, pattern in _LABELS if pattern.match(line.lstrip())), None)
        if label is not None:
            regions.append(PdfRegion(label, offset, end))
            kind = "references" if label == "references" else "unknown"
        elif regions and regions[-1].kind == kind:
            regions[-1] = PdfRegion(kind, regions[-1].start, end)
        else:
            regions.append(PdfRegion(kind, offset, end))
        offset = end
    return tuple(regions)
