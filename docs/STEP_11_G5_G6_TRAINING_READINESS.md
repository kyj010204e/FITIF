# STEP 11-G5/G6 VRAM 실측과 본학습 준비

2026-12-01 KST. 저장된 세 JSON을 당시 프로브 계약, 원본 리비전, 가중치 지문과 대조했다. 이번 단계에서 GPU를 실행하지 않았다.

## 실측 비교

| 목표 토큰 | 실제 입력 / 감독 | 피크 할당 GiB | 피크 예약 GiB | 네 microbatch 평균 loss | 클리핑 전 gradient norm | 프로브 초 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 512 | 509 / 90 | 13.09 | 13.98 | 1.650819 | 116.46 | 2.524 |
| 768 | 759 / 90 | 14.12 | 15.21 | 1.831233 | 264.89 | 3.042 |
| 1024 | 1019 / 90 | 15.20 | 16.97 | 1.834138 | 365.49 | 3.517 |

세 파일의 장치 총량은 31.36 GiB이고 프로브 직전에 보고된 유휴 메모리는 19.70 GiB다. 유휴 메모리는 모델 로드 이후 시점의 값이다. 이를 PyTorch 피크 예약 메모리에서 빼서 배포 여유분을 추정하지 않는다. 1024의 피크 예약은 512보다 2.99 GiB 높았다.

세 실행은 각각 유한 loss 네 개, 누적 역전파 4회, AdamW 1스텝 및 optimizer 상태가 생긴 파라미터 176개를 기록했다. 프로브 구현은 첫 스텝 전 상태가 비어 있고, 상태의 스텝 카운터가 1이며, 관찰한 파라미터가 변경된 경우에만 성공 결과를 저장한다. 기록은 클리핑 전 norm만 포함한다. 같은 비의료 입력을 반복한 한 스텝에서 얻은 수치이므로, 서로 다른 길이의 loss 순서로 학습 성능을 비교하거나 다단계 본학습의 안정성을 확정할 수 없다.

| 원본 파일 | SHA-256 |
| --- | --- |
| `vram-512.json` | `bf524c8a0c90b61c4fdd9a0bfa73f44ad60f02daf872a298957e354090ee8ea7` |
| `vram-768.json` | `f6aed9f19048fbad6fee884153f2aa235c0fbcfe1f34bd2410d045aba9d088a2` |
| `vram-1024.json` | `bed0c13ac59a96facb0004a30eab2e713dec7789a75f20b22db841fc5139bf69` |

```powershell
.\.venv\Scripts\python.exe -B -m ai_data.compare_step11g_vram ai_artifacts/step11g/vram
```

## 본학습 설정과 CPU 사전 점검

STEP 12는 초기 최대 길이 512를 유지하고 overlength 입력을 잘라 쓰지 않는다. NF4·BF16, batch 1, 누적 4, AdamW를 사용한다. `max_grad_norm=1.0`을 명시하고 유한하지 않은 loss를 숨기는 로깅 필터를 끈다. optimizer 직전에는 클리핑 후 norm이 유한하고 양수이며 허용한도를 넘지 않는지 확인한다. 검사 횟수와 완료 스텝이 일치해야 하며 최대 클리핑 후 norm은 메트릭에 포함한다. 실제 승인된 본학습의 VRAM 및 안정성은 별도로 검증한다.

로컬에는 STEP 11-I의 토크나이저 전용 스냅샷이 있다. 서버에서는 전체 로컬 스냅샷으로 아래 CPU 스모크를 먼저 실행한다. 학습 가중치를 열지 않는다. 비의료 예제 두 개를 이용해 실제 `Gemma4UnifiedProcessor`와 감사용 텍스트 토크나이저의 토큰·레이블이 일치하는지, 다른 길이의 배치에서 assistant 마스크와 `-100` 패딩이 올바른지 확인한다.

```bash
CUDA_VISIBLE_DEVICES=-1 .venv-managed/bin/python -B -m ai_data.train_step12 \
  --processor-collator-check --snapshot "$SNAPSHOT"
```

