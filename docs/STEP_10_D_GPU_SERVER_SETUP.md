# STEP 10-D GPU 서버와 독립 학습 환경 준비

로컬 HEAD는 `3190c15`다. 아래 사양과 GPU 사용 상태는 2026-11-30 KST STEP 10-D 첫 접속 당시 담당자의 관측값이다. 재현 명령은 STEP 10-E 성공 환경에 맞췄다. [실측 결과](STEP_10_E_GPU_PILOT_RESULTS.md)

| 항목 | 확인값 |
| --- | --- |
| 접속 | `fitif@192.168.0.47`, 호스트명 `server301`, 공개키 등록 및 접속 성공 |
| OS·Python | Ubuntu 24.04.4 LTS. 최초 시스템 Python 3.12.3의 `ensurepip` 없음. 최종 uv 관리형 Python 3.12.3 |
| GPU | RTX 5090 2장, GPU당 32,607 MiB. STEP 10-D 첫 접속 당시 두 장 모두 다른 사용자 작업 중 |
| CUDA | NVIDIA 드라이버 595.99.02, 드라이버 표시 CUDA 13.2, `nvcc` 미확인 |
| 저장·메모리 | RAM 91 GiB 중 가용 59 GiB, 디스크 잔여 514 GiB, 사용자 할당량 제한 없음 |
| 작업 경로 | `/home/fitif/FITIF_GEMMA_TRAIN`, 최종 가상환경 `.venv-managed` |

