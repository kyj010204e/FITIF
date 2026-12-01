"""K-MIND ZIP에서 화자별 발화를 뽑아 Whisper 3종의 CER와 WER을 비교한다."""
import argparse
import csv
import json
import random
import re
import runpy
import shutil
import tempfile
import unicodedata
import wave
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from statistics import median
from time import perf_counter
from zipfile import ZipFile


MODELS = ("medium", "large-v3-turbo", "large-v3")
SAMPLE_RATE = 16000
# 전사 주석만 지운다. 주석 옆에 기록된 실제 군말과 미완성 발화는 남긴다.
LABEL_TAG = re.compile(r"/?<\s*(?:filler|fiiler|incomplete)\s*>", re.IGNORECASE)


@dataclass(frozen=True)
class Utterance:
    subset: str
    speaker: str
    section: str
    audio: str
    start: float
    end: float
    reference: str
    overlap: bool


def seconds(timestamp):
    hours, minutes, remainder = timestamp.split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(remainder)


def words(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    return "".join(c for c in text if not unicodedata.category(c).startswith("P")).split()


def pick_utterances(archive, normalize, per_group, seed):
    files = {}
    for entry in archive.infolist():
        name = PurePosixPath(entry.filename)
        if entry.is_dir() or name.suffix.lower() not in {".wav", ".json"}:
            continue
        if name.name in files:
            raise ValueError(f"ZIP에 동일한 파일명이 있어요: {name.name}")
        files[name.name] = entry

    labels = []
    for name, entry in files.items():
        if name.lower().endswith(".json"):
            data = json.loads(archive.read(entry).decode("utf-8-sig"))
            if isinstance(data, dict) and "mainset_info" in data and "subset_info" in data:
                labels.append(data)
    if not labels:
        raise ValueError("ZIP에서 K-MIND 대화 라벨 JSON을 찾지 못했어요.")

    groups = defaultdict(list)
    for label in labels:
        for subset in label["subset_info"]["sets"]:
            subset_id = subset["subset_id"]
            dialogue = subset["dialogue"]
            vocal = {row["section_id"]: row for row in dialogue["section"]
                     if row["vocal_or_body"] == "vocal"}
            intervals = [(row["speaker_id"], seconds(row["start_time"]), seconds(row["end_time"]))
                         for row in vocal.values()]
            # 상대 음성이 섞인 MIX 파일 대신 라벨 화자의 개별 WAV를 쓴다.
            audio_by_speaker = {
                name.removeprefix(subset_id + "_").split("_", 1)[0]: name
                for name in subset["audio_name_set"]
            }
            for row in dialogue["information"]["verbal"]:
                section = vocal[row["section_id"]]
                speaker = section["speaker_id"]
                start, end = seconds(section["start_time"]), seconds(section["end_time"])
                reference = LABEL_TAG.sub("", row["sentence"]).strip()
                if end <= start or not normalize(reference):
                    continue
                audio = audio_by_speaker.get(speaker)
                if audio not in files:
                    raise ValueError(f"{subset_id} 화자 {speaker}의 WAV가 없어요: {audio}")
                overlap = any(other != speaker and start < stop and begin < end
                              for other, begin, stop in intervals)
                groups[(subset_id, speaker)].append(
                    Utterance(subset_id, speaker, section["section_id"],
                              audio, start, end, reference, overlap)
                )

    if not groups:
        raise ValueError("정답 전사가 있는 음성 구간이 없어요.")
    rng = random.Random(seed)
    selected = []
    for (subset, speaker), candidates in sorted(groups.items()):
        candidates.sort(key=lambda clip: (clip.start, clip.end, clip.section))
        picked = rng.sample(candidates, min(per_group, len(candidates)))
        selected.extend(sorted(picked, key=lambda clip: (clip.start, clip.end, clip.section)))
        print(f"{subset} | 화자 {speaker} | {len(picked)}/{len(candidates)}건 선택", flush=True)
    print(f"총 {len(selected)}건 | 상대 화자 겹침 {sum(clip.overlap for clip in selected)}건", flush=True)
    return selected, files


def extract_clips(archive, selected, files, directory):
    from faster_whisper.audio import decode_audio

    clips = [(clip, directory / f"{index:03}.wav")
             for index, clip in enumerate(selected, 1)]
    by_source = defaultdict(list)
    for clip, path in clips:
        by_source[clip.audio].append((clip, path))

    # faster-whisper의 PyAV 디코더로 원본마다 한 번만 모노 16kHz로 변환한다.
    source = directory / "source.wav"
    for name, targets in by_source.items():
        with archive.open(files[name]) as original, source.open("wb") as destination:
            shutil.copyfileobj(original, destination)
        samples = decode_audio(str(source), sampling_rate=SAMPLE_RATE)
        for clip, path in targets:
            start = round(clip.start * SAMPLE_RATE)
            end = round(clip.end * SAMPLE_RATE)
            segment = samples[start:end]
            # 구간 끝의 짧은 라벨 오차는 허용하고, 잘못 매칭된 음성은 채점 전에 확인한다.
            if start < 0 or len(segment) == 0 or end - start - len(segment) > SAMPLE_RATE // 10:
                raise ValueError(f"실제 오디오와 라벨 길이가 달라요: {clip.subset} / {clip.section}")
            pcm = (segment * 32768).astype("<i2").tobytes()
            with wave.open(str(path), "wb") as audio:
                audio.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
                audio.writeframes(pcm)
    return clips


def evaluate(model, clips, output, benchmark):
    predict = benchmark["whisper_transcriber"](model)
    normalize, distance = benchmark["normalize"], benchmark["edit_distance"]
    rows = []
    for clip, path in clips:
        started = perf_counter()
        prediction = predict(path)
        elapsed = perf_counter() - started
        ref_chars, ref_words = normalize(clip.reference), words(clip.reference)
        rows.append(dict(
            clip=path.name, subset=clip.subset, speaker=clip.speaker, section=clip.section,
            start=clip.start, end=clip.end, overlap=clip.overlap,
            reference=clip.reference, prediction=prediction, seconds=elapsed,
            char_edits=distance(ref_chars, normalize(prediction)), chars=len(ref_chars),
            word_edits=distance(ref_words, words(prediction)), words=len(ref_words),
        ))

    result = output / f"whisper_{model}.csv"
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8-sig", newline="",
                                     dir=output, delete=False) as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    Path(file.name).replace(result)
    for label, group in (
        ("전체", rows),
        ("겹침", [row for row in rows if row["overlap"]]),
        ("비겹침", [row for row in rows if not row["overlap"]]),
    ):
        if group:
            print(f"{model} | {label} {len(group)}건 | "
                  f"{format_rate(group, 'char_edits', 'chars', 'CER')} | "
                  f"{format_rate(group, 'word_edits', 'words', 'WER')} | "
                  f"중앙값 {median(row['seconds'] for row in group):.3f}초", flush=True)


