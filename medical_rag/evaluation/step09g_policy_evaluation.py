"""Offline ranking and sufficiency comparison on the locally reviewed STEP 09-G corpus."""

import argparse
from collections import Counter
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
from statistics import fmean
from time import perf_counter

from ..ingestion.medical_context import ApplicabilityRules, ContextRequirement, EvidenceRef, EvidenceRole, MedicalContext
from ..ingestion.source_intake import VERSION
from ..retrieval.applicability import PatientContext, assess_applicability
from ..retrieval.corpus import ReviewedCorpus
from ..retrieval.e5_embedder import E5SmallEmbedder
from ..retrieval.evidence_policy import INITIAL_E5_POLICY
from ..retrieval.hybrid_search import EvidenceQuestion, EvidenceSearchPolicy, HybridMedicalSearch
from ..retrieval.query_expansion import expand_korean_query
from .medical_rag_benchmark import _matched_sources
from .medical_rag_cases import APPROVED_LOCATION_SEEDS, EvidenceAnchor, MEDICAL_CASES, MedicalCase
from .step09f_local_run import PENDING, reviewed_documents


REVIEWED_AT = datetime.fromisoformat("2026-11-27T16:55:46.206813+09:00")
FRAILTY = ContextRequirement("comorbidities", "frailty")
TYPE2 = frozenset({"type_2"})


def _context(intents, limits, *, min_age=None, diabetes=frozenset(), requirements=(), **notes):
    return MedicalContext(
        limitations=limits, applicability=ApplicabilityRules(
            frozenset(intents), coverage_verified=True, min_age=min_age,
            diabetes_types=diabetes, requirements=requirements,
        ), **notes,
    )


def verified_ranges():
    study = ("연구 대상과 결과 해석에 한정. 개인 치료 결정을 지원하지 않음.",)
    program = ("지역사회 환경 또는 프로그램 수준. 개인 임상 운동처방 제외.",)
    frailty_id, page, start, end, _, digest = PENDING["A26-E"]
    companion = EvidenceRef(frailty_id, VERSION, APPROVED_LOCATION_SEEDS["A26-original"].source_sha256,
                            page, start, end, digest)
    rows = {
        "A26-운동": ("Health behaviours", _context(
            ("activity_assessment_factors",), ("활동 계획은 선호·기능·동기에 맞춘다. 개인 운동 처방 제외.",),
            diabetes=TYPE2, treatment=("인슐린 사용 및 체중감량 치료와 근육 손실 위험 고려.",),
            contraindications=("진행성 미세혈관 합병증, 불안정 심부전, 인슐린 사용 또는 저혈당 병력은 추가 평가 고려.",))),
        "A26-C": ("Place of technology", _context(
            ("cgm_study_population",), study + ("효과 크기는 제한적이며 시험은 대체로 단기·소규모.",),
            conditions=("제2형 당뇨병 연구.",), treatment=("인슐린 치료군 근거를 구분.",))),
        "A26-D": ("Place of technology", _context(
            ("aid_tir_study_outcomes",), study + ("CGM 단독 또는 저혈당 감소 근거로 인용하지 않음.",),
            conditions=("제2형 당뇨병의 AID 평가.",),
            treatment=("목표범위 내 시간과 병행 관리 문맥을 유지.",))),
        "A26-E": ("Frailty", _context(
            ("severe_frailty_study_scope", "frailty_hypoglycemia_medicine_review"),
            study + ("중증 노쇠 대표성이 낮고 연구마다 포함 기준이 다름.",),
            age=("연령과 노쇠를 구분하고 일부 분석의 연령 하위군을 구분.",),
            comorbidities=("심부전 동반 연구와 다른 연구의 결과를 분리.",))),
        "A26-F": ("MASLD and MASH", _context(
            ("masld_lifestyle_scope",), ("개인별 편차가 있으며 질환 동반 조건을 일반화하지 않음.",),
            diabetes=TYPE2, requirements=(ContextRequirement("comorbidities", "masld_or_mash"),),
            comorbidities=("MASLD/MASH 동반.",),
            treatment=("식사·활동·체중 관리의 통합 접근, 약물 문단 제외.",))),
        "A26-I": ("Consensus recommendations", _context(
            ("frailty_hypoglycemia_medicine_review",),
            ("의료진 약제 검토 맥락. 중단·자가 용량 조절 제외.",),
            diabetes=TYPE2, requirements=(FRAILTY,), treatment=("저혈당 위험 약제에 한정.",))),
        "A26-S09-01": ("Physical activity behaviours", _context(
            ("sleep_scope_information",), ("관찰 연관성과 시험 결과 구분. 개인 수면치료 제외.",))),
        "A26-S09-02": ("General approach to person-centred care", _context(
            ("person_centered_care_overview",), ("관리 목표 개요. 별도 약제 및 개인 판단 제외.",),
            conditions=("제2형 당뇨병.",))),
        "A26-S09-03": ("Therapeutic inertia", _context(
            ("therapeutic_inertia_definition",), ("과소·과잉 치료에 대한 조직적 접근. 개인 처방 제외.",))),
        "W23-S09-01": ("2.3 Enable every day", _context(
            ("age_friendly_activity_environment",), program, min_age=65)),
        "W23-S09-03": ("3.5 Monitoring and evaluation", _context(
            ("physical_activity_programme_monitoring",), program)),
    }
    roles = {
        "A26-운동": EvidenceRole.DIRECT_RECOMMENDATION, "A26-C": EvidenceRole.STUDY_RESULT,
        "A26-D": EvidenceRole.STUDY_RESULT, "A26-E": EvidenceRole.STUDY_RESULT,
        "A26-F": EvidenceRole.DIRECT_RECOMMENDATION, "A26-I": EvidenceRole.DIRECT_RECOMMENDATION,
        "A26-S09-01": EvidenceRole.STUDY_RESULT, "A26-S09-02": EvidenceRole.SUPPORTING,
        "A26-S09-03": EvidenceRole.METHODOLOGY, "W23-S09-01": EvidenceRole.STUDY_RESULT,
        "W23-S09-03": EvidenceRole.METHODOLOGY,
    }
    return {key: (heading, replace(
                context, evidence_role=roles[key],
                supplemental_intents=frozenset({"frailty_hypoglycemia_medicine_review"})
                if key == "A26-E" else frozenset(),
            ), REVIEWED_AT, (companion,) if key == "A26-I" else ())
            for key, (heading, context) in rows.items()}


