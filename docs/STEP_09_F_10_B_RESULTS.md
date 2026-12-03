# STEP 09-F / STEP 10-B 실행 결과

## 의료 RAG의 내부 승인과 품질 검수

2026-11-27 담당자 결정의 22개 범위를 기록했다. [기존 요청표](../medical_rag/evaluation/STEP_09_E_APPROVAL_BATCH.md)와 대조하고, 파일·페이지·범위 SHA-256은 3개 판본의 22개 범위 모두에서 일치했다. 실제 승인 기록은 청킹·BM25·EMBED·인용을 각각 검증한다. 메모리 벡터 검색은 같은 활성 청크 집합만 사용한다. 데이터 저장, 외부 전송, 학습은 이 결정 범위 밖이다.

| 판본 | 활성 범위 | 해시 일치·품질 확인 대기 | 청크 / E5 임베딩 |
| --- | --- | --- | ---: |
| ADA/EASD Diabetologia 2026 | A26-original, A26-A, A26-B, A26-G, A26-H | A26-운동, C, D, E, F, I, A26-S09-01·02·03 | 5 / 5 |
| WHO 2020 | 없음 | W20-01·02·06, W20-S09-01·02 | 0 / 0 |
| WHO 2023 | W23-01 | W23-S09-01·03 | 1 / 1 |

런타임 권한 등록 시각은 2026-11-27T16:42:02.833619+09:00이다. 별도 기간을 연장하지 않고 기존 원본 추출 승인 만료를 운영상 상한으로 적용한다. ADA/EASD는 2026-12-26T13:10:25.838055+09:00, WHO는 2026-12-27T11:55:55.909929+09:00이다. 철회나 만료는 각각 활성 청크, BM25 및 메모리 벡터 사용을 차단한다. 실제 코퍼스의 일회성 검증 인스턴스에서 ADA/EASD 철회 후 관련 검색 결과와 벡터가 제거됐고, 남은 WHO 권한에 만료 경계 시각을 주입했을 때 검색과 임베딩 후보가 비었다. 실제 담당자 승인 기록이나 기존 서비스는 철회하지 않았다.