로컬에서는 고정 텍스트 토크나이저와 실제 `DataCollatorForSeq2Seq`로 55·77토큰의 비의료 예제 두 개를 사용해 입력 보존과 패딩 마스크를 확인했다. 감독 토큰은 52개였다. 서버의 전체 Processor 결과는 아래 별도 기록에 있다.

## STEP 12-PRE-FINAL 서버 CPU 스모크 전송

전송 파일은 Python 모듈 4개와 `ai_artifacts/step12-pre-final/SHA256SUMS`다. 발신 사본을 해시로 고정했다. 비의료 입력은 모듈의 합성 fixture를 사용한다. 학습·평가 데이터, 검수 원장, 가중치, 서버 환경 파일은 이 전송에 포함하지 않는다. 이 패킷은 CPU 스모크 전용이며 본학습에는 전체 승인된 코드와 별도의 데이터 릴리스가 필요하다. Python 3.11 이상이며 서버의 기존 uv 관리 Python 3.12.3 및 `.venv-managed` 환경을 사용한다. CPU 스모크 경로에는 Transformers의 `Gemma4UnifiedProcessor`, PyTorch CPU 연산, tokenizers, Jinja2와 Processor 초기화에 쓰이는 Pillow·torchvision 및 기존 전이 의존성이 필요하다. TRL·PEFT·bitsandbytes·Triton은 스모크에서 호출하지 않는다.

발신 파일에 수정이나 줄바꿈 변환이 있으면 재검증 후 그 사본으로 매니페스트를 다시 만든다.