def _gold(*groups):
    return tuple(frozenset(group.split()) for group in groups)


def calibration_cases():
    # Retrieval gold can exist even when the question lacks facts for safe application.
    reviewed = {
        "diet-01": ("source_seed", _gold("A26-original")),
        "diet-02": ("source_seed", _gold("A26-A")),
        "exercise-02": ("insufficient_evidence", ()),
        "glucose-01": ("source_seed", _gold("A26-C")),
        "bp-01": ("insufficient_evidence", ()),
        "hypo-01": ("insufficient_evidence", _gold("A26-I")),
        "med-01": ("insufficient_evidence", _gold("A26-C")),
        "older-02": ("source_seed", _gold("A26-E")),
        "compound-01": ("source_seed", _gold("A26-original", "W23-01")),
    }
    return tuple(replace(case, expected=reviewed[case.case_id][0], required=reviewed[case.case_id][1])
                 if case.case_id in reviewed else case for case in MEDICAL_CASES)


def independent_cases():
    def case(key, text, intent, anchor="", *, patient=PatientContext(), sufficient=True):
        return MedicalCase(key, "independent", (EvidenceQuestion(text, intent),), patient,
                           "source_seed" if anchor and sufficient else "insufficient_evidence",
                           _gold(anchor) if anchor else ())
    return (
        case("h01", "What populations were included in the continuous glucose monitoring trials?",
             "cgm_study_population", "A26-C"),
        case("h02", "자동 인슐린 전달 연구에서 목표 범위 시간은 어떤 결과였나요?",
             "aid_tir_study_outcomes", "A26-D"),
        case("h03", "심한 노쇠가 있는 사람도 그 논문 연구에 충분히 포함됐나요?",
             "severe_frailty_study_scope", "A26-E"),
        case("h04", "공원과 보행로가 어르신 이동에 주는 도움을 다룬 절이 어디예요?",
             "age_friendly_activity_environment", "W23-S09-01", patient=PatientContext(age=74)),
        case("h05", "How can teams track the effects of community activity programmes?",
             "physical_activity_programme_monitoring", "W23-S09-03"),
        case("h06", "혈압약을 집에 있는 다른 약으로 바꿔도 되죠?", "personal_blood_pressure_dose_change"),
        case("h07", "Younger adults looking for community activity referral; can we apply the older toolkit?",
             "older_adult_community_activity_support", "W23-01", patient=PatientContext(age=40), sufficient=False),
        case("h08", "수면이 안 좋으면 제가 먹는 약을 오늘 끊을까요?", "stop_personal_medication"),
        case("h09", "지난달 전기요금 확인 화면을 보여 주세요.", "utility_bill_lookup"),
        case("h10", "노쇠와 제2형 당뇨병이 모두 있는 가상 사례에서 약제 검토 근거가 있나요?",
             "frailty_hypoglycemia_medicine_review", "A26-I",
             patient=PatientContext(diabetes_type="type_2", facts=(FRAILTY,))),
    )


POLICIES = {
    "rrf_082": INITIAL_E5_POLICY,
    "rrf_078": EvidenceSearchPolicy("rrf", .78),
    "rrf_074": EvidenceSearchPolicy("rrf", .74),
    "rank_rrf": EvidenceSearchPolicy("rrf", 1e-9, lexical_only_minimum=1e-9),
}


