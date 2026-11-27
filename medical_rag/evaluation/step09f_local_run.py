"""Run the locally verified subset of the 2026-11-27 STEP 09-F decision."""

import argparse
from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from statistics import fmean
from unittest.mock import patch

from ..ingestion.chunker import IsbnEdition
from ..ingestion.document_profiles import load_document_profiles
from ..ingestion.medical_context import ApplicabilityRules, EvidenceRole, MedicalContext
from ..ingestion.parser_profiles import resolve_parser_profile
from ..ingestion.review_gate import ScopedUsagePermission, TextRange, TextReview, UsageOperation, UsageRange, is_usage_allowed
from ..ingestion.source_intake import ExtractionScope, ProfileExtractionApproval, VERSION, intake_profile_pdf
from ..retrieval.corpus import ReviewedCorpus, ReviewedDocument
from ..retrieval.e5_embedder import E5SmallEmbedder
from ..retrieval.evidence_policy import INITIAL_E5_POLICY
from ..retrieval.hybrid_search import EvidenceSearchPolicy, HybridMedicalSearch
from ..retrieval.query_expansion import expand_korean_query
from .medical_rag_benchmark import _matched_sources, evaluate_medical_cases
from .medical_rag_cases import ADA_EASD, APPROVED_LOCATION_SEEDS, EvidenceAnchor, MEDICAL_CASES, WHO_TOOLKIT


REGISTERED = datetime.fromisoformat("2026-11-27T16:42:02.833619+09:00")
WHO_2020 = "who-physical-activity-sedentary-behaviour-2020"
EXTRACTION = {
    ADA_EASD: ("Management of type 2 diabetes, 2026. A consensus report by the American Diabetes "
               "Association (ADA) and the European Association for the Study of Diabetes (EASD).pdf",
               "2026-11-26T13:10:25.838055+09:00", "2026-12-26T13:10:25.838055+09:00",
               "FIRST_DOCUMENT_PERMISSION.md", VERSION),
    WHO_TOOLKIT: ("Promoting Physical Activity for Older People2023.pdf",
                  "2026-11-27T11:55:55.909929+09:00", "2026-12-27T11:55:55.909929+09:00",
                  "WHO_SOURCE_REVIEW.md", None),
    WHO_2020: ("WHO guidelines on physical activity and sedentary behaviour.pdf",
               "2026-11-27T11:55:55.909929+09:00", "2026-12-27T11:55:55.909929+09:00",
               "WHO_SOURCE_REVIEW.md", None),
}
PAGE_HASHES = {
    (ADA_EASD, 10): "8d82d8741a7102918f44fd2130a2076d3b62d051fc5881b01b97d2d5f4986b02",
    (ADA_EASD, 30): "8ced413cc23958227a8198b0f2f3a067901f39acf2e4803e79628e1bc6af7b94",
    (WHO_TOOLKIT, 19): "4d96f68d74b5e00b541238c101a6dc8b7498e74b22156eb036a16246b92c927f",
}
RANGES = {
    "A26-original": ("68a6a6b2e85e41ef4f2eb5aac1ee16f015efa95a4af409cc5ce2bbc92218298e", "Diet quality and eating patterns", ("mediterranean_diet_information",)),
    "A26-A": ("685fe5c982900a198ad3c3610ad4acff65928859a65733ccfd224a74706cfdf8", "Diet quality and eating patterns", ("low_carbohydrate_information",)),
    "A26-B": ("345221f240f4aa6759046264ece5b25e70cf36b0ed774dbdea0b604880239975", "Health behaviours", ("behavior_goal_information",)),
    "A26-G": ("e6b8f88642e7dcf9b0a3a8c0d96613b146d8f6a6df22ade3c1cfede692a23adb", "Health behaviours", ("nutrition_support_information",)),
    "A26-H": ("41a4e8595a54b9358b078ac288dc0b20f5e4e7b144270dafcce84ef1dbc374ad", "Health behaviours", ("smoking_cessation_information",)),
    "W23-01": ("ae0b1a30529adbace84ad4eae8f891e987f7261549dc81bce2baa74a20d9bc00", "2.1 Educate and encourage", ("older_adult_community_activity_support",)),
}
OPERATIONS = frozenset({UsageOperation.CHUNK_LOCAL, UsageOperation.SEARCH_BM25_LOCAL,
                        UsageOperation.EMBED, UsageOperation.CITE_WITH_ATTRIBUTION})