서버의 기존 Gemma 스냅샷 `43c9d014b231474fa7212dbb48a762566c2b255d`에서 다음 여섯 파일을 사용한다. `config.json`, `generation_config.json`, `processor_config.json`, `tokenizer.json`, `tokenizer_config.json`, `chat_template.jinja`. 앞서 고정한 다섯 파일의 해시는 스크립트가 검증한다. 서버에서 `processor_config.json`의 해시를 실행 기록에 별도로 남긴다. 사전 검사는 모델 가중치를 읽지 않는다. [공식 Gemma 4 12B 파일 목록](https://huggingface.co/google/gemma-4-12B-it/tree/main) · [기존 서버 패키지와 스냅샷](STEP_10_D_GPU_SERVER_SETUP.md)

### Windows PowerShell에서 전송

사용자가 승인한 전송 세션에서 실행한다. 등록된 호스트 키와 새 전송 디렉터리가 필요하다.

```powershell
& {
    $ErrorActionPreference = 'Stop'
    Set-Location -LiteralPath 'C:\FITIF_Work'
    $server = 'fitif@192.168.0.47'
    $packet = '/home/fitif/FITIF_GEMMA_TRAIN/step12_pre_final_cpu'
    $manifest = 'ai_artifacts/step12-pre-final/SHA256SUMS'
    $modules = @(
        'ai_data/audit_step11i.py'
        'ai_data/gemma_environment_fixture.py'
        'ai_data/gemma_pilot.py'
        'ai_data/train_step12.py'
    )
    $lines = @(Get-Content -LiteralPath $manifest)
    if ($lines.Count -ne $modules.Count) { throw '전송 매니페스트 파일 개수 불일치' }
    for ($i = 0; $i -lt $modules.Count; $i++) {
        if ($lines[$i] -cnotmatch '^([0-9a-f]{64})  (.+)$') { throw '매니페스트 형식 오류' }
        $expectedHash = $Matches[1]
        if ($Matches[2] -cne $modules[$i] -or
            (Get-FileHash -LiteralPath $modules[$i] -Algorithm SHA256).Hash.ToLowerInvariant() -cne $expectedHash) {
            throw "전송 파일 불일치 $($modules[$i])"
        }
    }
    $options = @('-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes')
    ssh @options $server "umask 077; mkdir '$packet' && mkdir '$packet/ai_data'"
    if ($LASTEXITCODE -ne 0) { throw '서버 디렉터리 생성 실패' }
    scp @options @modules "${server}:${packet}/ai_data/"
    if ($LASTEXITCODE -ne 0) { throw '모듈 전송 실패' }
    scp @options $manifest "${server}:${packet}/"
    if ($LASTEXITCODE -ne 0) { throw '매니페스트 전송 실패' }
    ssh @options $server "cd '$packet' && sha256sum --check --strict SHA256SUMS"
    if ($LASTEXITCODE -ne 0) { throw '서버 SHA-256 검사 실패' }
}
```

### Ubuntu에서 CPU 스모크만 실행

```bash
set -euo pipefail
umask 077
TRAIN_ROOT=/home/fitif/FITIF_GEMMA_TRAIN
MODEL_DIR="$TRAIN_ROOT/models/gemma-4-12B-it-43c9d014b231474fa7212dbb48a762566c2b255d"
PY="$TRAIN_ROOT/.venv-managed/bin/python"
cd "$TRAIN_ROOT/step12_pre_final_cpu"
sha256sum --check --strict SHA256SUMS
sha256sum -- "$MODEL_DIR/processor_config.json"
unset PYTHONPATH
export CUDA_VISIBLE_DEVICES=-1 PYTHONNOUSERSITE=1
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
"$PY" -B -m ai_data.train_step12 --processor-collator-check --snapshot "$MODEL_DIR"
```

### 실제 서버 결과

2026-12-01 KST에 사용자가 전달한 서버 CPU 실행 결과를 아래에 기록했다. 전송 모듈 4개의 SHA-256이 일치했고 `Gemma4UnifiedProcessor` 및 `DataCollatorForSeq2Seq`가 정상 동작했다.

| 검사 | 서버 결과 |
| --- | --- |
| 패딩과 assistant-only 마스크 | 통과 |
| 입력 토큰 | 55·77, 합계 132 |
| assistant 감독 토큰 | 18·34, 합계 52 |
| 감독 대상 assistant 턴 종료 토큰 | 1·2개 |
| 길이 제한 | 512 허용, 513 거부 |
| `processor_config.json` SHA-256 | `6b938e76555b3e9946890770e1abcd442a4718f34041a58e8139dc8ad34545c9` |

사용자 제공 결과를 기록했으며 이번 작업에서 서버에 재접속하지 않았다.

## 사용자 실행 순서와 승인

1. 서버 CPU 스모크 통과는 위 기록으로 확인했다. 사람이 로컬에서 검수를 진행한다.
2. `ai_data.review_step11l list`에서 대표 705개의 대기열을 연다. 항목별 `show <ID>`와 `review <ID>`를 실행하고 `history <ID>`로 판정을 확인한다. 의료 안전·권한·저장 확인을 우선 검수한다. 임상 대상은 임상 확인이 필요하며 수정본은 다시 검수한다.
3. 담당자 데이터 승인 후 로컬에서 아래 명령으로 최신 사람 승인 서비스 행만 내보낸다. 출력 매니페스트 SHA-256을 별도로 보관한다. 평가 형식 연습과 독립 평가 세트는 제외된다. 로컬 패키지 `--check-only`까지 통과한 후 예약 및 학습 실행 승인 사항을 확인한다. [검수 도구 상세](STEP_11_L_STEP_12_PREP.md)

```powershell
Set-Location -LiteralPath 'C:\FITIF_Work'
$sha = .\.venv\Scripts\python.exe -B -m ai_data.review_step11l export ai_data/training/step12_release
if ($LASTEXITCODE -ne 0 -or $sha -cnotmatch '^[0-9a-f]{64}$') { throw '승인 릴리스 내보내기 실패' }
$env:CUDA_VISIBLE_DEVICES = '-1'
.\.venv\Scripts\python.exe -B -m ai_data.train_step12 --check-only `
  --snapshot ai_artifacts/step11i/gemma-tokenizer `
  --release ai_data/training/step12_release --manifest-sha256 $sha
if ($LASTEXITCODE -ne 0) { throw '승인 릴리스 사전 검사 실패' }
$sha
```

STEP 13-PRE의 플래너에서 모델 JSON의 중복 키를 최상위와 중첩 객체 모두 거부한다. Unicode 이스케이프로 같은 키가 된 경우도 도구 실행 전에 차단한다. 기존 단일 정상 호출 및 `null` 계약은 유지한다. [배포와 교체 준비](STEP_13_PRE_DEPLOYMENT.md)

## PowerShell 커밋 준비

아래 스크립트는 작업 트리와 기존 후보 35개를 대조한다. 그대로 실행하면 읽기 전용 검사만 수행한다. 스테이징과 로컬 커밋은 아래 스크립트를 저장한 뒤 담당자가 별도 승인 후 `-Commit`을 지정할 때 진행한다.

```powershell
param([switch]$Commit)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath 'C:\FITIF_Work'
$paths = @(
  'ai_data/audit_step11i.py'
  'ai_data/compare_step11g_vram.py'
  'ai_data/compare_step12.py'
  'ai_data/curate_step11k.py'
  'ai_data/deploy_gemma_ollama.sh'
  'ai_data/expand_step11j.py'
  'ai_data/gemma_pilot.py'
  'ai_data/gemma_step11_preflight.py'
  'ai_data/merge_gemma_adapter.py'
  'ai_data/normalize_evaluation_response.py'
  'ai_data/rescore_step11g.py'
  'ai_data/review_step11l.py'
  'ai_data/step11j_scenarios.py'
  'ai_data/step12_release.py'
  'ai_data/train_step12.py'
  'backend/routers/gemma_chat.py'
  'backend/tests/test_chat_rag_integration.py'
  'docs/DEVELOPMENT_STATUS.md'
  'docs/DEV_LOG.md'
  'docs/NEXT_TASK.md'
  'docs/ROADMAP.md'
  'docs/STEP_11_G4_R_BASE_RESCORING.md'
  'docs/STEP_11_G5_G6_TRAINING_READINESS.md'
  'docs/STEP_11_I_TRAINING_SUITABILITY.md'
  'docs/STEP_11_J_STRUCTURED_DIALOGUES.md'
  'docs/STEP_11_K_TRAINING_CURATION.md'
  'docs/STEP_11_L_STEP_12_PREP.md'
  'docs/STEP_13_PRE_DEPLOYMENT.md'
  'medical_rag/tests/test_step11g_rescore.py'
  'medical_rag/tests/test_step11g5_training_readiness.py'
  'medical_rag/tests/test_step11i_suitability.py'
  'medical_rag/tests/test_step11j_expansion.py'
  'medical_rag/tests/test_step11k_curation.py'
  'medical_rag/tests/test_step11l_preparation.py'
  'medical_rag/tests/test_step13_preflight.py'
)
if ((git rev-parse HEAD) -ne '32c527766477a8ccd4dab9549ae7d5746bd1fd44' -or
    (git branch --show-current) -ne 'feature/fitif-app-integration') { throw '기준 HEAD 또는 브랜치가 변경됨' }
$before = @(git --no-optional-locks diff --cached --name-only)
if ($LASTEXITCODE -ne 0 -or $before.Count) { throw '인덱스 확인 필요' }
$tracked = @(git --no-optional-locks diff --name-only)
if ($LASTEXITCODE -ne 0) { throw '변경 파일 조회 실패' }
$untracked = @(git --no-optional-locks ls-files --others --exclude-standard)
if ($LASTEXITCODE -ne 0) { throw '미추적 파일 조회 실패' }
$excluded = @('docs/AI_DEVELOPMENT_PROGRESS.md', 'docs/AI_INTEGRATION_HANDOFF.md')
$actual = @($tracked + $untracked | Where-Object { $_ -notin $excluded } | Sort-Object -Unique)
if ($paths.Count -ne 35 -or (Compare-Object $paths $actual)) { throw '후보 목록 불일치' }
git --no-optional-locks diff --check -- @paths
if ($LASTEXITCODE -ne 0) { throw 'Git 공백 검사 실패' }
git --no-pager --no-optional-locks status --short -- @paths
if ($LASTEXITCODE -ne 0) { throw '후보 상태 조회 실패' }
if (-not $Commit) { return }
if ((Read-Host '검토를 마친 35개 파일만 스테이징하려면 STAGE 35 입력') -cne 'STAGE 35') { throw '스테이징 취소' }
if ((git rev-parse HEAD) -ne '32c527766477a8ccd4dab9549ae7d5746bd1fd44' -or
    (git branch --show-current) -ne 'feature/fitif-app-integration') { throw '확인 중 브랜치 또는 HEAD 변경 감지' }
$before = @(git --no-optional-locks diff --cached --name-only)
if ($LASTEXITCODE -ne 0 -or $before.Count) { throw '확인 중 인덱스 변경 감지' }
git add -- @paths
if ($LASTEXITCODE -ne 0) { throw '스테이징 실패' }
$staged = @(git --no-optional-locks diff --cached --name-only)
if ($LASTEXITCODE -ne 0 -or $staged.Count -ne 35 -or (Compare-Object $paths $staged)) {
    throw '스테이징 목록 불일치'
}
git --no-optional-locks diff --cached --check
if ($LASTEXITCODE -ne 0) { throw '스테이징 공백 검사 실패' }
git --no-optional-locks diff --quiet -- @paths
if ($LASTEXITCODE -ne 0) { throw '스테이징 후 파일 변경 감지' }
git --no-pager --no-optional-locks diff --cached --name-status
if ($LASTEXITCODE -ne 0) { throw '스테이징 요약을 읽을 수 없음' }
$stagedSnapshot = @(git --no-optional-locks diff --cached --raw --no-abbrev)
if ($LASTEXITCODE -ne 0) { throw '인덱스 지문 조회 실패' }
if ((Read-Host '35개 파일을 로컬 커밋하려면 COMMIT 35 입력') -cne 'COMMIT 35') { throw '커밋 취소' }
$latest = @(git --no-optional-locks diff --cached --raw --no-abbrev)
if ($LASTEXITCODE -ne 0 -or (Compare-Object $stagedSnapshot $latest) -or
    (git rev-parse HEAD) -ne '32c527766477a8ccd4dab9549ae7d5746bd1fd44' -or
    (git branch --show-current) -ne 'feature/fitif-app-integration') { throw '확인 중 인덱스 또는 브랜치 변경 감지' }
git --no-optional-locks diff --quiet -- @paths
if ($LASTEXITCODE -ne 0) { throw '확인 중 작업 트리 변경 감지' }
git commit -m 'feat: prepare reviewed Gemma training and deployment'
if ($LASTEXITCODE -ne 0) { throw '커밋 실패' }
$committed = @(git --no-optional-locks diff-tree --no-commit-id --name-only -r HEAD)
if ($LASTEXITCODE -ne 0 -or $committed.Count -ne 35 -or (Compare-Object $paths $committed)) {
    throw '생성된 커밋의 파일 목록 확인 필요'
}
git --no-pager --no-optional-locks log -1 --oneline
git --no-pager --no-optional-locks status --short --branch
```

위 목록에서 미추적 팀 문서 두 개와 Git 제외 상태의 VRAM JSON·데이터·모델·검수 원장을 제외한다. 두 번째 확인에서 취소하면 이미 스테이징한 파일은 인덱스에 남는다. 준비 단계에서는 Git 쓰기를 수행하지 않았다.

의료 RAG 385개와 백엔드 43개가 통과했다. 새로운 검증은 프로브 결과 일관성, 패딩, gradient 검사와 중복 JSON 차단을 포함한다.