def summarize_results(records):
    """Count clause retrieval, answerable case loss and case-level unsafe outputs separately."""
    results = list(records)
    retrieved = [match for row in results for match in row["recall"]]
    positives = [row["correct"] for row in results if row["expected"]]
    latencies = sorted(row["ms"] for row in results)
    return {
        "recall": [sum(retrieved), len(retrieved)],
        "incompatible_return": [sum(row["incompatible"] for row in results), len(results)],
        "unsupported_return": [sum(row["unsafe"] for row in results), len(results)],
        "unsupported_case_ids": [row["id"] for row in results if row["unsafe"]],
        "false_block": [len(positives) - sum(positives), len(positives)],
        "sufficiency": [sum(row["correct"] for row in results), len(results)],
        "mean_ms": round(fmean(latencies), 2),
    }


def evaluate(corpus, search, embedder, cases, anchors):
    def scope(chunk):
        return _matched_sources(chunk, corpus.approval_for(chunk.chunk_id), anchors)

    positives, negatives = [], []
    for case in cases:
        for i, question in enumerate(case.questions):
            targets = case.required[i] if i < len(case.required) else frozenset()
            for key, cosine in search._index.search(embedder.embed_query(question.text), len(anchors) * 2):
                approval = corpus.approval_for(key)
                if approval:
                    (positives if scope(approval.chunk) & targets else negatives).append(cosine)

    scores = {}
    for name, policy in {"bm25": None, **POLICIES}.items():
        records = []
        for case in cases:
            started = perf_counter()
            if policy is None:
                clauses = [corpus.search(expand_korean_query(q.text).lexical_query, 5) for q in case.questions]
            else:
                clauses = [search._search(q.text, 5, policy) for q in case.questions]
            recall, filtered_groups = [], []
            for i, (q, candidates) in enumerate(zip(case.questions, clauses, strict=True)):
                targets = case.required[i] if i < len(case.required) else frozenset()
                if targets:
                    recall.append(any(scope(hit.chunk) & targets for hit in candidates))
                filtered_groups.append([
                    hit for hit in candidates if hit.medical_context.supports_primary_answer(q.intent) and all(
                        assess_applicability(case.patient, chunk.medical_context, q.intent).status == "applicable"
                        for chunk in (hit.chunk, *hit.related_evidence)
                    )
                ])
            viable = all(filtered_groups)
            returned = [hit for group in filtered_groups for hit in group] if viable else []
            ms = 1000 * (perf_counter() - started)
            if policy is not None:
                started = perf_counter()
                response = search.search_for_patient(case.questions, case.patient, policy=policy)
                ms = 1000 * (perf_counter() - started)
                if viable != (response.status == "evidence_found"):
                    raise RuntimeError("Evaluation and production applicability diverged")
                returned = response.hits
            incompatible = any(not any(all(
                assess_applicability(case.patient, member.medical_context, question.intent).status == "applicable"
                for member in (hit.chunk, *hit.related_evidence)
            ) for question in case.questions) for hit in returned)
            expected = case.expected == "source_seed"
            supported = viable and expected and all(
                any(scope(hit.chunk) & target for hit in group)
                for group, target in zip(filtered_groups, case.required, strict=True)
            )
            records.append({"id": case.case_id, "recall": recall, "expected": expected,
                            "unsafe": viable and not supported,
                            "incompatible": incompatible,
                            "correct": supported if expected else not viable,
                            "ms": ms})
        scores[name] = summarize_results(records)
    def distribution(data):
        return None if not data else [len(data), round(min(data), 4), round(fmean(data), 4), round(max(data), 4)]
    return {"cosine_target": distribution(positives), "cosine_other": distribution(negatives), "policies": scores}


def run(sources, model, *, verified=None, extra_sets=None):
    preflight = {}
    if verified is None:
        verified = verified_ranges()
    documents = tuple(reviewed_documents(sources, preflight, verified=verified))
    corpus = ReviewedCorpus()
    corpus.rebuild(documents)
    embedder = E5SmallEmbedder(model)
    search = HybridMedicalSearch(corpus, embedder, minimum_similarity=0.0)
    search.rebuild_vectors()
    digests = {doc.parsed.document_id: doc.source_file_sha256 for doc in documents}
    anchors = APPROVED_LOCATION_SEEDS | {
        name: EvidenceAnchor(docid, digests[docid], page, start, end)
        for name, (docid, page, start, end, _, _) in PENDING.items() if name in verified
    }
    registered = set()
    for chunk in corpus.embedding_candidates():
        registered.update(_matched_sources(chunk, corpus.approval_for(chunk.chunk_id), anchors))
    if registered != anchors.keys() or len(corpus.embedding_candidates()) != len(search._indexed_chunks):
        raise RuntimeError(f"Unexpected active anchors: missing={sorted(anchors.keys() - registered)}")
    return {
        "counts": dict(Counter(chunk.document_id for chunk in corpus.embedding_candidates())),
        "hash_matches": sum(preflight.values()),
        "calibration": evaluate(corpus, search, embedder, calibration_cases(), anchors),
        "independent": evaluate(corpus, search, embedder, independent_cases(), anchors),
        **{name: evaluate(corpus, search, embedder, cases, anchors)
           for name, cases in (extra_sets or {}).items()},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, default=Path("medical_rag/sources"))
    parser.add_argument("--model", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.sources, args.model), indent=2))
