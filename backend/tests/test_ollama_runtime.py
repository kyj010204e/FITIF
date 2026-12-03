from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from threading import Event
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from fastapi import HTTPException

from backend.ollama_runtime import OllamaSettings, ensure_model_ready
from backend.routers.gemma_chat import call_ollama


BASE = "http://127.0.0.1:11434"
MODEL = "gemma4:12b"
READY = {"models": [{"model": MODEL, "context_length": 4096}]}
UNLOADED = {"models": []}
ANSWER = {"message": {"content": "synthetic answer"}}
MESSAGES = [{"role": "user", "content": "synthetic request"}]


def reply(payload):
    return io.StringIO(json.dumps(payload))


def http_error(code):
    return HTTPError(BASE, code, "synthetic error", {}, io.BytesIO(b""))


class OllamaRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "FITIF_GEMMA_MODEL": MODEL,
            "FITIF_OLLAMA_URL": BASE,
            "FITIF_OLLAMA_LOAD_TIMEOUT_SECONDS": "180",
            "FITIF_OLLAMA_INFERENCE_TIMEOUT_SECONDS": "41",
            "FITIF_OLLAMA_KEEP_ALIVE_SECONDS": "30",
        }))
        self.open = self.enterContext(patch("backend.local_http.local_opener.open"))

    def configure(self, *steps):
        self.open.reset_mock()
        self.open.side_effect = iter(step if isinstance(step, BaseException) else reply(step) for step in steps)

    def urls(self):
        return [call.args[0].full_url.removeprefix(BASE) for call in self.open.call_args_list]

    def assert_failure(self, status, detail, expected_urls):
        with self.assertRaises(HTTPException) as caught:
            call_ollama(MESSAGES)
        self.assertEqual(caught.exception.status_code, status)
        self.assertIn(detail, caught.exception.detail)
        self.assertEqual(self.urls(), expected_urls)

    def test_cold_start_preloads_without_prompt_and_uses_separate_timeouts(self):
        self.configure({"done": True}, READY, ANSWER)
        self.assertEqual(call_ollama(MESSAGES), "synthetic answer")
        self.assertEqual(self.urls(), ["/api/generate", "/api/ps", "/api/chat"])
        preload, confirm, chat = self.open.call_args_list
        self.assertEqual(confirm.args[0].get_method(), "GET")
        self.assertEqual(preload.args[0].get_method(), "POST")
        self.assertEqual(json.loads(preload.args[0].data), {
            "model": MODEL, "prompt": "", "stream": False, "keep_alive": 30, "options": {"num_ctx": 4096},
        })
        self.assertLessEqual(confirm.kwargs["timeout"], 5)
        self.assertGreater(preload.kwargs["timeout"], 170)
        self.assertLessEqual(preload.kwargs["timeout"], 180)
        self.assertEqual(chat.kwargs["timeout"], 41)
        body = json.loads(chat.args[0].data)
        self.assertEqual(body["messages"], MESSAGES)
        self.assertEqual(body["keep_alive"], 30)
        self.assertEqual(body["options"]["num_ctx"], 4096)

    def test_warm_model_uses_a_completed_empty_probe_and_finite_retention(self):
        self.configure({"done": True, "done_reason": "load"}, READY, ANSWER)
        self.assertEqual(call_ollama(MESSAGES), "synthetic answer")
        self.assertEqual(self.urls(), ["/api/generate", "/api/ps", "/api/chat"])
        self.assertEqual(json.loads(self.open.call_args.args[0].data)["keep_alive"], 30)

    def test_unrelated_tag_and_different_or_unverified_context_do_not_count_as_ready(self):
        wrong = {"models": [{"model": "gemma4:other", "context_length": 4096},
                            {"model": MODEL, "context_length": 2048},
                            {"model": MODEL, "context_length": 8192},
                            {"model": MODEL},
                            {"model": MODEL, "context_length": True}]}
        self.configure({"done": True}, wrong)
        self.assert_failure(503, "아직 준비되지", ["/api/generate", "/api/ps"])

    def test_malformed_status_and_incomplete_preload_do_not_send_patient_prompt(self):
        self.configure({"done": True}, {"models": [None]})
        self.assert_failure(502, "준비 상태", ["/api/generate", "/api/ps"])
        self.configure({"done": False})
        self.assert_failure(502, "준비 완료", ["/api/generate"])

    def test_load_timeout_and_inference_timeout_have_distinct_responses(self):
        for error in (TimeoutError(), URLError(TimeoutError()), http_error(504)):
            with self.subTest(error=error):
                self.configure(error)
                self.assert_failure(504, "준비하는 시간", ["/api/generate"])
        for error in (TimeoutError(), http_error(504)):
            self.configure({"done": True}, READY, error)
            self.assert_failure(504, "추론 응답 시간", ["/api/generate", "/api/ps", "/api/chat"])

    def test_connection_busy_and_missing_model_errors_do_not_fall_back_to_inference(self):
        self.configure(URLError("synthetic connection refused"))
        self.assert_failure(503, "연결할 수", ["/api/generate"])
        self.configure(http_error(503))
        self.assert_failure(503, "사용 중", ["/api/generate"])
        self.configure(http_error(404))
        self.assert_failure(503, "찾지 못했", ["/api/generate"])
        self.configure({"done": True}, http_error(404))
        self.assert_failure(502, "준비 요청", ["/api/generate", "/api/ps"])

    def test_loading_deadline_includes_final_readiness_probe(self):
        self.configure({"done": True})
        with patch("backend.ollama_runtime.monotonic", side_effect=[0, 0, 179, 181]):
            self.assert_failure(504, "준비하는 시간", ["/api/generate"])
        self.assertEqual(self.open.call_args.kwargs["timeout"], 1)

    def test_invalid_settings_and_non_loopback_url_fail_before_any_request(self):
        for key, value in (("FITIF_OLLAMA_KEEP_ALIVE_SECONDS", "-1"),
                           ("FITIF_OLLAMA_KEEP_ALIVE_SECONDS", "121"),
                           ("FITIF_OLLAMA_LOAD_TIMEOUT_SECONDS", "bad"),
                           ("FITIF_OLLAMA_INFERENCE_TIMEOUT_SECONDS", "0")):
            with self.subTest(key=key, value=value), patch.dict(os.environ, {key: value}):
                self.assert_failure(503, key, [])
        with patch.dict(os.environ, {"FITIF_OLLAMA_URL": "http://example.invalid:11434"}):
            self.assert_failure(503, "연결 설정", [])

    def test_concurrent_preparation_waits_for_the_first_readiness_confirmation(self):
        preload_started, release_preload, second_started = Event(), Event(), Event()
        loaded = False

        def upstream(request, **_kwargs):
            nonlocal loaded
            if request.full_url.endswith("/api/ps"):
                return reply(READY if loaded else UNLOADED)
            preload_started.set()
            if not release_preload.wait(5):
                raise AssertionError("Timed out waiting for test to release preload")
            loaded = True
            return reply({"done": True})

        def second():
            second_started.set()
            return ensure_model_ready(BASE, MODEL, 4096, OllamaSettings(10, 10, 30))

        self.open.side_effect = upstream
        with ThreadPoolExecutor(max_workers=2) as pool:
            try:
                first = pool.submit(ensure_model_ready, BASE, MODEL, 4096, OllamaSettings(10, 10, 30))
                self.assertTrue(preload_started.wait(5))
                other = pool.submit(second)
                self.assertTrue(second_started.wait(5))
                self.assertEqual(self.urls(), ["/api/generate"])
            finally:
                release_preload.set()
            first.result(timeout=5)
            other.result(timeout=5)
        self.assertEqual(self.urls(), ["/api/generate", "/api/ps", "/api/generate", "/api/ps"])