기존 PyTorch 2.10.0 CUDA 12.8 휠을 유지한다. 드라이버에 표시된 13.2는 설치된 툴킷 또는 `nvcc`의 버전을 뜻하지 않는다. 공식 bitsandbytes 지원표에는 CUDA 12.8 휠의 Blackwell `sm120`이 포함된다. 서버 아키텍처, 설치된 패키지 조합, BF16·NF4 실행은 예약 후 검증한다. [PyTorch 공식 휠](https://pytorch.org/get-started/previous-versions/#v2100) · [bitsandbytes 대상 아키텍처](https://huggingface.co/docs/bitsandbytes/main/en/installation) · [Transformers Gemma 4 Unified](https://huggingface.co/docs/transformers/v5.10.0/en/model_doc/gemma4_unified)

STEP 10-E에서 물리 GPU 1번으로 파일럿을 완료했다. 그 실행의 종료 시점에는 해당 GPU 사용량이 2 MiB였고 실행 프로세스가 없었다. 실제 재실행 전 가용 상태는 별도로 확인한다. [STEP 10-E 실측](STEP_10_E_GPU_PILOT_RESULTS.md)

## 1. 관리자 경로 확인 후 전송

허용 파일은 다음 3개다. 비의료 대화 20개는 세 번째 모듈에 포함돼 있으며 기존 `environment.jsonl`과 내용이 같으므로 별도 JSONL이 필요 없다.

| Windows의 `ai_data/` 파일 | 역할 |
| --- | --- |
| `setup_gemma_gpu.sh` | venv·pip 확인 및 GPU 패키지 설치 |
| `gemma_pilot.py` | 토큰 길이·마스킹, GPU 점검, 10스텝 실행 및 결과 기록 |
| `gemma_environment_fixture.py` | 고정 비의료 대화 20개 |

관리자가 후보 경로를 확인하고 경로 생성 및 전송을 승인한 뒤 Windows PowerShell에서 실행한다. 기존 경로가 있으면 별도 확인한다. SSH는 기존에 확인된 호스트 키만 사용한다.

```powershell
& {
    $ErrorActionPreference = 'Stop'
    Set-Location -LiteralPath 'C:\FITIF_Work'
    $hostName = 'fitif@192.168.0.47'
    $trainRoot = '/home/fitif/FITIF_GEMMA_TRAIN'
    $files = @(
        'ai_data/setup_gemma_gpu.sh'
        'ai_data/gemma_pilot.py'
        'ai_data/gemma_environment_fixture.py'
    )
    foreach ($file in $files) {
        if (!(Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing file $file" }
    }
    if ([Array]::IndexOf([IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $files[0]).Path), [byte]13) -ge 0) {
        throw 'The Bash installer must use LF line endings'
    }
    & ssh -o BatchMode=yes -o StrictHostKeyChecking=yes $hostName 'set -eu; umask 077; test ! -e /home/fitif/FITIF_GEMMA_TRAIN; mkdir -m 700 /home/fitif/FITIF_GEMMA_TRAIN; mkdir -m 700 /home/fitif/FITIF_GEMMA_TRAIN/ai_data'
    if ($LASTEXITCODE -ne 0) { throw 'Server directory preparation failed' }
    & scp -o BatchMode=yes -o StrictHostKeyChecking=yes @files "${hostName}:$trainRoot/ai_data/"
    if ($LASTEXITCODE -ne 0) { throw 'SCP failed' }
}
```

## 2. 서버 경로·설치 승인 후 환경 준비

아래 명령은 재구축이 승인된 새 환경을 대상으로 같은 서버 Bash 세션에서 실행한다. 실제 파일럿의 설치 도구는 uv 0.13.10이다. 기존 `.venv-managed`가 있다면 설치 줄은 건너뛰고 가상환경 검증부터 시작한다. 설치 스크립트는 새 경로만 받는다.

```bash
set -euo pipefail
umask 077
export TRAIN_ROOT=/home/fitif/FITIF_GEMMA_TRAIN
cd "$TRAIN_ROOT"
test "$(hostname -s)" = server301
test "$(uname -m)" = x86_64
uv --version

export XDG_CACHE_HOME="$TRAIN_ROOT/cache/xdg"
export UV_CACHE_DIR="$TRAIN_ROOT/cache/uv"
export UV_PYTHON_INSTALL_DIR="$TRAIN_ROOT/python"
export HF_HOME="$TRAIN_ROOT/cache/huggingface"
export HF_HUB_CACHE="$HF_HOME/hub"
export HF_XET_CACHE="$HF_HOME/xet"
export HF_DATASETS_CACHE="$HF_HOME/datasets"
export HF_HUB_DISABLE_TELEMETRY=1
export TORCH_HOME="$TRAIN_ROOT/cache/torch"
export CUDA_CACHE_PATH="$TRAIN_ROOT/cache/cuda"
export TRITON_CACHE_DIR="$TRAIN_ROOT/cache/triton"
export TORCHINDUCTOR_CACHE_DIR="$TRAIN_ROOT/cache/torchinductor"
export TMPDIR="$TRAIN_ROOT/tmp"
export PYTHONNOUSERSITE=1
mkdir -p "$XDG_CACHE_HOME" "$UV_CACHE_DIR" "$UV_PYTHON_INSTALL_DIR" "$HF_HUB_CACHE" "$HF_XET_CACHE" \
  "$HF_DATASETS_CACHE" "$TORCH_HOME" "$CUDA_CACHE_PATH" "$TRITON_CACHE_DIR" \
  "$TORCHINDUCTOR_CACHE_DIR" "$TMPDIR" "$TRAIN_ROOT/models" "$TRAIN_ROOT/runs"

bash ai_data/setup_gemma_gpu.sh --install-approved "$TRAIN_ROOT/.venv-managed"
PY="$TRAIN_ROOT/.venv-managed/bin/python"
uv pip check --python "$PY"
CUDA_VISIBLE_DEVICES="" "$PY" -B -m ai_data.gemma_pilot env-check
```

설치 스크립트는 파일럿에서 확인한 주요 버전인 PyTorch `2.10.0+cu128`, torchvision `0.25.0+cu128`, Transformers `5.10.0`, PEFT `0.22.0`, TRL `1.19.0`, bitsandbytes `0.50.2`, Triton `3.6.0`을 고정한다. Pillow도 설치한다. Pillow 및 일부 전이 의존성의 실측 버전은 서버 기록을 확인해야 하며 이번 준비에서 임의로 고정하지 않았다. 신규 설치 결과를 `.venv-managed/requirements-resolved.txt`에 기록한다. `env-check`는 `Python.h`, 주요 패키지와 `Gemma4UnifiedProcessor` import를 검증한다.

## 3. 모델 다운로드·GPU 예약·실행 승인 후 파일럿

다운로드가 승인된 재구축에서 성공한 리비전을 사용한다. `model.safetensors`와 보조 파일은 이름을 명시한다. 이미 확보한 스냅샷은 SHA-256 확인만 수행할 수 있다. [공식 모델 파일 목록](https://huggingface.co/google/gemma-4-12B-it/tree/main) · [Hugging Face CLI](https://huggingface.co/docs/huggingface_hub/guides/cli)

```bash
MODEL_REVISION=43c9d014b231474fa7212dbb48a762566c2b255d
MODEL_SHA256=5a84cb313260ac447237b890387116dfa8682e49a6b44bc585ae8353abbff18d
MODEL_DIR="$TRAIN_ROOT/models/gemma-4-12B-it-$MODEL_REVISION"
HF="$TRAIN_ROOT/.venv-managed/bin/hf"
"$HF" download google/gemma-4-12B-it model.safetensors \
  --revision "$MODEL_REVISION" --local-dir "$MODEL_DIR"
printf '%s  model.safetensors\n' "$MODEL_SHA256" | (cd "$MODEL_DIR" && sha256sum --check --strict -)
"$HF" download google/gemma-4-12B-it config.json generation_config.json \
  processor_config.json tokenizer.json tokenizer_config.json chat_template.jinja \
  --revision "$MODEL_REVISION" --local-dir "$MODEL_DIR"
```

예약으로 배정받은 한 장의 GPU UUID를 사용한다. 첫 확인에서 배정 GPU에 실행 중인 연산이 발견되면 대기한다. 자원 예약은 서버 담당자의 배정이 기준이며 아래 점검은 그 상태를 재확인하는 절차다.

```bash
: "${FITIF_RESERVED_GPU_UUID:?Set the approved RTX 5090 UUID}"
[[ "$FITIF_RESERVED_GPU_UUID" =~ ^GPU-[0-9a-fA-F-]+$ ]]
gpu_name="$(nvidia-smi -i "$FITIF_RESERVED_GPU_UUID" --query-gpu=name --format=csv,noheader)"
[[ "$gpu_name" == *"RTX 5090"* ]]
nvidia-smi -i "$FITIF_RESERVED_GPU_UUID" --query-gpu=name,uuid,memory.free --format=csv
busy="$(nvidia-smi -i "$FITIF_RESERVED_GPU_UUID" --query-compute-apps=pid --format=csv,noheader)"
if [[ -n "$busy" ]]; then echo "Reserved GPU has an active compute process"; exit 1; fi
export CUDA_VISIBLE_DEVICES="$FITIF_RESERVED_GPU_UUID"
TRITON_PROBE_CACHE="$(mktemp -d "$TRITON_CACHE_DIR/probe.XXXXXX")"
TRITON_CACHE_DIR="$TRITON_PROBE_CACHE" "$PY" -B -m ai_data.gemma_pilot gpu-check
"$PY" -B -m ai_data.gemma_pilot lengths --snapshot "$MODEL_DIR" --environment-pilot
RUN_DIR="$TRAIN_ROOT/runs/qlora-$(date -u +%Y%m%dT%H%M%SZ)"
"$PY" -B -m ai_data.gemma_pilot train --snapshot "$MODEL_DIR" \
  --environment-pilot --steps 10 --output "$RUN_DIR" --execute-approved-pilot
```

빈 캐시에서 구동하는 `gpu-check`는 단일 GPU의 SM 12.0, Triton 드라이버 빌드 및 BF16·NF4 역전파를 점검한다. 실행은 최대 길이 설정 768, 마이크로 배치 1, 누적 4, LoRA 랭크 8을 사용한다. 실제 STEP 10-E 입력의 최대값은 48토큰이다. `metrics.json`과 어댑터는 `runs/`에 남긴다.

이 문서는 재현 절차다. STEP 10-E에서 제공된 실제 실행 결과와 로컬 검증은 별도로 기록했다. [STEP 10-E 결과](STEP_10_E_GPU_PILOT_RESULTS.md)
