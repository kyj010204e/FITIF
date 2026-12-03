"""Benchmark STEP 11 preprocessing on generated records only."""

from collections import Counter
from hashlib import sha256
import json
import os
from time import perf_counter

from .preprocess_aihub_71703 import balanced_sample, plan_splits, prepare


def peak_rss():
    if os.name == "nt":
        import ctypes as c
        from ctypes import wintypes

        class Counters(c.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
                (name, c.c_size_t) for name in ("peak", "working", "paged_peak", "paged",
                                                "nonpaged_peak", "nonpaged", "page", "page_peak")]

        counters = Counters()
        counters.cb = c.sizeof(counters)
        process = c.windll.kernel32.GetCurrentProcess
        process.restype = wintypes.HANDLE
        query = c.windll.psapi.GetProcessMemoryInfo
        query.argtypes = (wintypes.HANDLE, c.POINTER(Counters), wintypes.DWORD)
        if not query(process(), c.byref(counters), counters.cb):
            raise OSError("Cannot read process peak working set")
        return counters.peak
    import resource
    import sys

    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)


def make_record(index):
    story = index // 4
    key = f"synthetic-{index:06}"
    topic = f"주제{story % 50:02}"
    filename = f"{story // 2 + 10000:05}_{index % 3 + 1}_{topic}"
    code = sha256(str(story).encode()).hexdigest()[:52]
    speech = "어, 합성 표본이라고 했지요. " + code
    ending = ("", "", " 네", " 다시요")[index % 4]
    if index % 101 == 0:
        ending += " 진단 받은 적이 있어요."
    if index % 991 == 0:
        filename = "bad_reference"
    qa = [{"question": "무엇을 확인했어요?", "answer": speech + ending}]
    if story % 4 == 0:
        qa.append({"answer": "안 했어요. 아니, 나중에 하기로 했지요."})
    raw = {"audioFile": filename + ".wav", "textFile": filename + ".txt", "keyword": topic,
           "teller": [{"나이": 60 + story % 37}], "qa": qa,
           "label_2": [{"대화자역할(공감)": story % 2, "대화자역할(질문)": story // 3 % 2}]}
    return prepare(key, raw, topic=topic)


def benchmark(count=129267):
    initial = perf_counter()
    records = [make_record(i) for i in range(count)]
    prepared = perf_counter()
    plan = plan_splits(records, seed=71703)
    grouped = perf_counter()
    sample = balanced_sample(records, plan, split="train", limit=450, seed=71703)
    ended = perf_counter()
    counts = Counter(item[1] for item in plan.values())
    groups = {}
    for group, split, _ in plan.values():
        if split != "quarantine":
            groups.setdefault(group, set()).add(split)
    return {"records": count, "splits": dict(counts), "groups": len({item[0] for item in plan.values()}),
            "groups_crossing_usable_splits": sum(len(splits) > 1 for splits in groups.values()),
            "sample": len(sample), "quarantine_reasons": dict(Counter(reason for item in plan.values()
                                                                        for reason in item[2])),
            "seconds": {"prepare": prepared - initial, "split": grouped - prepared,
                        "sample": ended - grouped, "total": ended - initial},
            "peak_rss_bytes": peak_rss()}


if __name__ == "__main__":
    print(json.dumps(benchmark(), indent=2))
