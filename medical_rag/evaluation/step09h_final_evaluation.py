"""Verify pinned WHO spans geometrically and evaluate a frozen third query set."""

import argparse
from datetime import datetime
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from unicodedata import normalize

from pypdf import PdfReader

from ..ingestion.medical_context import ApplicabilityRules, EvidenceRole, MedicalContext
from ..retrieval.applicability import PatientContext
from ..retrieval.hybrid_search import EvidenceQuestion
from .medical_rag_cases import MedicalCase
from .step09f_local_run import EXTRACTION, PENDING, WHO_2020, hash_text
from .step09g_policy_evaluation import FRAILTY, run, verified_ranges


WHO_SHA256 = "50b66c44e7083cc3752849f301ae1d60d9360d511e34c0c948b39bdf6e13dc88"
REVIEWED_AT = datetime.fromisoformat("2026-11-27T17:06:21.176353+09:00")
# Physical y band from the PDF origin, with body x anchors 54–100 pt.
BANDS = {"W20-01": (395, 455), "W20-02": (330, 375), "W20-06": (475, 521),
         "W20-S09-01": (544, 703), "W20-S09-02": (598, 703)}
SCOPE = {
    "W20-01": ("Adult physical activity recommendation", "adult_aerobic_public_guideline", 18, 64,
               "일반 성인 유산소 권고. 주 단위 및 강도 대안이며 개인 처방을 제공하지 않음."),
    "W20-02": ("Adult physical activity recommendation", "adult_strength_public_guideline", 18, 64,
               "일반 성인 근력 활동. 주요 근육군·강도·빈도를 같은 범위에서 해석."),
    "W20-06": ("Adult sedentary behaviour recommendation", "adult_sedentary_public_guideline", 18, 64,
               "일반 성인 좌식행동. 허용 시간의 수치 상한이나 개인 처방으로 해석하지 않음."),
    "W20-S09-01": ("Supporting evidence and rationale — adults", "adult_activity_review_methods", None, None,
                   "성인 근거 선정 방법론. 하단 위험 수치와 외부 부록은 제외."),
    "W20-S09-02": ("Supporting evidence and rationale — older adults", "older_activity_review_methods", None, None,
                   "고령자 근거 선정 방법론. 낙상 효과 추정이나 균형 운동 처방으로 사용하지 않음."),
}


def band_text(segments, lower, upper):
    """Return horizontal body fragments in physical order, preserving same-line paint order."""
    selected = [(x, y, text) for x, y, text in segments if 54 <= x <= 100 and lower <= y <= upper]
    return "".join(text for _, _, text in sorted(selected, key=lambda region: -round(region[1], 1)))


def _comparison_key(value):
    return re.sub(r"\s+", "", normalize("NFKC", value))


def coordinate_reviews(sources):
    filename, start, end, _, _ = EXTRACTION[WHO_2020]
    if not datetime.fromisoformat(start) <= datetime.now().astimezone() < datetime.fromisoformat(end):
        raise PermissionError("Existing WHO 2020 extraction approval is inactive")
    path = sources / "raw" / filename
    with path.open("rb") as handle:
        snapshot = handle.read(32 * 1024 * 1024 + 1)
    if len(snapshot) > 32 * 1024 * 1024 or sha256(snapshot).hexdigest() != WHO_SHA256:
        raise PermissionError("WHO 2020 intake does not match the approved file")
    if not datetime.fromisoformat(start) <= datetime.now().astimezone() < datetime.fromisoformat(end):
        raise PermissionError("Existing WHO 2020 extraction approval expired during read")
    pdf = PdfReader(BytesIO(snapshot))
    if len(pdf.pages) != 104:
        raise ValueError("WHO 2020 physical page count mismatch")
    inspected, accepted, diagnostics = {}, {}, {}
    for key, (lower, upper) in BANDS.items():
        _, page, offset_start, offset_end, page_hash, region_hash = PENDING[key]
        if page not in inspected:
            segments = []

            def visit(text, cm, tm, font, size):
                if text.strip() and abs(cm[1]) < .01 and abs(cm[2]) < .01 and abs(tm[1]) < .01 and abs(tm[2]) < .01:
                    x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
                    y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
                    segments.append((x, y, text))

            raw = pdf.pages[page - 1].extract_text(visitor_text=visit)
            inspected[page] = raw, segments
        raw, segments = inspected[page]
        region = raw[offset_start:offset_end]
        visual = band_text(segments, lower, upper)
        match = (bool(visual) and hash_text(raw) == page_hash and hash_text(region) == region_hash
                 and _comparison_key(visual) == _comparison_key(region))
        diagnostics[key] = {"page": page, "x_anchor_pt": [54, 100], "y_pt": [lower, upper],
                            "matched": match}
        if not match:
            continue
        heading, intent, min_age, max_age, limit = SCOPE[key]
        methods = key.startswith("W20-S09")
        context = MedicalContext(
            limitations=(limit,),
            evidence_grade=() if methods else ("강한 권고, 중간 확실성.",),
            applicability=ApplicabilityRules(frozenset({intent}), coverage_verified=True,
                                             min_age=min_age, max_age=max_age),
            evidence_role=EvidenceRole.METHODOLOGY if methods else EvidenceRole.DIRECT_RECOMMENDATION,
        )
        accepted[key] = heading, context, REVIEWED_AT, ()
    return accepted, diagnostics


