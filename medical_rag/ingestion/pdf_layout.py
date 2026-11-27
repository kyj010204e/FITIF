"""Conservative layout hints with offsets into unchanged extracted text."""

import re
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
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


@dataclass(frozen=True)
class LayoutSpan:
    raw_start: int
    raw_end: int
    display_start: int
    display_end: int


@dataclass(frozen=True)
class LayoutPreview:
    text: str
    sha256: str
    spans: tuple[LayoutSpan, ...]
    unmapped_lines: tuple[int, ...]
    unmapped_raw_tokens: int
    column_bands: int
    regions: tuple[PdfRegion, ...]


def _layout_lines(layout: str) -> tuple[list[str], int]:
    """Group aligned side-by-side rows, leaving ambiguous bands in visual row order."""
    output = []
    band: list[tuple[str, str]] = []
    right_edge = 0
    columns = 0

    def flush() -> None:
        nonlocal columns
        if len(band) >= 2:
            output.extend(left for left, _ in band)
            output.extend(right for _, right in band)
            columns += 1
        elif band:
            output.append(" ".join(band[0]))
        band.clear()

    for line in layout.splitlines():
        if not line.strip():
            flush()
            continue
        parts = tuple(re.finditer(r"\S(?:.*?\S)?(?= {5,}|$)", line.rstrip()))
        if len(parts) != 2:
            flush()
            output.append(" ".join(line.split()))
            continue
        left, right = parts
        if band and abs(right.start() - right_edge) > 4:
            flush()
        right_edge = right.start()
        band.append((" ".join(left.group().split()), " ".join(right.group().split())))
    flush()
    return output, columns


def build_layout_preview(raw: str, layout: str, page_kind: RegionKind) -> LayoutPreview:
    """Map only uniquely matched token sequences to immutable raw offsets.

    Inserted line/word separators are display-only. The preview is never an
    approved extraction and does not replace the raw string or its offsets.
    """
    lines, columns = _layout_lines(layout)
    raw_tokens = tuple(re.finditer(r"\S+", raw))
    words = tuple(token.group() for token in raw_tokens)
    occurrences: dict[str, list[int]] = defaultdict(list)
    for i, word in enumerate(words):
        occurrences[word].append(i)
    display_tokens = [tuple(re.finditer(r"\S+", line)) for line in lines]
    candidates = []
    for display in display_tokens:
        wanted = tuple(token.group() for token in display)
        candidates.append([
            i for i in occurrences.get(wanted[0], ())
            if words[i:i + len(wanted)] == wanted
        ])
    mapped: dict[int, int] = {}
    consumed: set[int] = set()
    for i, starts in enumerate(candidates):
        if len(starts) == 1:
            positions = range(starts[0], starts[0] + len(display_tokens[i]))
            if not consumed.intersection(positions):
                mapped[i] = starts[0]
                consumed.update(positions)

    # Repeated grade lines can be anchored by the exact preceding or following
    # raw token sequence. Conflicting neighboring anchors leave the line unmapped.
    for i, starts in enumerate(candidates):
        if i in mapped or len(starts) < 2:
            continue
        count = len(display_tokens[i])
        neighbors = set()
        if i - 1 in mapped:
            neighbors.add(mapped[i - 1] + len(display_tokens[i - 1]))
        if i + 1 in mapped:
            neighbors.add(mapped[i + 1] - count)
        compatible = neighbors.intersection(starts)
        if len(compatible) == 1:
            start, = compatible
            positions = range(start, start + count)
            if not consumed.intersection(positions):
                mapped[i] = start
                consumed.update(positions)

    spans = []
    unmapped = []
    offset = 0
    for i, (line, display) in enumerate(zip(lines, display_tokens)):
        if i not in mapped:
            unmapped.append(i + 1)
        else:
            for position, token in enumerate(display, start=mapped[i]):
                original = raw_tokens[position]
                spans.append(LayoutSpan(original.start(), original.end(), offset + token.start(), offset + token.end()))
        offset += len(line) + 1
    text = "\n".join(lines)
    return LayoutPreview(text, sha256(text.encode("utf-8")).hexdigest(), tuple(spans),
                         tuple(unmapped), len(raw_tokens) - len(consumed), columns,
                         describe_regions(text, page_kind))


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
