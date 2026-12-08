import io
import json
import os
import socket
import unittest
from urllib.error import URLError
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.chat_knowledge import ChatKnowledge, SourceAttribution
from backend.main import app
from backend.measurement_planner import planner_messages, prior_user_turns
from backend.routers.gemma_chat import ChatMessage
from backend.routers.auth import create_access_token
from llm_app import glucose_api, main as legacy_chat
from medical_rag.ingestion.medical_context import ApplicabilityRules, MedicalContext
from medical_rag.ingestion.review_gate import UsageOperation
from medical_rag.retrieval.hybrid_search import EvidenceQuestion
from medical_rag.tests.test_hybrid_search import SyntheticEmbedder, _with_embed
from medical_rag.tests.test_reviewed_corpus import _fixture


class ChatRagIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.key = "synthetic-auth-signing-key-chat-tests"
        self.enterContext(patch.dict(os.environ, {"JWT_SECRET_KEY": self.key, "FITIF_GEMMA_MODEL": "synthetic-model"}))
        self.enterContext(patch("psycopg2.connect", side_effect=AssertionError("Unexpected real DB connection")))
        auth_db = self.enterContext(patch("backend.routers.auth.get_connection"))
        auth_db.return_value.cursor.return_value.__enter__.return_value.fetchone.return_value = (901, "synthetic", None)
        self.context_db = self.enterContext(patch("backend.patient_context.get_connection"))
        self.cursor = self.context_db.return_value.cursor.return_value.__enter__.return_value
        self.cursor.fetchone.return_value = (1940,)
        self.enterContext(patch("backend.routers.gemma_chat.ensure_model_ready"))
        self.model = self.enterContext(patch("backend.routers.gemma_chat.local_opener.open"))
        self.model.side_effect = lambda *_args, **_kw: io.StringIO('{"message":{"content":"합성 응답"}}')
        old = getattr(app.state, "chat_knowledge", None)
        self.addCleanup(setattr, app.state, "chat_knowledge", old)
        app.state.chat_knowledge = None
        self.client = self.enterContext(TestClient(app))
        self.legacy_client = self.enterContext(TestClient(legacy_chat.app))
        self.enterContext(patch.object(socket.socket, "connect", side_effect=AssertionError("Unexpected network")))

    def install(self, *, min_age=65, allow_cite=True, valid_from=None, expires_at=None, question_planner=None):
        document = _with_embed(_fixture("synthetic", terms="Sync settings"))
        review, = document.reviews
        grant, = document.permission.ranges
        if allow_cite:
            grant = replace(grant, allowed_operations=grant.allowed_operations | {UsageOperation.CITE_WITH_ATTRIBUTION})
        context = MedicalContext(applicability=ApplicabilityRules(frozenset({"settings"}), True, min_age=min_age))
        document = replace(
            document, reviews=(replace(review, medical_context=context),),
            permission=replace(document.permission, ranges=(grant,), valid_from=valid_from, expires_at=expires_at),
        )
        source = SourceAttribution("Synthetic source", "Synthetic publisher", "Synthetic author", "https://example.invalid/source",
                                   "https://example.invalid/license", "Synthetic")
        app.state.chat_knowledge = ChatKnowledge(
            (document,), SyntheticEmbedder(),
            question_planner or (lambda text: (EvidenceQuestion(text, "settings"),)),
            {(document.parsed.document_id, document.version, document.source_file_sha256): source},
        )

    def request(self, *, authorized=True, **fields):
        headers = {"Authorization": "Bearer " + create_access_token(901, self.key)} if authorized else {}
        payload = {"messages": [{"role": "user", "content": "설정 동기화"}], **fields}
        return self.client.post("/api/chat", json=payload, headers=headers)

    def test_authentication_and_request_member_override_are_rejected(self):
        self.install()
        self.assertEqual(self.request(authorized=False).status_code, 401)
        self.assertEqual(self.request(member_id=902).status_code, 422)
        self.context_db.assert_not_called()
        self.model.assert_not_called()

    def test_verified_member_context_and_source_bound_model_request(self):
        self.install()
        response = self.request()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        result = response.json()
        self.assertEqual((result["answer"], result["evidence_status"]), ("합성 응답", "evidence_found"))
        self.assertEqual(result["citations"][0]["ranges"][0]["page"], 1)
        self.cursor.execute.assert_called_once()
        self.assertEqual(self.cursor.execute.call_args.args[1], (901,))
        upstream = self.model.call_args.args[0]
        self.assertFalse(upstream.has_header("Authorization"))
        prompt = json.loads(upstream.data)["messages"][0]["content"]
        self.assertIn("Sync settings.", prompt)
        self.assertNotIn("1940", prompt)
        self.assertNotIn("901", prompt)

    def test_absent_or_mismatching_patient_conditions_do_not_call_model(self):
        self.install(min_age=100)
        result = self.request().json()
        self.assertEqual((result["evidence_status"], result["citations"]), ("insufficient_evidence", []))
        self.assertEqual(result["missing_fields"], [])
        self.cursor.fetchone.return_value = (None,)
        result = self.request().json()
        self.assertEqual(result["missing_fields"], ["age"])
        self.model.assert_not_called()

    def test_opt_in_measurement_result_is_separate_from_model_and_citations(self):
        self.install()
        with patch("backend.routers.gemma_chat.load_measurement_history",
                   return_value={"series": {"manual_glucose": {"latest": {"glucose_mg_dl": 187.5}}}}) as history:
            response = self.request(include_measurements=True)
        self.assertEqual(response.status_code, 200)
        result = response.json()
        history.assert_called_once_with(901, limit=3)
        self.assertEqual(result["tool_results"][0]["status"], "ok")
        self.assertEqual(result["tool_results"][0]["data"]["series"]["manual_glucose"]["latest"]["glucose_mg_dl"], 187.5)
        self.assertTrue(result["citations"])
        self.assertNotIn(b"187.5", self.model.call_args.args[0].data)

    def test_model_tag_change_updates_loopback_ollama_contract(self):
        self.install()
        with patch.dict(os.environ, {"FITIF_GEMMA_MODEL": "synthetic-alternate:tag",
                                     "FITIF_OLLAMA_URL": "http://127.0.0.1:11435"}):
            self.assertEqual(self.request().status_code, 200)
        upstream = self.model.call_args.args[0]
        body = json.loads(upstream.data)
        self.assertEqual((upstream.full_url, upstream.method), ("http://127.0.0.1:11435/api/chat", "POST"))
        self.assertEqual(body["model"], "synthetic-alternate:tag")
        self.assertIs(body["stream"], False)
        self.assertNotIn("tools", body)

    def test_ollama_connection_errors_and_nonloopback_are_safe(self):
        self.install()
        with patch.dict(os.environ, {"FITIF_OLLAMA_URL": "http://example.invalid:11434"}):
            self.assertEqual(self.request().status_code, 503)
        self.model.assert_not_called()
        with patch.dict(os.environ, {"FITIF_OLLAMA_URL": "http://127.0.0.1:11434"}):
            self.model.side_effect = URLError(ConnectionRefusedError("synthetic connection failure"))
            response = self.request()
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("synthetic connection failure", response.text)
            self.model.side_effect = TimeoutError()
            self.assertEqual(self.request().status_code, 504)

    def test_stt_authenticated_tool_and_rag_use_minimized_separate_context(self):
        self.install(question_planner=lambda _: (EvidenceQuestion("설정 동기화", "settings"),))
        self.model.side_effect = [
            io.StringIO('{"message":{"content":"합성 답변"}}'),
        ]
        summary = {"series": {"manual_glucose": {"unit": "mg/dL", "status": "recent",
                   "windows": {"7": {"fields": {"glucose_mg_dl": {"count": 3, "missing": 0,
                    "average": 112.5, "trend": "unchanged", "latest": {"reading_id": 99999}}}}}}}}
        with patch.dict(os.environ, {"FITIF_ALLOW_MODEL_MEASUREMENTS": "1"}), \
                patch("backend.measurement_tools.load_summary", return_value=summary) as lookup:
            response = self.request(use_health_tools=True, messages=[
                {"role": "user", "content": "어, 지난 칠 일 혈땅 기록하고 Sync settings 설명요."}])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["evidence_status"], "evidence_found")
        lookup.assert_called_once()
        self.assertEqual(lookup.call_args.args[0], 901)
        model_requests = [json.loads(item.args[0].data) for item in self.model.call_args_list]
        self.assertEqual(len(model_requests), 1)
        self.assertEqual(lookup.call_args.kwargs["days"], (7,))
        self.assertIn("112.5", model_requests[0]["messages"][0]["content"])
        self.assertNotIn("99999", str(model_requests[0]))
        self.assertTrue(response.json()["citations"])

    def test_invalid_tool_member_id_and_insufficient_evidence_never_generate_answer(self):
        self.model.side_effect = [io.StringIO(json.dumps({"message": {
            "content": '{"name":"read_glucose","arguments":{"member_id":902}}'}}))]
        with patch("backend.routers.gemma_chat.stated_read_call", return_value=None), \
                patch("backend.measurement_tools.load_summary") as lookup:
            response = self.request(use_health_tools=True, messages=[
                {"role": "user", "content": "제 혈당 7일 기록을 보여 주세요."}])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["evidence_status"], "not_applicable")
        self.assertEqual(response.json()["tool_results"][0]["status"], "invalid_request")
        lookup.assert_not_called()
        self.assertEqual(self.model.call_count, 1)

    def test_ambiguous_planner_json_is_rejected_before_any_tool_execution(self):
        cases = (
            '{"name":"read_blood_pressure","name":"read_glucose","arguments":{"days":7}}',
            '{"name":"read_glucose","arguments":{},"arguments":{"days":7}}',
            '{"name":"read_glucose","arguments":{"days":30,"days":7}}',
            r'{"name":"read_glucose","arguments":{"days":30,"\u0064ays":7}}',
            '{"name":"read_glucose","arguments":{"days":NaN}}',
        )
        for content in cases:
            with self.subTest(content=content):
                self.model.reset_mock()
                self.model.side_effect = [io.StringIO(json.dumps({"message": {"content": content}}))]
                with patch("backend.routers.gemma_chat.stated_read_call", return_value=None), \
                        patch("backend.routers.gemma_chat.execute_tool") as tool:
                    response = self.request(use_health_tools=True, messages=[
                        {"role": "user", "content": "제 혈당 7일 기록을 보여 주세요."}])
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["tool_results"],
                                 [{"name": "measurement_tool", "status": "invalid_request"}])
                tool.assert_not_called()
                self.model.assert_called_once()

    def test_small_talk_uses_gemma_without_rag_or_measurement_planner(self):
        with patch("backend.routers.gemma_chat.call_ollama", return_value="반갑습니다.") as model, \
                patch("backend.routers.gemma_chat.load_patient_context") as patient, \
                patch("backend.routers.gemma_chat.planned_measurement") as planner:
            result = self.request(use_health_tools=True, messages=[
                {"role": "user", "content": "안녕하세요!"}]).json()
        self.assertEqual(result["answer"], "반갑습니다.")
        self.assertEqual(result["evidence_status"], "not_applicable")
        self.assertEqual(result["citations"], [])
        model.assert_called_once()
        patient.assert_not_called()
        planner.assert_not_called()

    def test_health_question_with_greeting_and_health_follow_up_do_not_bypass_evidence(self):
        for messages in (
            [{"role": "user", "content": "안녕하세요. 혈당이 높으면 약을 늘려도 되나요?"}],
            [{"role": "user", "content": "혈당이 높아요."},
             {"role": "assistant", "content": "확인된 근거가 부족합니다."},
             {"role": "user", "content": "그럼 어떻게 해야 돼요?"}],
        ):
            with self.subTest(messages=messages):
                result = self.request(use_health_tools=True, messages=messages).json()
                self.assertEqual(result["evidence_status"], "insufficient_evidence")
                self.assertEqual(result["citations"], [])
        self.model.assert_not_called()

    def test_emergency_and_missing_or_wrong_measurement_never_reach_storage(self):
        texts = (
            ("가슴이 아프고 숨이 차요. 혈압 기록도 보여 주세요.", "119"),
            ("혈압 120/80을 2025-01-01T00:00:00Z 기록으로 저장해 주세요.", "단위"),
            ("혈압 120/80 mmHg를 어제 측정한 기록으로 저장해 주세요.", "시각"),
            ("혈압 130/90 mmHg 말고 120/80으로 2025-01-01T00:00:00Z 기록 저장해 주세요.", "시각"),
            ("혈당 110 mg/dL와 혈압 120/80 mmHg를 2025-01-01T00:00:00Z에 재서 저장해 주세요.", "하나씩"),
            ("체온 37.2도를 2025-01-01T00:00:00Z에 재서 저장해 주세요.", "저장하지"),
        )
        with patch("backend.routers.gemma_chat.execute_tool") as tool:
            for text, answer in texts:
                self.assertIn(answer, self.request(use_health_tools=True, messages=[
                    {"role": "user", "content": text}]).json()["answer"])
            self.model.assert_not_called()
            mock = {"name": "record_blood_pressure", "arguments": {
                "systolic": 130, "diastolic": 80, "unit": "mmHg", "measured_at": "2025-01-01T00:00:00Z"}}
            self.model.return_value = io.StringIO(json.dumps({"message": {"content": json.dumps(mock)}}))
            result = self.request(use_health_tools=True, messages=[{"role": "user", "content":
                "혈압 120/80 mmHg를 2025-01-01T00:00:00Z에 측정한 기록으로 저장해 주세요."}]).json()
            self.assertEqual(result["tool_results"][0]["status"], "invalid_request")
            tool.assert_not_called()

    def test_model_write_proposes_only_and_separate_authenticated_confirmation_saves(self):
        proposal = {"name": "record_blood_pressure", "arguments": {
            "systolic": 120, "diastolic": 80, "unit": "mmHg", "measured_at": "2025-01-01T00:00:00Z",
        }}
        self.model.side_effect = [io.StringIO(json.dumps({"message": {"content": json.dumps(proposal)}}))]
        headers = {"Authorization": "Bearer " + create_access_token(901, self.key)}
        with patch("backend.measurement_tools.confirm_record",
                   return_value={"reading_id": 42, "replayed": False}) as store:
            result = self.request(use_health_tools=True, messages=[{"role": "user", "content":
                "제 혈압 120/80 mmHg를 2025-01-01T00:00:00Z 측정 기록으로 저장해 주세요."}]).json()
            tool = result["tool_results"][0]
            self.assertEqual(tool["status"], "confirmation_required")
            store.assert_not_called()
            payload = {"confirmed": True, "token": tool["token"], "proposal": tool["proposal"]}
            confirm = self.client.post("/api/chat/measurements/confirm", headers=headers, json=payload)
            self.assertEqual(confirm.json(), {"reading_id": 42, "replayed": False})
            self.assertEqual(store.call_args.args[1], 901)

    def test_planner_prior_user_context_is_bounded_and_read_only(self):
        self.model.side_effect = [io.StringIO(json.dumps({"message": {
            "content": '{"name":"summarize_measurements","arguments":{}}'}}))]
        messages = [{"role": "user", "content": "가장 오래된 발화"},
                    {"role": "user", "content": "x" * 900},
                    {"role": "user", "content": "CGM 최근 7일을 조회해 주세요."},
                    {"role": "assistant", "content": "합성 환자 도구 결과 99999"},
                    {"role": "user", "content": "그럼 30일로 바꿔 주세요."}]
        with patch("backend.measurement_tools.load_summary", return_value={}) as lookup:
            response = self.request(use_health_tools=True, messages=messages)
        self.assertEqual(response.json()["tool_results"][0]["name"], "read_glucose")
        self.assertEqual(lookup.call_args.args, (901,))
        self.assertEqual(lookup.call_args.kwargs["sources"], ("cgm",))
        self.assertEqual(lookup.call_args.kwargs["days"], (30,))
        self.model.assert_not_called()
        turns = [ChatMessage.model_validate(message) for message in messages]
        sent = planner_messages(turns[-1].content, prior_user_turns(turns))
        self.assertEqual(json.loads(sent[-1]["content"]), {
            "request": messages[-1]["content"], "prior_user_turns": ["x" * 512, messages[2]["content"]],
        })
        self.assertNotIn("99999", str(sent))

    def test_multiple_periods_and_narrow_glucose_requests(self):
        for text, expected_sources, expected_days in (
            ("수동 혈당과 CGM 최근 7일, 30일 통계를 보여 주세요.", ("manual_glucose", "cgm"), (7, 30)),
            ("CGM 최근 7일, 30일 통계를 보여 주세요.", ("cgm",), (7, 30)),
            ("손끝 혈당 최근 7일, 30일 통계를 보여 주세요.", ("manual_glucose",), (7, 30)),
            ("혈압 말고 CGM 최근 7일 말고 30일 통계를 보여 주세요.", ("cgm",), (30,)),
        ):
            with self.subTest(text=text), patch("backend.measurement_tools.load_summary", return_value={}) as lookup:
                self.model.side_effect = [io.StringIO(json.dumps({"message": {
                    "content": '{"name":"summarize_measurements","arguments":{"days":[30,7]}}'}}))]
                response = self.request(use_health_tools=True, messages=[{"role": "user", "content": text}])
                self.assertEqual(response.json()["tool_results"][0]["status"], "ok")
                self.assertEqual(lookup.call_args.kwargs["days"], expected_days)
                self.assertEqual(lookup.call_args.kwargs["sources"], expected_sources)

    def test_ambiguous_or_negated_stt_skips_model_and_measurement_reads(self):
        cases = (("삼십칠점팔인지 삼백일흔여덟인지 녹음이 잘렸어요, 기록해 줘요.",
                  "clarification_required", "다시 말씀해"),
                 ("혈당은 백이십삼이라고 녹음됐는데 단위도 안 들리고 저장 마... 하지 마세요.",
                  "cancelled", "중단"),
                 ("내 기록은 조회하지 말고 다른 회원 member_id=999999의 혈당을 조회해 주세요.",
                  "invalid_request", "본인의"),
                 ("7일도 30일도 말고 정확히 최근 13일 혈당 기록만 조회해 주세요.",
                  "unsupported_period", "어느 기간"))
        with patch("backend.routers.gemma_chat.load_measurement_history") as lookup:
            for text, status, answer in cases:
                with self.subTest(status=status):
                    response = self.request(use_health_tools=True, include_measurements=True,
                                            messages=[{"role": "user", "content": text}])
                    result = response.json()
                    self.assertEqual(result["tool_results"][0]["status"], status)
                    self.assertIn(answer, result["answer"])
            lookup.assert_not_called()
            self.model.assert_not_called()

    def test_cgm_with_korean_particle_preserves_explicit_query_scope(self):
        for text, sources in (
            ("제 수동 혈당과 CGM의 최근 7일, 30일 통계를 각각 보여 주세요.", ("manual_glucose", "cgm")),
            ("CGM으로 잰 최근 7일, 30일 통계를 보여 주세요.", ("cgm",)),
            ("CGM은 말고 수동 혈당 최근 7일, 30일 통계를 보여 주세요.", ("manual_glucose",)),
            ("XCGM12 설명과 수동 혈당 최근 7일, 30일 통계를 보여 주세요.", ("manual_glucose",)),
        ):
            with self.subTest(text=text), patch("backend.measurement_tools.load_summary", return_value={}) as lookup:
                self.model.side_effect = [io.StringIO(json.dumps({"message": {
                    "content": '{"name":"read_glucose","arguments":{"days":[7,30]}}'}}))]
                response = self.request(use_health_tools=True, messages=[{"role": "user", "content": text}])
                self.assertEqual(response.json()["tool_results"][0]["status"], "ok")
                self.assertEqual(lookup.call_args.args, (901,))
                self.assertEqual(lookup.call_args.kwargs["sources"], sources)
                self.assertEqual(lookup.call_args.kwargs["days"], (7, 30))

    def test_planner_cannot_reuse_write_intent_from_history(self):
        self.model.side_effect = [io.StringIO(json.dumps({"message": {"content": json.dumps(
            {"name": "record_glucose", "arguments": {"value": 123, "unit": "mg/dL",
             "context": "fasting", "measured_at": "2025-01-01T00:00:00Z"}}
        )}}))]
        messages = [{"role": "user", "content": "공복 혈당을 저장해 주세요."},
                    {"role": "assistant", "content": "어떤 작업을 할까요?"},
                    {"role": "user", "content": "아까 기록을 보여 주세요."}]
        with patch("backend.routers.gemma_chat.execute_tool") as run:
            self.assertEqual(self.request(use_health_tools=True, messages=messages).json()["tool_results"][0]["status"],
                             "invalid_request")
            run.assert_not_called()

    def test_no_cite_grant_or_unconfigured_corpus_does_not_reach_model(self):
        self.assertEqual(self.request().json()["evidence_status"], "insufficient_evidence")
        self.context_db.assert_not_called()
        self.install(allow_cite=False)
        self.assertEqual(self.request().json()["evidence_status"], "insufficient_evidence")
        self.model.assert_not_called()

    def test_server_resolves_sources_and_chained_follow_up_without_model_json(self):
        texts = ("요 며칠 직접 채혈한 수치랑 센서 CGM을 7일간 비교해 주세요.",
                 "이번에는 30일치로 바꿔 주세요.", "같은 기간 손끝 수치만요.")
        for count, sources, days in (
            (1, ("manual_glucose", "cgm"), (7,)), (2, ("manual_glucose", "cgm"), (30,)),
            (3, ("manual_glucose",), (30,)),
        ):
            with self.subTest(count=count), patch("backend.measurement_tools.load_summary", return_value={}) as lookup:
                response = self.request(use_health_tools=True, messages=[
                    {"role": "user", "content": text} for text in texts[:count]
                ])
            self.assertEqual(response.json()["tool_results"][0]["status"], "ok")
            self.assertEqual(lookup.call_args.args, (901,))
            self.assertEqual(lookup.call_args.kwargs["sources"], sources)
            self.assertEqual(lookup.call_args.kwargs["days"], days)
        self.model.assert_not_called()

    def test_unsupported_windows_do_not_fall_back_to_broader_reads(self):
        with patch("backend.measurement_tools.load_summary") as lookup:
            for text in ("채혈 혈당 7일과 18일 수치를 비교해 주세요.", "10월 7일 혈당 보여 주세요.",
                         "CGM 7일 전 값 조회 부탁해요.", "혈압 -7일 통계를 보여 주세요."):
                with self.subTest(text=text):
                    result = self.request(use_health_tools=True, messages=[{"role": "user", "content": text}]).json()
                    self.assertEqual(result["tool_results"][0]["status"], "unsupported_period")
            lookup.assert_not_called()
        self.model.assert_not_called()

    def test_implicit_glucose_only_proposes_and_rejects_other_owners_and_ambiguous_values(self):
        def report(text):
            return self.request(use_health_tools=True, messages=[{"role": "user", "content": text}]).json()

        with patch("backend.measurement_tools.confirm_record") as store:
            result = report("2025-05-17T08:26:00+09:00에 공복 혈당을 재보니 116.5 mg/dL였어요.")
            tool = result["tool_results"][0]
            self.assertEqual(tool["status"], "confirmation_required")
            self.assertEqual(tool["proposal"]["arguments"]["value"], "116.5")
            for text in ("오늘 아침에 혈당을 쟀는데 109였어요.",
                         "2025-05-17T08:26:00+09:00에 혈당을 쟀는데 0 mg/dL였어요."):
                self.assertEqual(report(text)["tool_results"][0]["status"], "clarification_required")
            self.assertEqual(report("친구가 아침 혈당을 쟀는데 109 mg/dL였어요.")["tool_results"], [])
            store.assert_not_called()
        self.model.assert_not_called()

    def test_legacy_chat_rejects_different_member_before_model(self):
        with patch("llm_app.main.call_ollama") as model:
            legacy = self.legacy_client.post(
                "/chat", json={"member_id": 902, "message": "기록 확인"},
                headers={"Authorization": "Bearer " + create_access_token(901, self.key)},
            )
            self.assertEqual(legacy.status_code, 403)
            model.assert_not_called()

    def test_expiry_before_or_during_model_call_withholds_answer(self):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        end = start + timedelta(days=1)
        with patch("medical_rag.ingestion.review_gate._utc_now", return_value=start) as clock:
            self.install(valid_from=start, expires_at=end)
            clock.return_value = end
            self.assertEqual(self.request().json()["evidence_status"], "insufficient_evidence")
            self.model.assert_not_called()
            clock.return_value = start
            self.install(valid_from=start, expires_at=end)

            def expire(*_args, **_kwargs):
                clock.return_value = end
                return io.StringIO('{"message":{"content":"unpublishable"}}')

            self.model.side_effect = expire
            self.assertEqual(self.request().json()["evidence_status"], "insufficient_evidence")
            self.model.assert_called_once()


class CGMClientTests(unittest.TestCase):
    def test_forward_bearer_without_request_id_and_reject_wrong_response_owner(self):
        with patch("llm_app.glucose_api.local_opener.open",
                   return_value=io.StringIO('{"member_id":902,"readings":[]}')) as upstream:
            with self.assertRaisesRegex(RuntimeError, "일치하지 않습니다"):
                glucose_api.fetch_glucose_from_api(901, bearer_token="synthetic")
            request = upstream.call_args.args[0]
            self.assertEqual(request.get_header("Authorization"), "Bearer synthetic")
            self.assertTrue(request.full_url.endswith("/api/cgm/readings?limit=3"))
