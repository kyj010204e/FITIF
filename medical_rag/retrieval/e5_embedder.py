"""CPU-only multilingual E5 inference from a provisioned local snapshot."""

from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from .embeddings import EmbeddingInputError, _unit_vector


MODEL_ID = "intfloat/multilingual-e5-small"
MODEL_REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
MAX_TOKENS = 512
_REQUIRED_FILES = ("config.json", "model.safetensors", "tokenizer.json", "tokenizer_config.json")


@dataclass(frozen=True)
class EncodedText:
    vector: tuple[float, ...]
    token_count: int
    truncated: bool


class E5SmallEmbedder:
    """Implement LocalEmbedder. Single-item retrieval rejects truncated inputs."""

    dimension = 384

    def __init__(self, model_dir: Path, *, batch_size: int = 8) -> None:
        if type(batch_size) is not int or batch_size < 1:
            raise ValueError("Batch size must be a positive integer")
        path = Path(model_dir).resolve()
        missing = [name for name in _REQUIRED_FILES if not (path / name).is_file()]
        if missing:
            raise FileNotFoundError(f"Local E5 snapshot is missing: {', '.join(missing)}")
        try:
            import torch
            from transformers import AutoModel, AutoTokenizer
        except ImportError as exc:
            raise RuntimeError("Install the approved CPU torch and Transformers dependencies first") from exc
        offline = {"local_files_only": True, "trust_remote_code": False}
        self._tokenizer = AutoTokenizer.from_pretrained(str(path), use_fast=True, **offline)
        self._model = AutoModel.from_pretrained(str(path), use_safetensors=True, **offline)
        if self._model.config.hidden_size != self.dimension:
            raise ValueError("Expected a 384-dimensional multilingual-e5-small snapshot")
        self._model.to("cpu").eval()
        self._torch = torch
        self._batch_size = batch_size

    def embed_query(self, text: str) -> tuple[float, ...]:
        return self.embed_queries((text,))[0].vector

    def embed_passage(self, text: str) -> tuple[float, ...]:
        return self.embed_passages((text,))[0].vector

    def embed_queries(self, texts: Sequence[str], *, allow_truncation: bool = False) -> tuple[EncodedText, ...]:
        return self._encode(texts, "query: ", allow_truncation)

    def embed_passages(self, texts: Sequence[str], *, allow_truncation: bool = False) -> tuple[EncodedText, ...]:
        return self._encode(texts, "passage: ", allow_truncation)

    def _encode(self, texts: Sequence[str], prefix: str, allow_truncation: bool) -> tuple[EncodedText, ...]:
        if isinstance(texts, str) or any(not isinstance(text, str) or not text.strip() for text in texts):
            raise EmbeddingInputError("Expected a sequence of nonempty texts")
        results = []
        for start in range(0, len(texts), self._batch_size):
            batch = [prefix + text for text in texts[start:start + self._batch_size]]
            counts = self._tokenizer(
                batch, add_special_tokens=True, truncation=False, return_length=True,
                verbose=False,
            )["length"]
            if any(count > MAX_TOKENS for count in counts) and allow_truncation is not True:
                raise EmbeddingInputError(f"E5 input exceeds {MAX_TOKENS} tokens including prefix and special tokens")
            inputs = self._tokenizer(
                batch, add_special_tokens=True, max_length=MAX_TOKENS,
                padding=True, truncation=True, return_tensors="pt",
            )
            with self._torch.inference_mode():
                states = self._model(**inputs).last_hidden_state
                mask = inputs["attention_mask"].unsqueeze(-1)
                pooled = states.masked_fill(~mask.bool(), 0.0).sum(dim=1) / mask.sum(dim=1)
            results.extend(
                EncodedText(_unit_vector(vector, self.dimension), count, count > MAX_TOKENS)
                for vector, count in zip(pooled.tolist(), counts, strict=True)
            )
        return tuple(results)
