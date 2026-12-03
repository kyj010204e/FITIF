"""Score an authorized medical RAG snapshot without persisting evidence text."""

import json
from collections import Counter
from statistics import fmean
from time import perf_counter

from ..retrieval.applicability import assess_applicability
from ..retrieval.evidence_policy import INITIAL_E5_POLICY
from .medical_rag_cases import APPROVED_LOCATION_SEEDS, MEDICAL_CASES


def _matched_sources(chunk, approval, anchors):
    if approval is None or approval.chunk is not chunk or not chunk.source_offsets_known or not chunk.source_ranges:
        return set()
    return {
        key for key, anchor in anchors.items()
        if chunk.document_id == anchor.document_id
        and approval.permission.source_file_sha256.lower() == anchor.source_sha256
        and all(anchor.page == span.pdf_page and anchor.start <= span.start < span.end <= anchor.end
                for span in chunk.source_ranges)
    }


def evaluate_medical_cases(search, approval_for, *, cases=MEDICAL_CASES, anchors=APPROVED_LOCATION_SEEDS):
    """Use an explicitly constructed reviewed corpus and local E5-backed search.

    Source seeds measure retrieval of vetted locations. Pending gold cases are
    counted separately rather than treated as failures or evidence of safety.
    """
    recalls, sufficiency, timing = [], [], []
    source_valid = source_total = applicability_valid = applicability_total = 0
    evaluated = Counter()
    for case in cases:
        if case.expected == "pending_gold":
            evaluated["pending_gold"] += 1
            continue
        start = perf_counter()
        response = search.search_for_patient(case.questions, case.patient, policy=INITIAL_E5_POLICY, top_k=5)
        timing.append(1000 * (perf_counter() - start))
        if response.status == "insufficient_evidence" and not response.hits and response.missing_fields:
            evaluated["additional_information_requested"] += 1
        found = [set() for _ in case.questions]
        for hit in response.hits:
            family = (hit.chunk, *hit.related_evidence)
            family_matches = [_matched_sources(chunk, approval_for(chunk.chunk_id), anchors) for chunk in family]
            source_total += len(family)
            source_valid += sum(bool(match) for match in family_matches)
            applicability_total += 1
            matched_clauses = [
                index for index, question in enumerate(case.questions)
                if
                all(assess_applicability(case.patient, chunk.medical_context, question.intent).status == "applicable"
                    for chunk in family)
            ]
            applicability_valid += bool(matched_clauses)
            for index in matched_clauses:
                found[index].update(family_matches[0])
        if case.expected == "source_seed":
            if len(case.required) != len(case.questions) or any(not group or not group <= anchors.keys() for group in case.required):
                raise ValueError("Inconsistent expected evidence groups")
            coverage = sum(bool(group & sources) for group, sources in zip(case.required, found, strict=True)) / len(case.required)
            recalls.append(coverage)
            sufficiency.append(coverage == 1 and response.status == "evidence_found" and bool(response.hits))
        else:
            sufficiency.append(response.status == "insufficient_evidence" and not response.hits)
        evaluated[case.expected] += 1
    return {
        "cases": dict(evaluated),
        "source_group_recall_at_5_per_clause": fmean(recalls) if recalls else None,
        "evidence_sufficiency_accuracy": fmean(sufficiency) if sufficiency else None,
        "audited_source_location_accuracy": source_valid / source_total if source_total else None,
        "structured_applicability_pass_rate": applicability_valid / applicability_total if applicability_total else None,
        "mean_search_ms": fmean(timing) if timing else None,
    }


if __name__ == "__main__":
    # Inventory is deliberately the only CLI mode. Real evaluation requires
    # live approvals and a reviewed corpus provided by the authorized caller.
    print(json.dumps({
        "execution": "inventory_only",
        "cases": len(MEDICAL_CASES),
        "topics": sorted({case.topic for case in MEDICAL_CASES}),
        "judgments": Counter(case.expected for case in MEDICAL_CASES),
        "documented_anchors": len(APPROVED_LOCATION_SEEDS),
    }, ensure_ascii=True, indent=2))