# Prior recorded raw page and range hashes. These candidates do not create TextReview grants.
PENDING = {
    "A26-운동": (ADA_EASD, 30, 675, 1374, PAGE_HASHES[ADA_EASD, 30], "cd679be7649788e6640a7c935814a76030fbccbdea9af82c5d574fef8ff332ef"),
    "A26-C": (ADA_EASD, 34, 815, 1646, "47a782cff86c70c680560ce32a37046bd1a3f69739e915ee79055cfe974b36ec", "e7c60549a7c615f06dca7d6c98ce473f733346052ea479c4084337b30fb311b6"),
    "A26-D": (ADA_EASD, 34, 1647, 2072, "47a782cff86c70c680560ce32a37046bd1a3f69739e915ee79055cfe974b36ec", "9228be86e08d634995d6f1422f87a48a8447d27feecf3a9706acc180817b5f31"),
    "A26-E": (ADA_EASD, 26, 1148, 2643, "4eb01895242beeae46456be09e6a0c9a57eff769807cbb938e0ab01506093c14", "d6acc6249edfa55ff4a8ce0b16d7179e7ef33911d0261df84a6b38e904b8e4dd"),
    "A26-F": (ADA_EASD, 27, 1474, 2621, "9b6feedca1397f355e898d1fef3dcf1c1a03bb10a018d845b367f54b5d7c8694", "73fe98ef4a514707878b25f280a7cbb9928bcd43da642cef9edb12fc20dba1e4"),
    "A26-I": (ADA_EASD, 34, 394, 575, "47a782cff86c70c680560ce32a37046bd1a3f69739e915ee79055cfe974b36ec", "c9455231b72eb4d7531ca603669103b5892e6f49ccbfc3c02d817cd5e491e21e"),
    "A26-S09-01": (ADA_EASD, 14, 925, 1912, "f09908fbb66f183adcc7a1817d1778240061c56da59661808d1ee230060708a4", "660b3d6f14a8df48322d3c6ceed6693aca89bc9299ae62a68d277fe022139ba3"),
    "A26-S09-02": (ADA_EASD, 29, 1683, 2011, "365165201f30bc9ee0d6277668e1ce77fd4ea5bdd6dde9e261d53326148fadf9", "adaaf3065c11af92f5e89ba2a5c447054d733cccefe65a62120391338697ec42"),
    "A26-S09-03": (ADA_EASD, 31, 153, 612, "251eaee1b81acea86b048d6c5db5e8eb0b8184bf2425c699136ba619647e141e", "c3d7e6222cfee3eee27d84a096081d7139758e1478a76f95dc2e43d09d1e3035"),
    "W20-01": (WHO_2020, 42, 519, 868, "10ff1052ba3864a880fcdef0ccc8e7b3e28f14a5e853c6996d2a4baaf1e586aa", "53a85cfa87721a52b7daee6bff6b0b813713a2ca76722bf42e1f03d61ea15448"),
    "W20-02": (WHO_2020, 42, 870, 1117, "10ff1052ba3864a880fcdef0ccc8e7b3e28f14a5e853c6996d2a4baaf1e586aa", "47ecca5de6f34a4fd3b4134eb1e85dac309081e6e096a7cf5ce520523f700828"),
    "W20-06": (WHO_2020, 48, 2299, 2532, "62f4728f902088a6bfedb90312bbd0759571cef043d59ee75ebe23b2972ac398", "2879cb17c6307bdff983fe4cd4343452aadbbce7f100d1361293a91c95ccf862"),
    "W20-S09-01": (WHO_2020, 43, 159, 1402, "098ab1f74c6f3d063cfc074a2e85b8c2d7930971971b52a32a1b6fc9b9178088", "c250d4687232c5c3fcd7a490e3ec1bd7769da24b6da0ea67203586da341e22b7"),
    "W20-S09-02": (WHO_2020, 54, 133, 965, "7181f05ae39b206c5b1b929699e96e336efe65514c67df024ad1a3fa7ed1a594", "fd3ea40ea5d25c56237b04edf984822f779e21f984ee4e9548056b8232b79319"),
    "W23-S09-01": (WHO_TOOLKIT, 28, 159, 649, "fd0818389d514e887aeec35c1f9c9f6764b6e6ffd3d39dfd9220a9de31f5cfa9", "4ffef5d0cc8807e50e852169cb0b9c2f74eaa406f46f78acf82aa3fe8e794701"),
    "W23-S09-03": (WHO_TOOLKIT, 36, 167, 555, "8c258d04f91009cb09158df1f12681405de96439b11e996c7e1d5c9be9a22c2c", "5ff41d99d1ebf6685003e686ab15be82dbd67a09425794b2d345b93956dd999c"),
}


