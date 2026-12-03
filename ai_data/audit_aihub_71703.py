"""Local ZIP audit and aggregate-only profiling for AI-Hub 71703 labels."""

import argparse
from collections import Counter
from hashlib import file_digest, sha256
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile
import unicodedata
import zipfile


ARCHIVE = re.compile(r"(TL|VL)_(0[1-5])\..*_(\d{3})\..+\.zip\Z")
SHAPE = {"qa", "audioFile", "audioTime", "qualityPoint", "jsonId", "teller",
         "label_2", "keyword", "label_1", "textFile", "itemCount"}
DETECTORS = {
    "phone_like": re.compile(r"(?<!\d)01[016789][ .-]?\d{3,4}[ .-]?\d{4}(?!\d)"),
    "national_id_like": re.compile(r"(?<!\d)\d{6}\s*-\s*[1-8]\d{6}(?!\d)"),
    "email_like": re.compile(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}"),
    "bracketed_marker": re.compile(r"\[[^\]\r\n]{1,35}\]|<[^>\r\n]{1,35}>"),
    "slash": re.compile(r"[/\\]"),
    "repeated_symbol": re.compile(r"[~…!?]{2,}|[.]{2,}"),
}


def inventory(root):
    paths = {}
    for path in root.rglob("*.zip"):
        match = ARCHIVE.fullmatch(path.name)
        if match is None or path.is_symlink():
            raise ValueError("Unexpected archive name or symlink")
        split, family, topic = match.groups()
        expected_part = "Training" if split == "TL" else "Validation"
        if expected_part not in path.relative_to(root).parts[:-1]:
            raise ValueError("Unexpected archive split directory")
        key = split, int(topic)
        if key in paths:
            raise ValueError("Duplicate split/topic archive")
        paths[key] = (path, family)
    if set(paths) != {(split, topic) for split in ("TL", "VL") for topic in range(1, 51)}:
        raise ValueError("Incomplete split/topic archive inventory")
    return paths


def validated_members(archive, *, allow_root_flat=False):
    members, seen = [], set()
    for entry in archive.infolist():
        raw = entry.filename.replace("\\", "/")
        # This release uses single-slash root names. They never become OS paths.
        if allow_root_flat and raw.startswith("/") and raw.count("/") == 1:
            raw = raw[1:]
        parts = raw.rstrip("/").split("/")
        mode = stat.S_IFMT(entry.external_attr >> 16)
        if (entry.flag_bits & 1 or mode not in {0, stat.S_IFREG, stat.S_IFDIR}
                or any(part in {"", ".", ".."} or ":" in part for part in parts)):
            raise ValueError("Unsafe ZIP member")
        key = unicodedata.normalize("NFC", raw.rstrip("/")).casefold()
        if key in seen:
            raise ValueError("Duplicate ZIP member")
        seen.add(key)
        if entry.is_dir():
            continue
        if PurePosixPath(raw).suffix.lower() != ".json" or not 0 < entry.file_size <= 2**20:
            raise ValueError("Unexpected member type or size")
        members.append(entry)
    if len(members) > 20000 or sum(entry.file_size for entry in members) > 2**28:
        raise ValueError("Archive expansion exceeds limits")
    return members


def normalized(text):
    return " ".join(unicodedata.normalize("NFKC", text).split()).casefold()


def speaker_proxy(row):
    # The public schema has no person ID. Filename stem prefix is a tentative key.
    stem = PurePosixPath(row["audioFile"]).stem
    keyword = row["keyword"]
    suffix = "_" + keyword
    if not keyword or not stem.endswith(suffix):
        return None
    prefix = stem.removesuffix(suffix)
    return prefix if re.fullmatch(r"\d+(?:_\d+)?", prefix) else None


def histogram_bin(value):
    if type(value) is not int or not 60 <= value <= 115:
        return "missing_or_outside"
    return f"{value // 10 * 10}s"


