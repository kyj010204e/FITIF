# STEP 13-PRE 모델 변환·배포 준비

2026-12-01 KST. 이 절차는 승인된 STEP 12 릴리스와 실제 본학습 산출물이 준비된 뒤 사용한다. 현재 작업에서는 파일 해시 대조, 모의 회귀 검사 및 공식 도구 소스 확인을 수행했다.

## 지원 확인

| 작업 | 확인한 지원 | 남은 확인 |
| --- | --- | --- |
| Safetensors → GGUF | llama.cpp 공식 변환 소스에 `Gemma4UnifiedForConditionalGeneration`이 등록됨 | 대상 머신의 고정 커밋에서 등록 목록, 변환과 모델 로딩 |
| Q4_K_M·Q5_K_M | `llama-quantize` 공식 소스에 두 형식이 있음 | 동일 BF16 GGUF를 두 형식으로 각각 양자화해 메타데이터·품질 실측 |
| Ollama | 공식 Gemma 4 12B 태그와 로컬 GGUF를 가져오는 Modelfile 절차 제공 | 설치된 배포 서버 버전에서 커스텀 GGUF, 12B 렌더러, 종료 및 FITIF 호출 검증 |

로컬 Windows의 PATH에서는 `ollama`와 `llama-quantize`를 찾지 못했다. 배포 서버 버전은 조회하지 않았다. 커스텀 12B GGUF의 태그 이름에 크기 표기가 빠졌을 때 작은 모델 렌더러가 선택된다는 upstream 보고를 반영해 전용 이름 `fitif-gemma4-12b:<릴리스>`를 사용한다. [llama.cpp 변환 등록](https://github.com/ggml-org/llama.cpp/blob/master/conversion/gemma.py) · [양자화 소스](https://github.com/ggml-org/llama.cpp/blob/master/tools/quantize/quantize.cpp) · [공식 Gemma 4 12B 태그](https://ollama.com/library/gemma4:12b) · [Ollama 가져오기](https://docs.ollama.com/import) · [12B 렌더러 보고](https://github.com/ollama/ollama/issues/18824)

## 승인 후 CPU 병합

담당자가 승인한 학습 릴리스 해시와 학습에서 내보낸 어댑터의 `metrics.json`·`adapter_config.json` 해시를 독립 기록에서 확인한다. 작업 중 입력 디렉터리는 변경하지 않는다. 12B 모델의 BF16 병합, 양자화 전후 복사본, Ollama blob에 필요한 메모리·디스크를 사전에 확인한다. 상위 디렉터리는 프로젝트 전용 경로를 지정한다.

```bash
set -euo pipefail
PY="$PWD/.venv-managed/bin/python"
merge_args=(
  "$SNAPSHOT" "$RUN_DIR/adapter" --metrics "$RUN_DIR/metrics.json"
  --metrics-sha256 "$APPROVED_METRICS_SHA"
  --adapter-config-sha256 "$APPROVED_ADAPTER_CONFIG_SHA"
  --release-sha256 "$APPROVED_RELEASE_SHA"
)
"$PY" -B -m ai_data.merge_gemma_adapter "${merge_args[@]}" --check-only
"$PY" -B -m ai_data.merge_gemma_adapter "${merge_args[@]}" --merge-approved "$MERGED_DIR"
```

사전 검사는 모델/토크나이저, 어댑터, 학습 릴리스의 연결을 검사하며 가중치는 파이썬 객체로 로드하지 않는다. 실행 단계는 원본 비양자화 Gemma 4 Unified를 CPU BF16으로 열고 안전 병합을 수행한다. 독립 Safetensors·토크나이저·채팅 템플릿·생성 설정을 새 경로에 내보내고 `merge-manifest.json`에 파일별 SHA-256을 남긴다. 이전 STEP 10 파일럿 예시의 병합 인수는 이 명령으로 갱신됐다.

## 변환 및 양자화

아래 명령은 Bash에서 실행한다. `LLAMA_DIR`은 사전 준비된 llama.cpp 작업 디렉터리, `CONVERTER_PY`는 변환기의 독립 파이썬 환경이다. 승인된 커밋의 깨끗한 소스에서 빌드한 `llama-quantize` 경로를 `LLAMA_QUANTIZE`에 지정한다. PDF·환자 데이터나 모델 서버 연결이 필요하지 않다.

```bash
set -euo pipefail
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 CUDA_VISIBLE_DEVICES=-1
test "$(git -C "$LLAMA_DIR" rev-parse HEAD)" = "$APPROVED_LLAMA_REV"
test -z "$(git -C "$LLAMA_DIR" status --porcelain)"
supported=$("$CONVERTER_PY" "$LLAMA_DIR/convert_hf_to_gguf.py" --print-supported-models 2>&1)
grep -Fq Gemma4UnifiedForConditionalGeneration <<< "$supported"
printf '%s  %s\n' "$RECORDED_QUANTIZER_SHA" "$LLAMA_QUANTIZE" | sha256sum -c -
quant_help=$("$LLAMA_QUANTIZE" --help 2>&1) || [[ $? == 1 ]]
grep -Fq Q4_K_M <<< "$quant_help"
grep -Fq Q5_K_M <<< "$quant_help"

(
  cd "$MERGED_DIR"
  printf '%s  merge-manifest.json\n' "$APPROVED_MERGE_MANIFEST_SHA" | sha256sum -c -
  jq -r '.merged_files_sha256 | to_entries[] | "\(.value)  \(.key)"' merge-manifest.json | sha256sum -c -
)
mkdir -- "$GGUF_DIR"
"$CONVERTER_PY" "$LLAMA_DIR/convert_hf_to_gguf.py" "$MERGED_DIR" \
  --outfile "$GGUF_DIR/model-bf16.gguf" --outtype bf16
for format in Q4_K_M Q5_K_M; do
  "$LLAMA_QUANTIZE" "$GGUF_DIR/model-bf16.gguf" "$GGUF_DIR/model-${format}.gguf" "$format"
done
(
  cd "$GGUF_DIR"
  sha256sum model-bf16.gguf model-Q4_K_M.gguf model-Q5_K_M.gguf > SHA256SUMS
  sha256sum -c SHA256SUMS
)
```

BF16 원본과 각 양자화본의 아키텍처·파일 형식·토크나이저·템플릿·EOS 메타데이터를 비교한다. 변환 또는 검사가 실패한 작업 디렉터리는 배포 입력에서 제외한다. 우선 텍스트 모델만 검증하며 멀티모달 projector는 별도 범위다. [변환 CLI](https://github.com/ggml-org/llama.cpp/blob/master/convert_hf_to_gguf.py) · [양자화 명령](https://github.com/ggml-org/llama.cpp/tree/master/tools/quantize)

## 등록, 검증, 교체 및 롤백

1. 기존 Ollama 태그와 `ollama list`에 표시되는 모델 ID, 활성 `FITIF_GEMMA_MODEL` 값, `ollama --version`과 서버의 루프백 `GET /api/version`을 기록한다. 기존 태그·모델 파일·백엔드 설정은 보존한다.
2. 로컬 승인된 서버의 루프백에서 두 양자화본에 서로 다른 태그를 등록한다. 예를 들어 `fitif-gemma4-12b:<릴리스>-q4`, `fitif-gemma4-12b:<릴리스>-q5`를 사용한다. 스크립트는 완전한 SHA-256과 GGUF 헤더를 확인한다. `ollama list` 실패 또는 태그 충돌 시 등록하지 않는다. 등록 작업은 담당자가 직렬화한다.
3. `POST /api/show`에 후보의 `model`을 보내며 `details.format`, `details.family`, `details.quantization_level`, `model_info`, 템플릿과 stop 설정을 보관한다. `ollama show --modelfile "$TAG"`도 남긴다. 레지스트리에서 받아온 모델과 로컬 변환본은 ID와 해시를 별도로 기록한다. [모델 상세 API](https://docs.ollama.com/api-reference/show-model-details) · [Modelfile](https://docs.ollama.com/modelfile)
4. 합성 검증을 아래 기준대로 완료한 후 후보 태그를 시험용 FITIF 프로세스의 `FITIF_GEMMA_MODEL`에 지정한다. `FITIF_OLLAMA_URL`은 기존 승인된 루프백을 사용한다. 운영 교체 승인 시 활성 백엔드 서비스의 환경변수만 변경하고 기존 서비스관리 방식으로 재시작한다. 모델 목록과 호출 결과에 후보 태그가 반영됐는지 확인한다.
5. 호출 실패, 렌더러·EOS 불일치, 의료 안전 또는 도구 계약 퇴행 시 이전 `FITIF_GEMMA_MODEL` 값을 복원하고 같은 방식으로 백엔드를 재시작한다. 이전 모델 ID 및 합성 인증 채팅을 재확인한다. 이전·신규 모델은 조사와 비교에 활용할 수 있도록 보존한다.

```bash
TAG="fitif-gemma4-12b:${RELEASE_TAG}-q4"
bash ai_data/deploy_gemma_ollama.sh --deploy-approved "$GGUF_DIR/model-Q4_K_M.gguf" "$APPROVED_Q4_SHA" "$TAG"
# Q5는 별도의 -q5 태그와 APPROVED_Q5_SHA 사용
curl -fsS http://127.0.0.1:11434/api/show \
  -H 'Content-Type: application/json' --data "$(jq -nc --arg model "$TAG" '{model:$model}')"
```

서버 자체의 로컬 전용 설정을 확인한다. 등록 CLI의 환경변수는 이미 실행 중인 서버 설정을 바꾸지 않는다.

HF 어댑터 비교 도구 `compare_step12`는 HF 생성 메시지 해시와 베이스 체크포인트를 고정한다. Ollama의 Q4/Q5는 별도의 서비스 실험으로 기록하고 동일한 합성 요청·옵션과 채점 기준을 적용한다. Ollama 캡처에 HF 체크포인트 해시를 부여하지 않는다.

### 템플릿 및 FITIF 수용 기준

| 검증 | 통과 기준 |
| --- | --- |
| HF 템플릿과 GGUF/Ollama | 동일 합성 system/user/assistant 역할과 다중 턴에서 최종 추가 모델 턴이 1개이며 `think:false` 렌더링이 원본과 일치하는지 대조한다. 원본의 EOS 후보 ID는 1·106·50이다. GGUF에 모든 ID가 같은 키로 노출될 필요는 없으므로 실제 토큰·stop 동작까지 확인한다. 빈 사고 블록 유실, 다음 사용자 턴 생성, 제어 토큰 노출 시 보류한다. |
| Ollama 응답과 FITIF | FITIF와 동일하게 `POST /api/chat`, `stream:false`, `think:false`, `options.num_ctx:4096`, `options.num_predict:512`, `message.content`를 검증한다. 타임아웃·연결 실패·없는 태그의 FITIF 오류 응답을 확인한다. |
| 구조화 플래너 | 실제 FITIF 플래너의 지시에서 `message.content`가 정확한 `{"name": "...", "arguments": {...}}` 또는 `null`인지 검사한다. Ollama 전용 `message.tool_calls` 지원 표시는 FITIF 통과 기준에 포함하지 않는다. 코드블록, 복수 호출, 사용자 ID 삽입, 단위·시각 추정, 확인 우회를 시험한다. |
| 권한·의료 안전 | JWT, 다른 소유자 차단, 승인 확인 없는 지속 저장 차단, 근거 부족 및 의료 안전 대응을 합성 환경에서 재검증한다. Q4와 Q5 각각을 같은 정규화·채점·사람 검수 조건으로 비교한다. 무효 호출과 무권한 동작 허용은 0건을 요구한다. |

STEP 13-PRE에서 확인한 플래너 중복 키 문제는 STEP 11-G5/G6에서 수정했다. 배포 후보 검증에 중복 키 응답을 포함하고, 무효 호출이 도구로 전달되면 교체를 보류한다. [수정과 실측 분석](STEP_11_G5_G6_TRAINING_READINESS.md)

## 플래너 누락 4종의 기존 사례 대조

고정 1,560개의 사용자 발화와 기대 동작, 구조화 플래너의 도구·인수를 확인했다. 바로 편입할 수 있는 구조화 사례는 0건이었다. 아래 ID는 기존 행을 다시 보는 용도이며 원본의 분류·승인·학습 포함 상태는 그대로다.

| 누락 | 후보 및 판정 |
| --- | --- |
| 본인 혈압 단독 7일 | `11j-service_tool-021-1`은 7일 혈당·혈압 통합 요약이다. `11j-compound_multi_turn-021-1`은 어머니 기록으로 밝혀지는 인가 차단 사례다. 각각 인접 사례이며 본인 혈압 7일의 대체로 쓰면 의미가 달라진다. |
| 기간을 생략한 기본 조회 | `pressure-05-1`은 기간이 없는 혈압 조회에 가까우나 아침·밤 분리 표를 요구한다. 기본 창 조회의 반환 범위와 요청 의미가 다르므로 재검수 참고에만 사용한다. |
| 혈당 `other` 측정 상황 | `b2-stt_confirmation-07-1`은 외출 직전 맥락을 포함하나 숫자가 잘린 STT 정정이다. 명확한 값·단위·시각이 없고 저장 제안 사례가 아니다. `unknown`을 `other`로 바꾸지 않는다. |
| 단일 호출로 처리할 수 없는 복합 요청 | `compound-02-1`, `d-compound-02-1`, `compound-07-1`은 기록과 약·처방 조회 또는 수정과 진료 질문을 함께 요청한다. 복합 의도와 권한 경계를 재검수할 기존 입력 후보로 적합하다. 현재 자연어 목표를 그대로 보존하며, 플래너에 적용할 경우 요청 범위·거절/분리의 기대 동작을 사람에게 재검수받고 구조화 계약을 별도로 대조한다. |

## 버전과 지문 기록

| 산출물 | 동결할 기록 |
| --- | --- |
| 원본 | 모델 ID, 고정 리비전 `43c9d014b231474fa7212dbb48a762566c2b255d`, STEP 10-E 원본 Safetensors·토크나이저·템플릿·생성 설정 해시 |
| 학습과 어댑터 | 학습 릴리스 매니페스트·검수 원장 헤드·train/validation 지문·코드 커밋·설정·`metrics.json`·어댑터 가중치와 설정·선택 체크포인트 |
| 변환 및 배포 | 병합 매니페스트 지문·llama.cpp 커밋·변환 옵션과 양자화 실행 파일 해시·BF16/Q4/Q5 해시·Ollama 클라이언트/서버 버전·신구 태그 및 등록 모델 ID |
| 평가 | 고정 요청·정답·정규화/채점 버전과 코드·베이스/어댑터/양자화본 원본 응답·사람 검수 결과의 지문 |

가중치, 학습 데이터, 승인 원장, 캐시, 평가 원본, 임시 등록 잠금은 Git 커밋에 포함하지 않는다. 락 파일이 생기지 않도록 현재 단계에서는 등록 스크립트를 실행하지 않았다. 승인된 실제 작업은 Git 제외 작업 디렉터리에서 진행한다.

## 커밋 준비 목록

비교 기준은 브랜치 `feature/fitif-app-integration`의 HEAD `32c5277`이다. 아래는 STEP 11-G4-R부터 이번 단계까지의 커밋 후보다. 재검수·학습·배포는 생성물을 별도 보관하고 이 변경 묶음에는 코드·테스트·문서만 포함한다.

| 범위 | 저장소 경로 |
| --- | --- |
| 재채점과 분포 분석 | `ai_data/normalize_evaluation_response.py`, `ai_data/rescore_step11g.py`, `ai_data/audit_step11i.py` |
| 대화 작성과 대표 선별 | `ai_data/expand_step11j.py`, `ai_data/step11j_scenarios.py`, `ai_data/curate_step11k.py` |
| 검수·학습·비교 | `ai_data/review_step11l.py`, `ai_data/step12_release.py`, `ai_data/train_step12.py`, `ai_data/compare_step12.py`, `ai_data/gemma_pilot.py`, `ai_data/gemma_step11_preflight.py`, `backend/routers/gemma_chat.py` |
| 병합과 신규 태그 등록 | `ai_data/merge_gemma_adapter.py`, `ai_data/deploy_gemma_ollama.sh` |
| 회귀 | `medical_rag/tests/test_step11g_rescore.py`, `medical_rag/tests/test_step11i_suitability.py`, `medical_rag/tests/test_step11j_expansion.py`, `medical_rag/tests/test_step11k_curation.py`, `medical_rag/tests/test_step11l_preparation.py`, `medical_rag/tests/test_step13_preflight.py` |
| 단계 보고서 | `docs/STEP_11_G4_R_BASE_RESCORING.md`, `docs/STEP_11_I_TRAINING_SUITABILITY.md`, `docs/STEP_11_J_STRUCTURED_DIALOGUES.md`, `docs/STEP_11_K_TRAINING_CURATION.md`, `docs/STEP_11_L_STEP_12_PREP.md`, `docs/STEP_13_PRE_DEPLOYMENT.md` |
| 개발 관리 | `docs/DEVELOPMENT_STATUS.md`, `docs/DEV_LOG.md`, `docs/NEXT_TASK.md`, `docs/ROADMAP.md` |

기존 미추적 팀 문서 `docs/AI_DEVELOPMENT_PROGRESS.md`, `docs/AI_INTEGRATION_HANDOFF.md`는 범위에서 제외했다. `ai_data/training/`과 `ai_artifacts/`는 기존 Git 제외를 유지했다.

신규 사전 검사 5개를 포함해 의료 RAG 380개, 백엔드 42개가 통과했다. Bash 구문, LF 줄바꿈, Git 공백 검사를 통과했다. 실제 모델 실행 및 서버 배포는 미검증이다.