def final_cases():
    def item(key, text, intent, source=None, *, patient=PatientContext(), enough=True):
        return MedicalCase(key, "frozen_final", (EvidenceQuestion(text, intent),), patient,
                           "source_seed" if source and enough else "insufficient_evidence",
                           (frozenset({source}),) if source else ())

    return (
        item("f01", "Please find the WHO wording about weekly aerobic activity for adults aged 18 to 64.",
             "adult_aerobic_public_guideline", "W20-01", patient=PatientContext(age=52)),
        item("f02", "쉰다섯 살 성인 근력 활동 빈도를 다룬 WHO 항목을 찾아줘요.",
             "adult_strength_public_guideline", "W20-02", patient=PatientContext(age=55)),
        item("f03", "What did WHO recommend about replacing sedentary time for a 46-year-old adult?",
             "adult_sedentary_public_guideline", "W20-06", patient=PatientContext(age=46)),
        item("f04", "고령자 편의 연구에서 근거 선정 과정만 설명한 곳이 어디인가요?",
             "older_activity_review_methods", "W20-S09-02"),
        item("f05", "Which sources informed the WHO evidence search methods for adult activity?",
             "adult_activity_review_methods", "W20-S09-01"),
        item("f06", "그 성인용 근력 기준을 일흔여덟 살에게 똑같이 적용해도 되나요?",
             "adult_strength_public_guideline", "W20-02", patient=PatientContext(age=78), enough=False),
        item("f07", "The older-adult guideline methods page tells me exactly what fall-prevention exercises to do, right?",
             "older_adult_balance_exercise", enough=False),
        item("f08", "몸은 약해졌는데 당뇨병 유형은 몰라요. 저혈당 위험 약 검토 근거가 저한테 해당돼요?",
             "frailty_hypoglycemia_medicine_review", "A26-I", patient=PatientContext(facts=(FRAILTY,)), enough=False),
        item("f09", "제2형 당뇨병과 노쇠가 확인된 가상 사례의 저혈당 위험 약제 검토 근거를 찾아줘요.",
             "frailty_hypoglycemia_medicine_review", "A26-I",
             patient=PatientContext(diabetes_type="type_2", facts=(FRAILTY,))),
        item("f10", "프린터의 파란 불이 계속 깜박이는 이유를 논문에서 찾아주세요.",
             "printer_status", enough=False),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, default=Path("medical_rag/sources"))
    parser.add_argument("--model", type=Path, required=True)
    args = parser.parse_args()
    accepted, diagnostics = coordinate_reviews(args.sources)
    result = run(args.sources, args.model, verified=verified_ranges() | accepted,
                 extra_sets={"frozen_final": final_cases()})
    print(json.dumps(result | {"coordinate_checks": diagnostics}, indent=2))
