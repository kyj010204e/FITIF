# HEAD 154998f 이후 커밋 후보

현재 브랜치는 `feature/fitif-app-integration`이다. 아래는 현재 작업 트리의 코드·테스트·문서 변경 후보이며 커밋 구성과 스테이징은 수행하지 않았다.

전체 44개. 수정 10개, 신규 34개.

## 수정된 추적 파일

- `backend/main.py`
- `backend/tests/test_auth_validation.py`
- `docs/DEVELOPMENT_STATUS.md`
- `docs/DEV_LOG.md`
- `docs/MEDICAL_SOURCE_PERMISSION_EMAIL_DRAFTS.md`
- `docs/NEXT_TASK.md`
- `docs/ROADMAP.md`
- `llm_app/glucose_api.py`
- `llm_app/main.py`
- `medical_rag/retrieval/applicability.py`

## 신규 후보

- `ai_data/audit_gemma_dialogue.py`
- `ai_data/deploy_gemma_ollama.sh`
- `ai_data/export_gemma_dialogue.py`
- `ai_data/gemma_pilot.py`
- `ai_data/merge_gemma_adapter.py`
- `ai_data/prepare_step10b.py`
- `ai_data/setup_gemma_gpu.sh`
- `ai_data/validate_dialogue.py`
- `backend/chat_knowledge.py`
- `backend/local_http.py`
- `backend/patient_context.py`
- `backend/routers/gemma_chat.py`
- `backend/tests/test_chat_rag_integration.py`
- `docs/GEMMA_SYNTHETIC_DIALOGUE_PLAN.md`
- `docs/STEP_09_C_TEAM_INTEGRATION_PLAN.md`
- `docs/STEP_09_F_10_B_RESULTS.md`
- `docs/STEP_09_G_10_C_RESULTS.md`
- `docs/STEP_09_G_COMMIT_CANDIDATES.md`
- `docs/STEP_10_A_GPU_PILOT.md`
- `docs/TEAM_CODE_INTEGRATION_REVIEW.md`
- `medical_rag/evaluation/STEP_09_A_BATCH_PLAN.md`
- `medical_rag/evaluation/STEP_09_B_REVIEW.md`
- `medical_rag/evaluation/STEP_09_D_RELEASE_REVIEW.md`
- `medical_rag/evaluation/STEP_09_E_APPROVAL_BATCH.md`
- `medical_rag/evaluation/medical_rag_benchmark.py`
- `medical_rag/evaluation/medical_rag_cases.py`
- `medical_rag/evaluation/step09f_local_run.py`
- `medical_rag/evaluation/step09g_policy_evaluation.py`
- `medical_rag/ingestion/batch_preflight.py`
- `medical_rag/retrieval/vector_storage.py`
- `medical_rag/tests/test_dialogue_validation.py`
- `medical_rag/tests/test_step09_preparation.py`
- `medical_rag/tests/test_step09g_policy_evaluation.py`
- `medical_rag/tests/test_vector_storage.py`

## 별도 유지 파일

- `backend/tests/test_cgm_authorization.py` · 기존 별도 CGM 인가 테스트
- `docs/AI_INTEGRATION_HANDOFF.md` · 기존 별도 인수인계 문서
- `docs/AI_DEVELOPMENT_PROGRESS.md` · 팀 공유용 별도 경과 보고서

원본 PDF, 모델·캐시, 실제 의료 벡터, 합성 대화 JSONL 및 독립 검수용 로컬 파일은 후보에 포함하지 않는다.
