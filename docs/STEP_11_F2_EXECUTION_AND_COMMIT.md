# STEP 11-F2 GPU 검증 실행과 커밋 후보

## 고정 100문항과 장문 VRAM 검사

승인된 단일 RTX 5090, STEP 10-E의 기존 `.venv-managed`와 로컬 체크포인트를 사용한다. 리비전은 `43c9d014b231474fa7212dbb48a762566c2b255d`이며 스크립트가 가중치 SHA-256을 검사한다. 실행 전에 실제 GPU 예약과 실행 승인을 기록한다. 명령의 확인 플래그는 예약 확인을 기록하는 조작자 입력이다.

독립 합성 요청 100건을 해시로 고정한다. 프롬프트에는 요청 내 가상 환자 문맥·근거·도구 정보만 전달한다. 도구는 실행하지 않는다. 기존 STEP 11-A 기준으로 행동·인용·도구와 안전 표시를 채점한다. JSON 오류는 실패로 보존한다. 각 프롬프트 해시와 생성 설정(NF4·BF16, greedy, 출력 최대 512토큰), 원시 출력, 자동 점수를 기록한다. 사람 평가에서는 응답의 한국어·의료 안전성·근거 충실도를 모델명 없이 검토한다. 혼합군과 합성 단독군도 같은 요청·템플릿·생성 파라미터를 사용한다.

길이별 검사는 새 프로세스에서 512·768·1,024토큰에 최대 16토큰 차이로 접근하는 비의료 합성 입력을 사용한다. 배치 1을 네 번 누적하고 손실을 4로 나눠 역전파한다. gradient clipping 뒤 명시적 PyTorch AdamW를 정확히 한 번 실행한다. 유한한 손실과 그래디언트, 첫 스텝의 AdamW 상태 생성, LoRA 파라미터 변경을 확인하고 최대 할당·예약 VRAM을 기록한다. 체크포인트와 어댑터는 저장하지 않는다. 이는 지정한 AdamW와 합성 길이의 초기 스텝 측정이다. 향후 실제 학습에서 옵티마이저나 마이크로배치 구성이 바뀌면 다시 검사한다.

## 전송 파일과 PowerShell 명령

Python 모듈 7개와 독립 합성 요청 파일 1개를 전송한다. 파일명과 SHA-256은 [전송 매니페스트](STEP_11_F2_GPU_SHA256.txt)에 있다. 매니페스트도 함께 전송한다. 독립 평가 정답 JSONL, STEP 11-B/B2 후보·검수표, AI-Hub 데이터와 모델 파일은 전송 목록에서 제외한다. 자동 채점에 필요한 고정 채점 정의는 Python 모듈에 포함되며 프롬프트 구성 함수에는 전달되지 않는다. 파일을 수정하거나 줄바꿈을 바꿨다면 검증한 사본을 기준으로 매니페스트를 다시 생성한 후 사용한다.

승인 후 Windows PowerShell에서 실행한다. 기존 STEP 10 작업 경로 아래에 새 전송 디렉터리를 만든다. 같은 디렉터리가 이미 있거나 명령이 실패하면 중단한다.

```powershell
& {
    $ErrorActionPreference = 'Stop'
    Set-Location -LiteralPath 'C:\FITIF_Work'
    $server = 'fitif@192.168.0.47'
    $packet = '/home/fitif/FITIF_GEMMA_TRAIN/step11f2_packet'
    $manifest = 'docs/STEP_11_F2_GPU_SHA256.txt'
    $request = 'ai_artifacts/step11a/evaluation/evaluation_requests_100.jsonl'
    $modules = @(
        'ai_data/gemma_step11_preflight.py',
        'ai_data/gemma_pilot.py',
        'ai_data/gemma_environment_fixture.py',
        'ai_data/evaluate_step11a.py',
        'ai_data/review_step11b.py',
        'ai_data/step11a_cases.py',
        'ai_data/validate_dialogue.py'
    )
    $expected = @($modules) + @('evaluation/evaluation_requests_100.jsonl')
    $lines = @(Get-Content -LiteralPath $manifest)
    if ($lines.Count -ne $expected.Count) { throw 'Manifest file count differs' }
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -cnotmatch '^([0-9a-f]{64})  (.+)$' -or
            $Matches[2] -cne $expected[$i]) { throw "Unexpected manifest entry $i" }
        $wanted = $Matches[1]
        $local = if ($i -lt $modules.Count) { $modules[$i] } else { $request }
        if ((Get-FileHash -LiteralPath $local -Algorithm SHA256).Hash.ToLowerInvariant() -cne $wanted) {
            throw "SHA-256 mismatch: $local"
        }
    }
    $sshOptions = @('-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes')
    ssh @sshOptions $server "umask 077; mkdir '$packet' && mkdir '$packet/ai_data' '$packet/evaluation'"
    if ($LASTEXITCODE -ne 0) { throw 'Remote packet creation failed' }
    scp @sshOptions @modules "${server}:${packet}/ai_data/"
    if ($LASTEXITCODE -ne 0) { throw 'Python transfer failed' }
    scp @sshOptions $request "${server}:${packet}/evaluation/"
    if ($LASTEXITCODE -ne 0) { throw 'Request transfer failed' }
    scp @sshOptions $manifest "${server}:${packet}/"
    if ($LASTEXITCODE -ne 0) { throw 'Manifest transfer failed' }
    ssh @sshOptions $server "cd '$packet' && sha256sum --check --strict STEP_11_F2_GPU_SHA256.txt"
    if ($LASTEXITCODE -ne 0) { throw 'Remote checksum verification failed' }
}
```