class Profile:
    def __init__(self):
        self.counts = Counter()
        self.ages = Counter()
        self.quality = Counter()
        self.topics = Counter()
        self.families = Counter()
        self.labels = {}
        self.teller_fields = Counter()
        self.qa_lengths = Counter()
        self.signals = Counter()
        self.missing = Counter()
        self.speakers = set()
        self.speaker_prefixes = set()
        self.speaker_ages = {}
        self.ids = set()
        self.transcripts = set()

    def add(self, row, family, topic):
        self.counts["records"] += 1
        self.counts["schema_mismatch"] += set(row) != SHAPE
        for key in SHAPE:
            if row.get(key) is None or row.get(key) == "" or row.get(key) == []:
                self.missing[key] += 1
        self.topics[topic] += 1
        self.families[family] += 1
        teller = row.get("teller") or []
        for key, value in (teller[0] if teller else {}).items():
            self.teller_fields[key] += 1
            if value is None or value == "":
                self.missing["teller." + key] += 1
        age = (teller[0] if teller else {}).get("나이")
        self.ages[histogram_bin(age)] += 1
        score = row.get("qualityPoint")
        self.quality[score if type(score) is int else "missing_or_invalid"] += 1
        speaker = speaker_proxy(row)
        if speaker:
            self.speakers.add(speaker)
            self.speaker_prefixes.add(speaker.split("_")[0])
            self.speaker_ages.setdefault(speaker, set()).add(age)
        else:
            self.counts["unlinked_speaker"] += 1
        if row.get("jsonId"):
            self.ids.add(row["jsonId"])
        for name in ("label_1", "label_2"):
            for block in row.get(name) or []:
                for label, value in block.items():
                    self.labels.setdefault(f"{name}.{label}", Counter())[
                        value if type(value) is int else "missing_or_invalid"] += 1
        pairs = row.get("qa") or []
        self.qa_lengths[len(pairs)] += 1
        self.counts["item_count_mismatch"] += row.get("itemCount") != len(pairs)
        sequence, prior = [], {}
        for pair in pairs:
            for field in ("question", "answer"):
                text = pair.get(field)
                clean = normalized(text) if isinstance(text, str) else ""
                if not clean:
                    self.missing["qa." + field] += 1
                    continue
                self.counts[field] += 1
                self.counts["adjacent_same_role_repeat"] += prior.get(field) == clean
                prior[field] = clean
                sequence.append((field, clean))
                for key, pattern in DETECTORS.items():
                    self.signals[key] += bool(pattern.search(text))
        if sequence:
            self.transcripts.add(sha256(json.dumps(sequence, ensure_ascii=False).encode()).digest())

    def summary(self):
        return {"counts": self.counts, "qa_length": self.qa_lengths, "ages_by_record": self.ages,
                "quality": self.quality, "topics": self.topics, "families": self.families,
                "teller_field_presence": self.teller_fields, "labels": self.labels,
                "missing": self.missing, "signal_turns": self.signals,
                "speaker_proxy": len(self.speakers), "speaker_prefix_proxy": len(self.speaker_prefixes),
                "speaker_proxy_age_conflicts": sum(len(ages) > 1 for ages in self.speaker_ages.values()),
                "unique_record_ids": len(self.ids), "distinct_transcripts": len(self.transcripts)}


def run(root, output):
    profiles = {"TL": Profile(), "VL": Profile()}
    manifests = []
    for (split, topic), (path, family) in sorted(inventory(root).items()):
        folder = output / split / f"{topic:03}" if output is not None else None
        if folder is not None:
            folder.mkdir(parents=True)
        with path.open("rb") as source:
            before = file_digest(source, "sha256").hexdigest()
            size = source.tell()
            source.seek(0)
            with zipfile.ZipFile(source) as archive:
                members = validated_members(archive, allow_root_flat=True)
                for index, member in enumerate(members):
                    # Reading to EOF verifies ZIP CRC. Do not use archive paths as output paths.
                    data = archive.read(member)
                    profiles[split].add(json.loads(data), family, topic)
                    if folder is not None:
                        (folder / f"{index:05}.json").write_bytes(data)
            source.seek(0)
            if file_digest(source, "sha256").hexdigest() != before:
                raise ValueError("Source changed during audit")
        manifests.append({"split": split, "topic": topic, "archive": path.name, "sha256": before,
                          "bytes": size, "json": len(members), "expanded_bytes": sum(m.file_size for m in members)})
    train, validation = profiles.values()
    report = {split: profile.summary() for split, profile in profiles.items()}
    report["overlap"] = {key: len(getattr(train, key) & getattr(validation, key))
                         for key in ("speakers", "speaker_prefixes", "ids", "transcripts")}
    report["archives"] = manifests
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="fitif-aihub-71703-") as staging:
        output = Path(staging)
        if shutil.disk_usage(output).free < 2 * 1024**3:
            raise SystemExit("At least 2 GiB free is required for local staging")
        try:
            report = run(args.data, output)
        except (ValueError, TypeError, KeyError, OSError, zipfile.BadZipFile, RuntimeError) as exc:
            # JSON exceptions and archive names can contain personal information.
            raise SystemExit(f"Audit failed ({type(exc).__name__}); temporary copies removed.") from None
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
