"""In-memory preprocessing and dry-run split planning for AI-Hub 71703."""

from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
import json
from math import ceil
from pathlib import PurePosixPath
import re
import unicodedata

from .audit_aihub_71703 import DETECTORS, histogram_bin, normalized, speaker_proxy


PRIVATE_PATTERNS = {
    **{name: DETECTORS[name] for name in ("phone_like", "national_id_like", "email_like")},
    "phone_other": re.compile(r"(?<!\d)(?:\+82[ .-]?|0)(?:2|[3-6]\d|70|50\d|10)[ .-]?\d{3,4}[ .-]?\d{4}(?!\d)"),
    "name": re.compile(r"(?:성함|이름|실명)(?:은|는|이|을|:)?\s*[가-힣]{2,5}|[가-힣]{2,4}\s*(?:씨|님)(?:[께의이가은는을를]|\s|$)"),
    "address": re.compile(r"[가-힣0-9]+(?:대로|번길|로|길)\s*\d+(?:-\d+)?|\d{1,4}\s*동\s*\d{1,4}\s*호"),
    "identifying_event": re.compile(r"(?:19|20)\d{2}\s*년?\s*[./-]?\s*\d{1,2}\s*월?\s*[./-]?\s*\d{1,2}\s*일?.{0,36}(?:사고|사망|실종|체포|장례|수상)"),
    "health": re.compile(r"당뇨|고혈압|치매|암\s*(?:진단|치료|수술)|진단\s*받|투병|입원|수술|우울증|복용|정신과|장애\s*판정"),
}


@dataclass(frozen=True)
class Turn:
    role: str
    segments: tuple[str, ...]
    slots: tuple[int, ...]


@dataclass(frozen=True, repr=False)
class Record:
    key: str
    speaker_group: str | None
    age_band: str
    topic: str
    turns: tuple[Turn, ...]
    quarantine: tuple[str, ...]
    dialogue_signals: tuple[str, str] = ("unknown", "unknown")


def clean_text(text):
    """Normalize encoding and whitespace while keeping wording and transcriber symbols."""
    if type(text) is not str:
        raise ValueError("A QA slot must contain text or null")
    text = unicodedata.normalize("NFC", text)
    if any(unicodedata.category(char) in {"Cf", "Cs"} or
           (unicodedata.category(char) == "Cc" and char not in "\r\n\t") for char in text):
        raise ValueError("Unsupported control character in QA")
    return " ".join(text.split())


def reconstruct(qa):
    """Merge consecutive role segments across empty slots, preserving slot provenance."""
    if type(qa) is not list:
        raise ValueError("QA must be an array")
    runs = []
    for index, slot in enumerate(qa):
        if type(slot) is not dict or slot.keys() - {"question", "answer"}:
            raise ValueError("Unexpected QA fields")
        for field, role in (("question", "interviewer"), ("answer", "narrator")):
            value = slot.get(field)
            text = clean_text(value) if value is not None else ""
            if not text:
                continue
            if not runs or runs[-1][0] != role:
                runs.append((role, [], []))
            runs[-1][1].append(text)
            runs[-1][2].append(index)
    return tuple(Turn(role, tuple(segments), tuple(slots)) for role, segments, slots in runs)


def privacy_flags(text):
    scan = unicodedata.normalize("NFKC", text)
    return {reason for reason, pattern in PRIVATE_PATTERNS.items() if pattern.search(scan)}


def _paired_speaker_prefix(row):
    """Check the exporter's paired references before using its unverified teller token."""
    audio, text, keyword = (row.get(key) for key in ("audioFile", "textFile", "keyword"))
    if not all(type(value) is str and value for value in (audio, text, keyword)):
        return None
    if any("/" in name or "\\" in name for name in (audio, text)):
        return None
    audio_path, text_path = PurePosixPath(audio), PurePosixPath(text)
    if (audio_path.suffix.lower() != ".wav" or text_path.suffix.lower() != ".txt"
            or audio_path.stem != text_path.stem):
        return None
    return speaker_proxy(row)


def prepare(record_key, row, *, topic):
    """Use an opaque caller-supplied key and a catalog topic, without exporting teller metadata."""
    if type(record_key) is not str or not record_key or type(topic) is not str or not topic or type(row) is not dict:
        raise ValueError("Invalid record metadata")
    turns = reconstruct(row.get("qa"))
    teller = row.get("teller")
    if teller is not None and (type(teller) is not list or len(teller) > 1
                               or (teller and type(teller[0]) is not dict)):
        raise ValueError("Unresolved teller metadata")
    age_band = histogram_bin(teller[0].get("나이") if teller else None)
    prefix = _paired_speaker_prefix(row)
    # Conservatively group the numeric prefix even when the session-like suffix differs.
    group = prefix.split("_")[0] if prefix else None
    flags = privacy_flags(" ".join(segment for turn in turns for segment in turn.segments))
    if not group:
        flags.add("unconfirmed_group_key")
    if not any(turn.role == "narrator" for turn in turns):
        flags.add("no_narration")
    labels = row.get("label_2")
    block = labels[0] if type(labels) is list and len(labels) == 1 and type(labels[0]) is dict else {}
    signals = tuple(
        str(block[key]) if type(block.get(key)) is int and block[key] in (0, 1) else "unknown"
        for key in ("대화자역할(공감)", "대화자역할(질문)")
    )
    return Record(record_key, group, age_band, topic, turns, tuple(sorted(flags)), signals)