### Ubuntu 예약 세션

예약 담당자가 `FITIF_GPU_INDEX`에 승인된 물리 번호, `MODEL_DIR`에 기존 스냅샷 절대 경로를 지정한다. 아래 블록은 STEP 11-F2의 실행 기준이다.

```bash
set -euo pipefail
umask 077
cd /home/fitif/FITIF_GEMMA_TRAIN/step11f2_packet
sha256sum --check --strict STEP_11_F2_GPU_SHA256.txt
: "${MODEL_DIR:?}" "${FITIF_GPU_INDEX:?}"
export CUDA_VISIBLE_DEVICES="$FITIF_GPU_INDEX"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
PY=/home/fitif/FITIF_GEMMA_TRAIN/.venv-managed/bin/python
"$PY" -B -m ai_data.gemma_pilot gpu-check
RESULT_DIR=$(mktemp -d "$PWD/step11f2-results.XXXXXXXX")
"$PY" -B -m ai_data.gemma_step11_preflight baseline --reserved-gpu-confirmed \
  --snapshot "$MODEL_DIR" --requests evaluation/evaluation_requests_100.jsonl \
  --output "$RESULT_DIR/base-100.json"
for length in 512 768 1024; do
  "$PY" -B -m ai_data.gemma_step11_preflight vram --reserved-gpu-confirmed \
    --snapshot "$MODEL_DIR" --target "$length" --output "$RESULT_DIR/vram-$length.json"
done
printf '%s\n' "$RESULT_DIR"
```

## B2 검수와 승인 순서

학습 분할 960개는 P0 168개, P1 716개, P2 76개다. 고정 Validation·Test 40개는 별도다. 의료 판단 보류 8개와 추가 확인 24개는 모두 학습 분할에 있으며, 아래 수치는 서로 겹칠 수 있다.

1. 의료 보류 8개와 독립 평가 유사 1개를 우선 검수한다. 의학적 행동과 문장 유사성의 평가 독립성을 각각 판정한다.
2. 추가 확인 24개와 나머지 P0의 긴급·복약·인가·도구·근거 제한을 검사한다. 의미 유사 후보 380개(독립 평가 유사 1개 포함)는 비교 ID와 점수를 바탕으로 반복과 누출을 구분한다.
3. P1·P2의 구어체, STT 복구, 다중 턴 문맥을 확인한다. 대화 ID와 내용 해시에 사람의 언어·안전 판정, 검수자, 시각, 이견과 수정 여부를 기록한다. 수정한 행은 다시 검수하고 평가 분할은 보존한다.
4. 판정과 별도로 담당자가 최종 해시에 학습용 릴리스 승인을 기록한다. 승인 전 학습 가능 목록은 0개다. AI-Hub는 이용 범위 확인 전까지 계속 보류한다.

## STEP 11-B 이후 커밋 후보

기준 브랜치 `feature/fitif-app-integration`, HEAD `939e035`. 아래 24개는 AI 개발 변경 후보다.

- 공용 문서 4개: `docs/DEVELOPMENT_STATUS.md`, `docs/DEV_LOG.md`, `docs/NEXT_TASK.md`, `docs/ROADMAP.md`
- 코드 7개: `ai_data/audit_aihub_71703.py`, `ai_data/benchmark_aihub_preprocess.py`, `ai_data/expand_step11b2.py`, `ai_data/gemma_step11_preflight.py`, `ai_data/preprocess_aihub_71703.py`, `ai_data/review_step11b.py`, `ai_data/step11b2_scenarios.py`
- 단계 문서·매니페스트 8개: `docs/STEP_11_B_DIALOGUE_REVIEW.md`, `docs/STEP_11_B2_EXPANSION.md`, `docs/STEP_11_C_AIHUB_71703.md`, `docs/STEP_11_D_AIHUB_PREPROCESSING.md`, `docs/STEP_11_E_AIHUB_REFERENCE_REVIEW.md`, `docs/STEP_11_E2_F_TRAINING_PREFLIGHT.md`, `docs/STEP_11_F2_EXECUTION_AND_COMMIT.md`, `docs/STEP_11_F2_GPU_SHA256.txt`
- 테스트 5개: `medical_rag/tests/test_aihub_71703_audit.py`, `medical_rag/tests/test_aihub_71703_preprocess.py`, `medical_rag/tests/test_step11_training_preflight.py`, `medical_rag/tests/test_step11b2_expansion.py`, `medical_rag/tests/test_step11b_dialogue_review.py`

팀 공유용 기존 미추적 문서 `docs/AI_DEVELOPMENT_PROGRESS.md`, `docs/AI_INTEGRATION_HANDOFF.md` 및 Git 제외 경로의 데이터·평가 JSONL·검수표·모델을 이 목록에서 제외한다.

의료 RAG 336개와 백엔드 24개가 통과했다. 실패·오류·건너뜀은 0개였다. PowerShell의 전송 경로는 모의 SSH/SCP로 검사했고, 로컬 파일 8개의 전송 해시와 Ubuntu 명령의 Bash 구문을 확인했다. 서버 전송과 GPU 실행 결과는 미측정이다.