def format_rate(rows, numerator, denominator, label):
    edits = sum(row[numerator] for row in rows)
    size = sum(row[denominator] for row in rows)
    return f"{label} {100 * edits / size:.2f}% ({edits}/{size})" if size else f"{label} 계산 불가"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip", type=Path, help="K-MIND 원본 ZIP")
    parser.add_argument("--per-group", type=int, default=10, help="대화 구간·화자 조합당 표본 수")
    parser.add_argument("--seed", type=int, default=107)
    parser.add_argument("--output", type=Path, default=Path("kmind_whisper_results"))
    parser.add_argument("--benchmark", type=Path, default=Path(__file__).with_name(
        "fitif_aihub107_benchmark.py"), help="기존 FITIF 평가 스크립트 경로")
    parser.add_argument("--check", action="store_true", help="오디오 파일 매칭과 표본 수만 확인")
    args = parser.parse_args()
    if args.per_group < 1:
        parser.error("--per-group은 1 이상이어야 해요.")
    benchmark = runpy.run_path(str(args.benchmark))
    with ZipFile(args.zip) as archive:
        selected, files = pick_utterances(archive, benchmark["normalize"], args.per_group, args.seed)
        if args.check:
            return
        args.output.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="fitif-kmind-", dir=args.output) as temporary:
            clips = extract_clips(archive, selected, files, Path(temporary))
            for model in MODELS:
                evaluate(model, clips, args.output, benchmark)


if __name__ == "__main__":
    main()