def _transcript(record):
    return tuple((turn.role, normalized(" ".join(turn.segments))) for turn in record.turns)


def _shingles(text):
    return {text[i:i + 5] for i in range(len(text) - 4)}


def plan_splits(records, *, seed, near_threshold=Fraction(4, 5)):
    """Return provisional connected-component splits and quarantine flags, never an approval."""
    records = sorted(records, key=lambda row: row.key)
    if len({row.key for row in records}) != len(records):
        raise ValueError("Duplicate opaque record key")
    threshold = Fraction(str(near_threshold))
    if not 0 < threshold <= 1:
        raise ValueError("Invalid near-duplicate threshold")
    parent = list(range(len(records)))
    size = [1] * len(records)

    def root(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left, right):
        left, right = root(left), root(right)
        if left != right:
            if size[left] < size[right]:
                left, right = right, left
            parent[right] = left
            size[left] += size[right]

    group_index, exact_index, postings = {}, {}, defaultdict(list)
    signatures, frequencies = [], Counter()
    transcript_pairs = []
    observed_narration = set()
    for row in records:
        transcript = _transcript(row)
        narration = " ".join(text for role, text in transcript if role == "narrator")
        digests = [("narrator", sha256(narration.encode()).digest())] if narration else []
        if transcript:
            digests.append(("all", sha256(json.dumps(transcript, ensure_ascii=False).encode()).digest()))
        transcript_pairs.append(digests)
        # Exact copies already join via the narration digest and need no duplicate index entries.
        narration_digest = digests[0][1] if narration else None
        features = _shingles(narration) if narration_digest not in observed_narration else set()
        observed_narration.add(narration_digest)
        signatures.append(features)
        frequencies.update(features)

    for i, record in enumerate(records):
        if record.speaker_group:
            union(i, group_index.setdefault(record.speaker_group, i))
        for digest in transcript_pairs[i]:
            union(i, exact_index.setdefault(digest, i))
        features = signatures[i]
        if not features:
            continue
        # With common ordering, any pair meeting Jaccard must share a prefix token.
        length = len(features)
        prefix = sorted(features, key=lambda token: (frequencies[token], token))[:length - ceil(threshold * length) + 1]
        peers = {j for token in prefix for j in postings[token]}
        for j in peers:
            other = signatures[j]
            if min(length, len(other)) < threshold * max(length, len(other)) or root(i) == root(j):
                continue
            intersection = len(features & other)
            if intersection >= threshold * (length + len(other) - intersection):
                union(i, j)
        for token in prefix:
            postings[token].append(i)

    groups = defaultdict(list)
    for i, record in enumerate(records):
        groups[root(i)].append(record)
    assignments = {}
    for members in groups.values():
        group_key = members[0].key
        digest = sha256(json.dumps([seed, group_key], ensure_ascii=False).encode()).digest()
        bucket = int.from_bytes(digest[:8], "big") % 100
        split = "train" if bucket < 80 else "validation" if bucket < 90 else "test"
        unknown = any(not row.speaker_group for row in members)
        for row in members:
            reasons = set(row.quarantine)
            if unknown:
                reasons.add("unresolved_speaker_component")
            assignments[row.key] = (group_key, "quarantine" if reasons else split, tuple(sorted(reasons)))
    return assignments


def balanced_sample(records, assignments, *, split, limit, seed):
    """Round-robin strata, with a component represented at most once per sampling pass."""
    if split not in {"train", "validation", "test"} or type(limit) is not int or limit < 0:
        raise ValueError("Invalid sample request")
    if not limit:
        return ()
    strata = defaultdict(deque)
    ordered = sorted(records, key=lambda row: (sha256(f"{seed}:{row.key}".encode()).digest(), row.key))
    for row in ordered:
        if row.quarantine or assignments[row.key][1] != split:
            continue
        narration = [turn for turn in row.turns if turn.role == "narrator"]
        length = sum(len(segment) for turn in narration for segment in turn.segments)
        size = "short" if length < 100 else "medium" if length < 500 else "long"
        shape = "continuation" if any(len(turn.segments) > 1 for turn in narration) else (
            "multi_turn" if len(narration) > 1 else "single")
        strata[row.age_band, row.topic, size, shape, *row.dialogue_signals].append(row.key)
    queue = deque(strata.values())
    groups, selected = set(), []
    while queue and len(selected) < limit:
        stratum = queue.popleft()
        while stratum:
            key = stratum.popleft()
            group = assignments[key][0]
            if group not in groups:
                groups.add(group)
                selected.append(key)
                break
        if stratum:
            queue.append(stratum)
    return tuple(selected)


def review_context(record, narrator_index, assignments):
    """Return one narrator run for local review, with no automatic assistant target."""
    assignment = assignments.get(record.key)
    if (record.quarantine or assignment is None or assignment[1] == "quarantine"
            or type(narrator_index) is not int or not 0 <= narrator_index < len(record.turns)):
        raise ValueError("Unavailable review context")
    turn = record.turns[narrator_index]
    if turn.role != "narrator":
        raise ValueError("Only a narrator run may become user input")
    return {"user_text": "\n".join(turn.segments), "slots": turn.slots,
            "context_before": record.turns[:narrator_index],
            "candidate_next_prompt": next(
                (item.segments for item in record.turns[narrator_index + 1:narrator_index + 2]
                 if item.role == "interviewer"), ()),
            "assistant_review_required": True}
