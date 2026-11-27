# STEP 09-H 로컬 커밋 준비

HEAD `154998fd4977ea7f62960963cf28c6a05ea3de9f` 기준 기존 후보 44개를 보존했다. 전체 후보는 51개이며 수정 12개와 신규 39개다.

미추적 `backend/tests/test_cgm_authorization.py`는 이번 후보에 포함한다. 인증 누락·만료, 교차 회원 접근 및 DB 호출 차단을 검증하며 실제 DB와 네트워크를 모의 처리한다. HEAD에 파일이 없어 HEAD 기준 신규다.

미추적 `docs/AI_INTEGRATION_HANDOFF.md`는 별도 기존 인수인계 문서이고 `docs/AI_DEVELOPMENT_PROGRESS.md`는 별도 팀 공유 문서여서 이번 커밋에서 분리한다. 나머지 미추적 파일은 아래 명시 목록으로 확인했다.

의료 원본, 추출 데이터와 벡터, 안전하지 않은 자격증명·개인정보, 모델·가상환경 및 비승인 학습 데이터는 목록에 포함하지 않는다. 경로 제외 규칙과 후보의 텍스트·형식을 점검했다.

## PowerShell에서 직접 실행할 명령

아래 한 블록은 파일 목록 자체가 커밋 후보 전체다. 비교 또는 검사에 실패하면 커밋하지 않는다. 스테이징 이후에 오류가 발생하면 인덱스의 작업 상태를 유지하므로 원인을 확인한 뒤 직접 결정한다.

```powershell
& {
    $ErrorActionPreference = "Stop"
    Set-Location -LiteralPath "C:\FITIF_Work"
    $headExpected = "154998fd4977ea7f62960963cf28c6a05ea3de9f"
    $branchExpected = "feature/fitif-app-integration"
    $files = @(
        'ai_data/audit_gemma_dialogue.py'
        'ai_data/deploy_gemma_ollama.sh'
        'ai_data/export_gemma_dialogue.py'
        'ai_data/gemma_pilot.py'
        'ai_data/merge_gemma_adapter.py'
        'ai_data/prepare_step10b.py'
        'ai_data/setup_gemma_gpu.sh'
        'ai_data/validate_dialogue.py'
        'backend/chat_knowledge.py'
        'backend/local_http.py'
        'backend/main.py'
        'backend/patient_context.py'
        'backend/routers/gemma_chat.py'
        'backend/tests/test_auth_validation.py'
        'backend/tests/test_cgm_authorization.py'
        'backend/tests/test_chat_rag_integration.py'
        'docs/DEVELOPMENT_STATUS.md'
        'docs/DEV_LOG.md'
        'docs/GEMMA_SYNTHETIC_DIALOGUE_PLAN.md'
        'docs/MEDICAL_SOURCE_PERMISSION_EMAIL_DRAFTS.md'
        'docs/NEXT_TASK.md'
        'docs/ROADMAP.md'
        'docs/STEP_09_C_TEAM_INTEGRATION_PLAN.md'
        'docs/STEP_09_F_10_B_RESULTS.md'
        'docs/STEP_09_G_10_C_RESULTS.md'
        'docs/STEP_09_G_COMMIT_CANDIDATES.md'
        'docs/STEP_09_H_COMMIT_PREP.md'
        'docs/STEP_09_H_RESULTS.md'
        'docs/STEP_10_A_GPU_PILOT.md'
        'docs/TEAM_CODE_INTEGRATION_REVIEW.md'
        'llm_app/glucose_api.py'
        'llm_app/main.py'
        'medical_rag/evaluation/STEP_09_A_BATCH_PLAN.md'
        'medical_rag/evaluation/STEP_09_B_REVIEW.md'
        'medical_rag/evaluation/STEP_09_D_RELEASE_REVIEW.md'
        'medical_rag/evaluation/STEP_09_E_APPROVAL_BATCH.md'
        'medical_rag/evaluation/medical_rag_benchmark.py'
        'medical_rag/evaluation/medical_rag_cases.py'
        'medical_rag/evaluation/step09f_local_run.py'
        'medical_rag/evaluation/step09g_policy_evaluation.py'
        'medical_rag/evaluation/step09h_final_evaluation.py'
        'medical_rag/ingestion/batch_preflight.py'
        'medical_rag/ingestion/medical_context.py'
        'medical_rag/retrieval/applicability.py'
        'medical_rag/retrieval/hybrid_search.py'
        'medical_rag/retrieval/vector_storage.py'
        'medical_rag/tests/test_dialogue_validation.py'
        'medical_rag/tests/test_step09_preparation.py'
        'medical_rag/tests/test_step09g_policy_evaluation.py'
        'medical_rag/tests/test_step09h_final_evaluation.py'
        'medical_rag/tests/test_vector_storage.py'
    )

    function Invoke-FitifGit {
        & git --no-pager --no-optional-locks @args
        if ($LASTEXITCODE -ne 0) { throw "Git failed ($LASTEXITCODE): $($args -join ' ')" }
    }

    if ((Invoke-FitifGit branch --show-current) -ne $branchExpected) { throw "Unexpected branch" }
    if ((Invoke-FitifGit rev-parse HEAD) -ne $headExpected) { throw "Unexpected HEAD" }
    if (@(Invoke-FitifGit diff --cached --name-only).Count) { throw "Index already has staged changes" }
    if ((Get-Item -LiteralPath (Invoke-FitifGit rev-parse --show-toplevel)).FullName -ne (Get-Location).Path) {
        throw "Unexpected worktree"
    }
    $tracked = @(Invoke-FitifGit diff --name-only HEAD)
    $new = @(Invoke-FitifGit ls-files --others --exclude-standard)
    $excluded = @("docs/AI_INTEGRATION_HANDOFF.md", "docs/AI_DEVELOPMENT_PROGRESS.md")
    if (@($excluded | Where-Object { $_ -notin $new }).Count) { throw "Separate files changed status" }
    $actual = @($tracked + $new | Where-Object { $_ -notin $excluded } | Sort-Object -Unique)
    if (@(Compare-Object ($files | Sort-Object) $actual).Count) { throw "Candidate list changed" }
    $deleted = @(Invoke-FitifGit diff --name-only --diff-filter=D HEAD)
    if ($deleted.Count) { throw "Unexpected deleted file" }
    Invoke-FitifGit diff --check HEAD -- @files
    Invoke-FitifGit add -- @files
    $staged = @(Invoke-FitifGit diff --cached --name-only | Sort-Object)
    if (@(Compare-Object ($files | Sort-Object) $staged).Count) { throw "Incorrect staged files" }
    if (@(Invoke-FitifGit diff --cached --name-only --diff-filter=CDRTUXB).Count) {
        throw "Expected additions and modifications only"
    }
    Invoke-FitifGit diff --cached --check
    if (@(Invoke-FitifGit diff --name-only -- @files).Count) { throw "Candidates changed after staging" }
    Invoke-FitifGit diff --cached --stat
    Invoke-FitifGit commit -m "feat: integrate medical RAG with authenticated chat and prepare Gemma fine-tuning"
    Invoke-FitifGit log -1 --oneline
    Invoke-FitifGit status --short --branch
}
```
