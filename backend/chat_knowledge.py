"""Explicit composition point for a permission-gated local RAG snapshot."""

from dataclasses import dataclass
from typing import Callable

from medical_rag.ingestion.review_gate import TextRange, UsageOperation, is_usage_allowed
from medical_rag.retrieval.applicability import PatientContext
from medical_rag.retrieval.corpus import ReviewedCorpus, ReviewedDocument
from medical_rag.retrieval.embeddings import LocalEmbedder
from medical_rag.retrieval.evidence_policy import INITIAL_E5_POLICY
from medical_rag.retrieval.hybrid_search import EvidenceQuestion, HybridMedicalSearch


@dataclass(frozen=True)
class SourceAttribution:
    title: str
    publisher: str
    author_credit: str
    source_url: str
    license_url: str
    change_notice: str


class ChatKnowledge:
    """Only the server configures the planner, reviewed documents and attributions."""

    def __init__(
        self, documents: tuple[ReviewedDocument, ...], embedder: LocalEmbedder,
        plan_questions: Callable[[str], tuple[EvidenceQuestion, ...]],
        attribution: dict[tuple[str, str, str], SourceAttribution],
    ):
        self.corpus = self._make_corpus()
        self.corpus.rebuild(documents)
        self.search = HybridMedicalSearch(self.corpus, embedder, minimum_similarity=INITIAL_E5_POLICY.minimum_similarity)
        self.search.rebuild_vectors()
        self.plan_questions = plan_questions
        self._attribution = dict(attribution)
        self._pages = {
            (doc.parsed.document_id, doc.version, doc.source_file_sha256.lower()): {
                page.page_number: page.text for page in doc.parsed.pages
            } for doc in documents
        }

    def _make_corpus(self) -> ReviewedCorpus:
        return ReviewedCorpus()

    def search_for_patient(self, questions, patient: PatientContext):
        return self.search.search_for_patient(questions, patient, policy=INITIAL_E5_POLICY)

    def evaluate(self, **options):
        """Run the existing source and sufficiency benchmark on this snapshot."""
        from medical_rag.evaluation.medical_rag_benchmark import evaluate_medical_cases

        return evaluate_medical_cases(self.search, self.corpus.approval_for, **options)

    def evidence_for_prompt(self, response):
        """Return exact live text and citations or deny the entire evidence bundle."""
        chunks = {chunk.chunk_id: chunk for hit in response.hits for chunk in (hit.chunk, *hit.related_evidence)}
        evidence = []
        for chunk in chunks.values():
            approval = self.corpus.approval_for(chunk.chunk_id)
            if approval is None or approval.chunk is not chunk:
                return ()
            digest = approval.permission.source_file_sha256.lower()
            key = (chunk.document_id, chunk.version, digest)
            pages = self._pages.get(key, {})
            attribution = self._attribution.get(key)
            if attribution is None or not chunk.matches_source(pages):
                return ()
            if not all(is_usage_allowed(
                approval.permission, UsageOperation.CITE_WITH_ATTRIBUTION,
                document_id=chunk.document_id, doi=chunk.doi, version=chunk.version,
                source_file_sha256=digest, pdf_page=span.pdf_page,
                source_range=TextRange(span.start, span.end), page_text=pages.get(span.pdf_page),
                isbn_edition=chunk.isbn_edition,
            ) for span in chunk.source_ranges):
                return ()
            evidence.append((chunk, attribution))
        # A later permission check may have expired a required companion.
        if any((record := self.corpus.approval_for(key)) is None or record.chunk is not chunk
               for key, chunk in chunks.items()):
            return ()
        return tuple(evidence)