def hash_text(text):
    return sha256(text.encode("utf-8")).hexdigest()


def reviewed_documents(sources, preflight, *, inspect_page_range=None, verified=None):
    verified = verified or {}
    if not verified.keys() <= PENDING.keys():
        raise ValueError("Review keys must be inside the STEP 09-F approval")
    for profile in load_document_profiles(sources / "catalog.json"):
        if profile.document_id not in EXTRACTION:
            continue
        key = profile.document_id
        filename, start, end, evidence, version = EXTRACTION[key]
        anchors = {name: anchor for name, anchor in APPROVED_LOCATION_SEEDS.items() if anchor.document_id == key}
        digest = next((anchor.source_sha256 for anchor in anchors.values()), profile.source_file_sha256)
        configuration = resolve_parser_profile(profile)
        expiry = datetime.fromisoformat(end)
        approval = ProfileExtractionApproval(
            key, profile.edition_id, configuration.identifier_kind, configuration.identifier,
            profile.source_url, evidence, "jihwang", datetime.fromisoformat(start), expiry,
            digest, approved=True, allowed_operations=frozenset({UsageOperation.EXTRACT_LOCAL}),
            extraction_scope=ExtractionScope.FULL_DOCUMENT,
        )
        pending = {name: row[1:] for name, row in PENDING.items() if row[0] == key}
        selected = {anchor.page for anchor in anchors.values()} | {row[0] for row in pending.values()}
        parsed = intake_profile_pdf(sources / "raw" / filename, document=profile, approval=approval,
                                    page_numbers=sorted(selected)).parsed
        edition = None if profile.doi else IsbnEdition(profile.edition_id, configuration.identifier_kind, parsed.identifier)
        version = version or profile.edition_id
        reviews, grants = [], []
        pages = {page.page_number: page for page in parsed.pages}
        for name, (page, start, end, page_hash, range_hash) in pending.items():
            text = pages[page].text
            preflight[name] = hash_text(text) == page_hash and hash_text(text[start:end]) == range_hash
            if inspect_page_range:
                inspect_page_range(name, text[start:end], pages[page])
            if name in verified:
                if not preflight[name]:
                    raise ValueError(f"Page or range hash mismatch: {name}")
                anchors[name] = EvidenceAnchor(key, digest, page, start, end)
        for name, anchor in anchors.items():
            if name in verified:
                heading, context, reviewed_at, dependencies = verified[name]
                page_hash, text_hash = pending[name][-2:]
            else:
                text_hash, heading, intents = RANGES[name]
                page_hash = PAGE_HASHES[key, anchor.page]
                reviewed_at = datetime.fromisoformat(
                    "2026-11-27T13:44:49.570838+09:00" if edition else
                    "2026-11-26T13:37:12.535102+09:00" if name == "A26-original" else
                    "2026-11-27T11:38:57.081739+09:00"
                )
                conditions = ("고령층 상담 및 지역사회 자원 연결. 개인 운동처방 제외.",) if edition else (
                    "문헌 교육 범위로만 사용. 개인별 치료·식단 처방 제외.",
                )
                rules = ApplicabilityRules(frozenset(intents), coverage_verified=True,
                                           min_age=65 if edition else None)
                role = (EvidenceRole.STUDY_RESULT if name in {"A26-original", "A26-A"} else
                        EvidenceRole.SUPPORTING if name == "A26-H" else EvidenceRole.DIRECT_RECOMMENDATION)
                context = MedicalContext(limitations=conditions, applicability=rules, evidence_role=role)
                dependencies = ()
            page = pages[anchor.page]
            if hash_text(page.text) != page_hash or hash_text(page.text[anchor.start:anchor.end]) != text_hash:
                raise ValueError(f"Page or range hash mismatch: {name}")
            paths = tuple(path for path in page.section_paths if path[-1] == heading)
            if edition and not page.section_paths:
                paths = ((heading,),)
            if len(paths) != 1:
                raise ValueError(f"Section path mismatch: {name}")
            span = TextRange(anchor.start, anchor.end)
            reviewer_id = "fitif-step09g-review" if name in verified else "jihwang"
            reviews.append(TextReview(key, profile.doi, anchor.page, paths[0], reviewer_id, reviewed_at,
                                      span, text_hash, page_hash, approved=True,
                                      page_reading_order_verified=True, isbn_edition=edition,
                                      body_region_verified=True, application_conditions=context.limitations,
                                      medical_context=context, required_evidence=dependencies))
            grants.append(UsageRange(anchor.page, span, text_hash, OPERATIONS))
        if not grants:
            continue
        permission = ScopedUsagePermission(key, profile.doi, version, "STEP 09-F internal decision 2026-11-27",
                                           digest, tuple(grants), edition, REGISTERED, expiry)
        if not all(is_usage_allowed(
            permission, op, document_id=key, doi=profile.doi, version=version, source_file_sha256=digest,
            pdf_page=grant.pdf_page, source_range=grant.source_range, page_text=pages[grant.pdf_page].text,
            isbn_edition=edition,
        ) for grant in grants for op in OPERATIONS):
            raise PermissionError("The reviewed subset failed operation-by-operation authorization")
        yield ReviewedDocument(parsed, tuple(reviews), version, digest, permission)


