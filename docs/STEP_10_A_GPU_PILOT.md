# STEP 10-A Gemma 데이터 검수와 GPU 파일럿

## 데이터 검수

고정된 STEP 09-D 500개에 작성 코드와 별도의 검사를 적용했다. 입력 형식, 개인정보 패턴, 분할·그룹 중복, 한국어 조사, 후속 답변 반복, 응급 신고 및 도구 실행을 했다는 근거 없는 표현을 점검했다. 자연스러움, 쉬운 존댓말, 의도에 맞는 확인 질문, 의료 정확성, 턴 간 대상 유지, 제시하지 않은 건강정보 생성 여부는 대표 사례를 수동 대조했다. 전수 대화의 독립 화자·임상 판정은 아직 대기 중이다.

| 단계 | 검사 통과 | 수정·추가 확인 | 제외 후보 |
| --- | ---: | ---: | ---: |
| 원본 500개 | 354 | 146 | 0 |
| 수정본 500개 | 380 | 120 | 0 |

학습 38개에서 조사 오류와 말하기 어려운 응급 상황의 신고 안내를 수정했다. 38개 중 12개는 다른 검수 조건도 남아 있다. 못 알아들은 표현을 임의 확정하는지, 복합 요구의 두 가지 목적을 유지하는지, 사용자 조건과 무관한 일반론을 생성하는지 추가로 검토한다. 검사 통과는 독립 승인과 별개다. 학습용 승인 0개이며 500개 모두 승인 대기 상태다.

분할 간 반복은 불안 완화, 복합 질문 단계화, 근거 부족 응답의 후속 문구 3종이다. 대화와 그룹의 직접 중복은 검출되지 않았지만 답변 문구 암기를 보상할 수 있다. 고정 평가 세트는 유지하고 동일 문구 점수와 행동 점수를 분리한다. 공유 문구가 있는 평가 항목을 별도 집계해 민감도를 비교한다.

학습/검증/테스트 460/20/20, 다중 턴 180개다. 검증 및 테스트 SHA-256은 각각 `370eeda0ad6e8bb0ed08ba04e99ca80a2e9797274586c5cb46099dfc64da9cf6`, `e629bdcb6cc1426386e0c8d2cf674f7a3fdfbae9d16aac76aa091febda5cb014`이며 원본과 동일하다. 수정본과 행별 분류는 Git 제외 경로 `ai_data/training/step10a/`에 보관한다.

## 모델과 환경

