"""Prepare an Ollama model on demand without keeping it resident indefinitely."""

from dataclasses import dataclass
import json
import os
from threading import Lock
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.request import Request

from fastapi import HTTPException

from .local_http import local_opener


_READY_PROBE_TIMEOUT = 5
_prepare_lock = Lock()


def _seconds(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, default))
    except ValueError:
        value = 0
    if not minimum <= value <= maximum:
        raise HTTPException(503, f"Gemma 실행 설정 {name}을 확인해 주세요.")
    return value


@dataclass(frozen=True)
class OllamaSettings:
    load_timeout: int
    inference_timeout: int
    keep_alive: int

    @classmethod
    def from_environment(cls):
        return cls(
            _seconds("FITIF_OLLAMA_LOAD_TIMEOUT_SECONDS", 180, 1, 300),
            _seconds("FITIF_OLLAMA_INFERENCE_TIMEOUT_SECONDS", 120, 1, 300),
            _seconds("FITIF_OLLAMA_KEEP_ALIVE_SECONDS", 30, 1, 120),
        )


def _load_timeout():
    return HTTPException(504, "Gemma 모델을 준비하는 시간이 초과됐어요.")


def _remaining(deadline: float) -> float:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise _load_timeout()
    return remaining


def _control_request(request, timeout):
    try:
        with local_opener.open(request, timeout=timeout) as response:
            return json.load(response)
    except HTTPError as error:
        with error:
            if error.code == 404 and request.get_method() == "POST":
                raise HTTPException(503, "설정한 Gemma 모델을 Ollama에서 찾지 못했어요.") from None
            if error.code in (408, 504):
                raise _load_timeout() from None
            if error.code in (429, 503):
                raise HTTPException(503, "Gemma 모델을 준비할 자원이 부족하거나 서버가 사용 중이에요.") from None
        raise HTTPException(502, "Ollama에서 Gemma 모델 준비 요청을 처리하지 못했어요.") from None
    except TimeoutError:
        raise _load_timeout() from None
    except URLError as error:
        if isinstance(error.reason, TimeoutError):
            raise _load_timeout() from None
        raise HTTPException(503, "Gemma 서버에 연결할 수 없어요.") from None
    except OSError:
        raise HTTPException(503, "Gemma 서버에 연결할 수 없어요.") from None
    except ValueError:
        raise HTTPException(502, "Gemma 준비 응답 형식을 확인할 수 없어요.") from None


def _model_tag(name: str) -> str:
    return name if ":" in name.rsplit("/", 1)[-1] else f"{name}:latest"


def _model_ready(base_url: str, model: str, context_tokens: int, deadline: float) -> bool:
    payload = _control_request(Request(f"{base_url}/api/ps"), min(_READY_PROBE_TIMEOUT, _remaining(deadline)))
    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list) or any(not isinstance(item, dict) for item in models):
        raise HTTPException(502, "Gemma 준비 상태 응답 형식을 확인할 수 없어요.")
    for item in models:
        name = item.get("model") or item.get("name")
        if not isinstance(name, str) or _model_tag(name) != _model_tag(model):
            continue
        # Ollama can reload a runner when num_ctx changes, even if it was larger.
        context = item.get("context_length")
        if type(context) is int and context == context_tokens:
            return True
    return False


def ensure_model_ready(base_url: str, model: str, context_tokens: int, settings: OllamaSettings) -> None:
    """Serialize readiness requests and require a completed empty generation before inference."""
    deadline = monotonic() + settings.load_timeout
    if not _prepare_lock.acquire(timeout=_remaining(deadline)):
        raise _load_timeout()
    try:
        # /api/ps can list a model while its runner is still loading.
        # An empty request waits for the runner and reuses it when already ready.
        body = {
            "model": model, "prompt": "", "stream": False, "keep_alive": settings.keep_alive,
            "options": {"num_ctx": context_tokens},
        }
        request = Request(
            f"{base_url}/api/generate", data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        result = _control_request(request, _remaining(deadline))
        if not isinstance(result, dict) or result.get("done") is not True:
            raise HTTPException(502, "Gemma 모델 준비 완료를 확인할 수 없어요.")
        if not _model_ready(base_url, model, context_tokens, deadline):
            raise HTTPException(503, "Gemma 모델이 아직 준비되지 않았어요.")
    finally:
        _prepare_lock.release()