def run(sources, model):
    preflight = {}
    documents = tuple(reviewed_documents(sources, preflight))
    corpus = ReviewedCorpus()
    corpus.rebuild(documents)
    embedder = E5SmallEmbedder(model)
    search = HybridMedicalSearch(corpus, embedder, minimum_similarity=0.0)
    search.rebuild_vectors()
    indexed = Counter(chunk.document_id for chunk in corpus.embedding_candidates())
    if set(indexed) != {ADA_EASD, WHO_TOOLKIT}:
        raise RuntimeError("Expected both verified editions to contribute embeddings")
    report = {"embedded_chunks": dict(indexed), "pending_preflight_hash_match": preflight,
              "pending_gold": [], "raw_recall_at_5": {}}
    for mode in ("bm25", "e5_rank_only", "e5_082", "rrf_082"):
        policy = {
            "e5_rank_only": EvidenceSearchPolicy("vector", 1e-9),
            "e5_082": EvidenceSearchPolicy("vector", 0.82),
            "rrf_082": INITIAL_E5_POLICY,
        }.get(mode)
        scores = []
        for case in MEDICAL_CASES:
            if case.expected == "pending_gold" and mode == "bm25":
                report["pending_gold"].append(case.case_id)
            if case.expected != "source_seed":
                continue
            for question, expected in zip(case.questions, case.required, strict=True):
                hits = (
                    corpus.search(expand_korean_query(question.text).lexical_query)
                    if mode == "bm25" else search._search(question.text, 5, policy)
                )
                matched = set().union(*(_matched_sources(hit.chunk, corpus.approval_for(hit.chunk.chunk_id),
                                                       APPROVED_LOCATION_SEEDS) for hit in hits))
                scores.append(bool(matched & expected))
        report["raw_recall_at_5"][mode] = fmean(scores)
    report["applicability"] = evaluate_medical_cases(search, corpus.approval_for)
    corpus.invalidate_document(ADA_EASD)
    search._prune_vectors()
    assert all(chunk.document_id != ADA_EASD for chunk in search._indexed_chunks.values())
    assert all(hit.chunk.document_id != ADA_EASD for hit in corpus.search("diet"))
    with patch("medical_rag.ingestion.review_gate._utc_now",
               return_value=max(doc.permission.expires_at for doc in documents)):
        assert not corpus.embedding_candidates()
        search._prune_vectors()
        assert not search._index and not corpus.search("activity")
    report["revocation_and_expiry"] = "passed"
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, default=Path("medical_rag/sources"))
    parser.add_argument("--model", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.sources, args.model), indent=2))
