"""Load server-managed reviewed inputs and enforce live approval on their use."""

from collections.abc import Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from hashlib import sha256
from importlib import import_module
import json
import logging
import os
from pathlib import Path
import re
from threading import Lock
from urllib.parse import urlsplit

from medical_rag.ingestion.review_gate import ScopedUsagePermission, _permission_is_current
from medical_rag.retrieval.corpus import ReviewedCorpus, ReviewedDocument
from medical_rag.retrieval.embeddings import LocalEmbedder
from medical_rag.retrieval.hybrid_search import EvidenceQuestion

from .chat_knowledge import ChatKnowledge, SourceAttribution


_SHA256 = re.compile(r"[0-9a-f]{64}")
_FACTORY = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*:[A-Za-z_]\w*", re.ASCII)
_APPROVAL_LIMIT = 256 * 1024
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CorpusInputs:
    """The trusted provider supplies reviewed documents without executing retrieval."""

    documents: tuple[ReviewedDocument, ...]
    create_embedder: Callable[[], LocalEmbedder]
    plan_questions: Callable[[str], tuple[EvidenceQuestion, ...]]
    attribution: Mapping[tuple[str, str, str], SourceAttribution]


def _json_value(value):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, frozenset):
        return sorted(value)
    raise TypeError("Unsupported approval field")


def approval_digest(document: ReviewedDocument, source: SourceAttribution) -> str:
    """Digest for the operator's activation record, including exact review and attribution."""
    payload = {
        "schema": "fitif.chat.corpus-approval.v1",
        "document_id": document.parsed.document_id,
        "version": document.version,
        "source_file_sha256": document.source_file_sha256.lower(),
        "permission": asdict(document.permission),
        "reviews": [asdict(review) for review in document.reviews],
        "attribution": asdict(source),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                         allow_nan=False, default=_json_value).encode("utf-8")
    return sha256(encoded).hexdigest()


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate approval file key")
        result[key] = value
    return result


def _active_approvals(path: Path) -> frozenset[str]:
    try:
        if not path.is_absolute() or not path.is_file():
            return frozenset()
        with path.open("rb") as source:
            raw = source.read(_APPROVAL_LIMIT + 1)
        if len(raw) > _APPROVAL_LIMIT:
            return frozenset()
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_keys)
        if not isinstance(value, dict) or value.keys() != {"active_approvals"}:
            return frozenset()
        approvals = value["active_approvals"]
        if not isinstance(approvals, list) or not all(
            isinstance(item, str) and _SHA256.fullmatch(item) for item in approvals
        ):
            return frozenset()
        unique = frozenset(approvals)
        return unique if len(unique) == len(approvals) else frozenset()
    except (OSError, ValueError, RecursionError):
        return frozenset()


def _https_url(value: str) -> bool:
    try:
        url = urlsplit(value)
        return (
            url.scheme == "https" and bool(url.hostname) and url.username is None and url.password is None
            and url.port in (None, 443) and not any(ch.isspace() or ord(ch) < 32 or ch == "\\" for ch in value)
        )
    except ValueError:
        return False


def _valid_attribution(source) -> bool:
    return (
        isinstance(source, SourceAttribution)
        and all(isinstance(getattr(source, field.name), str) for field in fields(source))
        and all(value.strip() for value in (source.title, source.publisher, source.author_credit))
        and _https_url(source.source_url) and _https_url(source.license_url)
    )


class _LiveReviewedCorpus(ReviewedCorpus):
    def __init__(self, path: Path, activation: dict[str, set[str]]):
        super().__init__()
        self._path = path
        self._activation = activation.copy()

    def _remove_expired(self):
        # The corpus checks eligibility here before ranking, embedding and evidence access.
        if self._activation:
            active = _active_approvals(self._path)
            for document_id, digests in tuple(self._activation.items()):
                if not digests <= active:
                    self.invalidate_document(document_id)
                    del self._activation[document_id]
        super()._remove_expired()


class _ManagedKnowledge(ChatKnowledge):
    def __init__(self, inputs, documents, sources, path, activation):
        self._live_corpus = _LiveReviewedCorpus(path, activation)
        self._lock = Lock()
        super().__init__(documents, inputs.create_embedder(), inputs.plan_questions, sources)

    def _make_corpus(self) -> ReviewedCorpus:
        return self._live_corpus

    def search_for_patient(self, questions, patient):
        with self._lock:
            return super().search_for_patient(questions, patient)

    def evidence_for_prompt(self, response):
        with self._lock:
            return super().evidence_for_prompt(response)


def load_chat_knowledge(factory_spec: str, path: Path) -> ChatKnowledge | None:
    """Select only live, dated approvals supplied by a trusted deployment module."""
    if not _FACTORY.fullmatch(factory_spec):
        raise ValueError("Expected a trusted corpus module and function")
    active = _active_approvals(path)
    if not active:
        return None
    module, name = factory_spec.split(":")
    factory = getattr(import_module(module), name)
    inputs = factory()
    if not isinstance(inputs, CorpusInputs) or not isinstance(inputs.documents, tuple):
        raise ValueError("Invalid corpus factory result")
    if not isinstance(inputs.attribution, Mapping) or not callable(inputs.create_embedder) or not callable(inputs.plan_questions):
        raise ValueError("Invalid corpus factory configuration")

    documents, sources, activation = [], {}, {}
    for document in inputs.documents:
        if not isinstance(document, ReviewedDocument) or not isinstance(document.permission, ScopedUsagePermission):
            continue
        permission = document.permission
        if permission.valid_from is None or permission.expires_at is None or not _permission_is_current(permission):
            continue
        if not isinstance(document.source_file_sha256, str) or not _SHA256.fullmatch(document.source_file_sha256.lower()):
            continue
        key = document.parsed.document_id, document.version, document.source_file_sha256.lower()
        source = inputs.attribution.get(key)
        if not _valid_attribution(source):
            continue
        digest = approval_digest(document, source)
        if digest in active:
            documents.append(document)
            sources[key] = source
            activation.setdefault(key[0], set()).add(digest)
    if not documents:
        return None
    knowledge = _ManagedKnowledge(inputs, tuple(documents), sources, path, activation)
    return knowledge if knowledge.corpus.embedding_candidates() else None


@asynccontextmanager
async def rag_lifespan(app):
    factory = os.environ.get("FITIF_RAG_FACTORY", "")
    approvals = os.environ.get("FITIF_RAG_APPROVALS_FILE", "")
    if not factory and not approvals:
        yield
        return

    app.state.chat_knowledge = None
    if factory and approvals:
        try:
            app.state.chat_knowledge = load_chat_knowledge(factory, Path(approvals))
        except Exception:
            # Do not log configuration values, approval records or document text.
            logger.error("Medical RAG startup failed; evidence-based responses are disabled")
    if app.state.chat_knowledge is None:
        logger.warning("No active medical RAG corpus configured")
    try:
        yield
    finally:
        app.state.chat_knowledge = None