Springer의 CC BY 4.0 권리 표시와 WHO의 비상업·동일조건·출처 표시, 번역 안내 및 제3자 크레디트 예외를 대조했다. 로컬 범위 대조의 근거는 기존 화면 검수 기록이다. 별도 크레디트 자료 및 주변 표·그림·캡션은 활성 범위에 포함하지 않았다. ADA/EASD의 6개 조건부 임상 후보는 대상·금기·연구 한계 검수 기록 확정이, 신규 섹션 7개와 기존 WHO 2020 후보 3개는 페이지 전체 읽기 순서나 본문 경계 확인이 남았다. 회전 텍스트 경고가 한 차례 발생했으며 지정 범위 해시는 일치했다. 원래 보류 11개와 ADA Standards·KDA는 등록하지 않았다. [Springer 권리](https://link.springer.com/article/10.1007/s00125-026-06855-7#rightslink) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) · [WHO 권리](https://www.who.int/about/policies/publishing/copyright) · [CC BY-NC-SA 3.0 IGO](https://creativecommons.org/licenses/by-nc-sa/3.0/igo/)

## 실제 검색 평가

실제 E5-small 오프라인 스냅샷으로 문헌 2개·청크 6개에서 실행했다. 17개 중 기존 정답 위치가 있는 5개(복합 질의 포함 6절)와 근거 부족 6개를 평가했다. 나머지 6개는 독립 골드 대기다. `exercise-02`의 균형 운동 근거는 활성 범위에 없고, `bp-01`의 표준 혈압 측정법 근거도 이 코퍼스에서 확인되지 않았다. `glucose-01`, `hypo-01`, `med-01`, `older-02`는 C·I·C/D·E의 기기, 환자군, 연구 및 적용 조건 확인이 남아 있다.

운영 기준 0.82에서 E5·RRF·적용 가능성 판정의 정답 범위 Recall@5는 모두 0/6절이었다. BM25는 2/6절이다. 양의 유사도만 허용한 E5 순위 확인은 6/6절이었다. 문서가 6개뿐이므로 이 진단으로 임계값 변경을 결정하지 않는다. 적용 가능성 경로의 전체 충분성 정확도는 6/11건(54.5%)으로, 근거 부족 6건은 모두 차단했고 정답이 있는 5건도 모두 차단했다. 평균 검색 지연은 15.4ms였다. 해당 실행에서 반환 근거가 없어 출처 정확도와 적용 통과율은 산출할 수 없다.

SQLite 벡터 캐시는 EMBED와 별도 저장 권한을 모두 매번 재검증하고, 철회 시 동일 원본의 모든 모델별 파생 행을 삭제하고 재등록을 차단한다. 원본 텍스트를 저장하지 않는다. 합성 테스트 4개에서 독립 권한, 키 분리, 재열기 후 철회, 만료 삭제를 확인했다. 물리 매체와 백업·스냅샷 삭제는 별도 운영 정책이 필요하다. 실제 문헌에는 SQLite를 연결하지 않았다.

```powershell
$env:HF_HUB_OFFLINE='1'
$env:TRANSFORMERS_OFFLINE='1'
.\.venv\Scripts\python.exe -B -m medical_rag.evaluation.step09f_local_run --model ai_artifacts/models/multilingual-e5-small/614241f622f53c4eeff9890bdc4f31cfecc418b3
```

## 대화 데이터

STEP 10-A의 추가 검수 120개에서 상황과 맞지 않는 일반 응답 90개와 분할 간 반복 답변 30개를 식별했다. 학습용 114개(90+24)를 수정했다. 나머지 6개는 고정 검증·테스트에 있어 원본을 유지하고 행별 검수 자료에 표시했다. 검증과 테스트 사이의 공통 문구 3종은 남아 있으며 학습 분할의 해당 후속 답변은 교체했다. 전체 500개(460/20/20)의 검수용 JSONL에 대화 ID, 내용 해시, 사전 검수 플래그, 언어·임상 판정 칸을 기록했다. 데이터 스키마와 분할은 재검증했고 사람의 독립 언어·임상 승인 필드는 비어 있다. 의료 대화는 학습에 사용하지 않았다.

산출물은 Git 제외 경로 `ai_data/training/step10b/`의 `independent_review.jsonl`과 분할별 JSONL이다. 검증·테스트 SHA-256은 STEP 10-A와 동일하다. `environment.jsonl`은 환경 점검용으로 별도 작성한 비의료 대화 20개다.

## RTX 5090 단일 GPU 파일럿

팀원 서버 사용 허가, 접속 정보 및 예약된 GPU 가용성이 확인되기 전이라 실제 설치·검증·다운로드·학습을 시작하지 않았다. 결과적으로 실설치 버전, 손실, 소요 시간, VRAM 및 어댑터 재로딩 실측은 아직 없다. 기존 Ollama와 STT 구성은 그대로 유지했다.

승인된 독립 작업 환경에서 다음 명령을 사용한다. 공식 체크포인트 리비전과 체크섬 목록은 설치·다운로드 전에 고정한다. [모델 카드](https://huggingface.co/google/gemma-4-12B-it) · [설치 및 체크포인트 확인 절차](STEP_10_A_GPU_PILOT.md)

```bash
set -euo pipefail
umask 077
nvidia-smi
export CUDA_VISIBLE_DEVICES="${FITIF_RESERVED_GPU:?Set the allocated GPU index}"
bash ai_data/setup_gemma_gpu.sh --install-approved "$FITIF_GPU_VENV"
PY="$FITIF_GPU_VENV/bin/python"
"$PY" -m ai_data.gemma_pilot gpu-check
"$FITIF_GPU_VENV/bin/hf" download google/gemma-4-12B-it \
    --revision "$APPROVED_MODEL_REVISION" --local-dir "$MODEL_DIR" --exclude '*.bin' '*.py'
(cd "$MODEL_DIR" && sha256sum --check "$APPROVED_MODEL_HASHES")
"$PY" -m ai_data.gemma_pilot lengths --snapshot "$MODEL_DIR" --environment-pilot
"$PY" -m ai_data.gemma_pilot train --snapshot "$MODEL_DIR" --environment-pilot \
    --steps 10 --output "$PILOT_RUN" --execute-approved-pilot
```

환경 파일럿 모드는 고정 비의료 20개만 읽는다. 10스텝, assistant 손실 마스크, NF4/BF16, 최대 할당·예약 VRAM, 시간, 손실, Safetensors 어댑터 저장 및 같은 베이스에서 재로드 후 유한 로짓을 확인하도록 구성했다.

로컬 회귀는 기존 274개와 합성 저장 테스트 4개를 포함한 RAG 278개, 모의 백엔드 24개 모두 통과했다.