공식 instruction-tuned 체크포인트는 `google/gemma-4-12B-it`이며 Apache-2.0, Safetensors, Gemma 4 Unified다. 공식 리비전 커밋을 고정하고 manifest로 무결성을 확인한 뒤 모델 파일을 사용한다. Ollama의 제공 태그는 별도 배포 아티팩트다. [Google 모델 카드](https://huggingface.co/google/gemma-4-12B-it) · [Ollama 태그](https://ollama.com/library/gemma4:12b)

팀 제공 RTX 5090 2장 구성에서 초기 파일럿은 한 장만 노출한다. GPU당 32 GiB급 메모리와 SM 12.0을 전제로 한다. 두 장의 메모리를 합산해서 설정하지 않는다. 서버 OS, 드라이버, VRAM 총량, 여유 메모리와 디스크는 현장에서 확인한다. 아래는 Linux x86-64/Python 3.12 후보 환경이다. CUDA 12.8 PyTorch 휠과 Gemma4 Unified가 문서화된 Transformers 5.10.0을 사용하고 PEFT·TRL·bitsandbytes 해석 결과는 `pip freeze`로 남긴다. 4비트 연산 및 backward를 검증하기 전까지 호환성을 확정하지 않는다. [PyTorch 휠](https://pytorch.org/get-started/previous-versions/) · [Transformers 5.10.0 모델 문서](https://huggingface.co/docs/transformers/v5.10.0/en/model_doc/gemma4_unified) · [bitsandbytes 설치](https://huggingface.co/docs/bitsandbytes/installation)

## 승인 후 서버 명령

각 명령은 해당 작업의 별도 승인 후 실행한다. 아래 변수를 실제 승인 경로로 설정한다. 작업 디렉터리와 산출물은 저장소 밖의 비공개 경로에 둔다.

```bash
set -euo pipefail
umask 077
export CUDA_VISIBLE_DEVICES=0
bash ai_data/setup_gemma_gpu.sh --install-approved "$FITIF_GPU_VENV"
PY="$FITIF_GPU_VENV/bin/python"
nvidia-smi -L
"$PY" -m ai_data.gemma_pilot gpu-check
# 공식 모델 리비전을 확인하고 별도 다운로드 승인을 받은 뒤 수행
"$FITIF_GPU_VENV/bin/hf" download google/gemma-4-12B-it \
  --revision "$APPROVED_MODEL_REVISION" --local-dir "$MODEL_DIR" --exclude '*.bin' '*.py'
# 승인된 공식 파일 해시 목록의 경로가 체크포인트 디렉터리를 기준으로 작성되어 있어야 함
(cd "$MODEL_DIR" && sha256sum --check "$APPROVED_MODEL_HASHES")
"$PY" -m ai_data.gemma_pilot lengths --snapshot "$MODEL_DIR" --data "$AUDITED_DATA"
# 전체 데이터 독립 검수와 학습 승인 후에만 수행
"$PY" -m ai_data.gemma_pilot train --snapshot "$MODEL_DIR" --data "$AUDITED_DATA" \
  --output "$PILOT_RUN" --steps 10 --execute-approved-pilot
```

파일럿 기본값은 길이 768, batch 1, 누적 4, LoRA r=8, NF4/BF16, 10스텝이다. 사용자 토큰을 손실에서 제외하며 경계가 불확실하거나 너무 긴 행은 중단한다. 어댑터와 프로세서만 저장한다. 10스텝은 양자화·역전파·저장 확인의 출발점이다. 학습 효과나 임상 안전성은 고정 테스트와 별도의 행동 평가가 필요하다.

### 승인 후 내부 Ollama 검증

원래 비양자화 체크포인트에 어댑터를 CPU에서 병합한다. RAM과 디스크 여유를 확인한다. 12B BF16 가중치만 약 24 GB이며 병합·변환에는 별도 복사본과 작업 메모리가 필요하다. Gemma4 Unified를 처리하는 llama.cpp의 검증된 버전을 사용한다. 양자화 및 Ollama 호환성은 별도 확인한다. [llama.cpp 변환과 양자화](https://github.com/ggml-org/llama.cpp/blob/master/tools/quantize/README.md) · [Ollama GGUF 가져오기](https://docs.ollama.com/import)

```bash
"$PY" -m ai_data.merge_gemma_adapter "$MODEL_DIR" "$PILOT_RUN/adapter" "$MERGED_DIR" --merge-approved
"$CONVERTER_PY" "$LLAMA_CPP/convert_hf_to_gguf.py" "$MERGED_DIR" --outtype bf16 --outfile "$BF16_GGUF"
"$LLAMA_QUANTIZE" "$BF16_GGUF" "$PILOT_GGUF" Q4_K_M
sha256sum "$PILOT_GGUF"
# 검수 기록에 확정된 해시를 지정한다. 운영 서비스 모델 태그는 유지한다.
bash ai_data/deploy_gemma_ollama.sh --deploy-approved "$PILOT_GGUF" "$REVIEWED_GGUF_SHA256" fitif-gemma4-pilot:v1
```

스크립트만 준비했다. 서버에 접속하거나 패키지·모델을 다운로드하지 않았고, GPU 검증·토큰 실측·학습·배포도 수행하지 않았다.

로컬 재검증은 기존 승인 E5 스냅샷을 오프라인으로 사용한 RAG 274개와 모의 백엔드 24개가 모두 통과했다. 신규 Python 구문과 합성 템플릿의 다중 턴 assistant-only 마스킹을 확인했다.
