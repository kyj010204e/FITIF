# STEP 11-L / 12-PRE 사람 검수 및 학습 준비

STEP 11-K의 대표 705개를 검수 시작점으로 사용한다. 대표는 채팅 연습 668개, 측정 도구 플래너 20개, 평가 형식 연습 17개다. 원본 후보 1,560개와 기존 검수 파일은 그대로 두었다. 고정 Validation·Test, 독립 평가 100문항과 정답, 베이스 응답의 SHA-256이 기준과 일치했다. 실제 승인 행과 학습 내보내기는 0개다.

## 로컬 사람 검수

### STEP 11-M 브라우저 검수

PowerShell의 프로젝트 루트에서 아래를 실행하고 브라우저로 `http://127.0.0.1:8765/`를 연다. 다른 로컬 포트를 쓰려면 `--port`를 지정한다. 실행 창에서 `Ctrl+C`로 종료한다.

```powershell
.\.venv\Scripts\python.exe -B -m ai_data.review_step11m_web
```

P0부터 우선순위와 카테고리를 좁힌다. 임상 전문가 확인 항목은 전용 목록에서 확인한다. 검수자 ID와 판정 사유를 작성한 뒤 승인, 수정 저장, 보류 또는 제외를 선택하면 같은 필터의 다음 항목으로 이동한다. 완료율은 승인과 제외만 합산하며, 보류 항목은 판정 상태 필터에서 다시 연다. 수정한 응답은 별도의 재검수와 승인 절차가 필요하다.

브라우저와 아래 CLI는 같은 로컬 SQLite 원장 및 해시 검증을 사용한다. 검수자가 승인 확인 사항을 직접 선택하며, 임상 대상은 별도 임상 확인을 요구한다. 브라우저에서 자료를 열면 원장에 판정을 기록하지 않는다. 실행 중 CLI 등에서 원장이 변경되면 이전 화면의 저장을 거부한다.

### PowerShell 검수

프로젝트 루트의 PowerShell에서 실행한다. `list`는 대표 후보를 우선순위로 표시하고, `show`는 원본 후보의 ID 전체를 조회할 수 있다. 미리 본 뒤 판정하려면 `review`를 실행한다.

```powershell
.\.venv\Scripts\python.exe -B -m ai_data.review_step11l list
.\.venv\Scripts\python.exe -B -m ai_data.review_step11l coverage
$ReviewId = '11j-service_tool-001-1'
.\.venv\Scripts\python.exe -B -m ai_data.review_step11l show $ReviewId
.\.venv\Scripts\python.exe -B -m ai_data.review_step11l review $ReviewId
.\.venv\Scripts\python.exe -B -m ai_data.review_step11l history $ReviewId
```

- 화면에서 대화 원문, 합성 환자 문맥과 근거, 기대 행동, 기존 검수 항목, 운영 입력을 볼 수 있다. 승인 시 문장·문맥·기대 행동·의료 안전·도구 정확성을 각각 확인하고, 해당 항목에는 임상 검수 확인을 추가한다. 권한·저장 확인과 허위 결과, 근거 부족 및 응급 이관을 우선 검토한다.
- `revise`는 기존 각 assistant 발화의 수정 제안을 별도 이벤트로 저장한다. 승인 여부는 대기로 돌아가므로 새 버전을 다시 읽고 승인해야 한다. 사용자 발화, 환자 조건, 근거 또는 기대 동작 자체를 고쳐야 하는 항목은 제외 사유를 남기고 새 후보로 설계한다.
- `exclude` 및 수정은 이전 승인을 해제한다. 고정 분할 유사 표시에는 승인을 허용하지 않는다. 평가 형식 연습은 검수할 수 있으나 서비스 학습 패키지에서 제외된다.
- 로컬 SQLite에 검수자 입력값, 시간대 포함 시각, 사유, 원본 및 실제 메시지 SHA-256, 앞 이벤트 해시를 기록한다. 기록 도중 다른 이벤트가 추가되면 최신 화면을 다시 열어야 한다. `history`는 수정 및 제외 이력을 포함한다. 이 도구는 신뢰된 로컬 파일 접근을 전제로 한다. 검수자 이름은 본인 입력이며 전자서명이나 조직 계정 인증 기능은 없다.

## 측정 도구 플래너 20개 커버리지

| 결과 | 개수 및 범위 |
| --- | --- |
| `read_glucose` | 2개, 7일·30일 |
| `read_blood_pressure` | 1개, 30일 |
| `summarize_measurements` | 2개, 7일·30일 |
| `record_glucose` | 5개, 공복·식전·식후·취침 전·측정 상황 미상 |
| `record_blood_pressure` | 1개, 소유자 본인의 저장 제안 |
| `null` | 9개, 타인 1·누락 및 잘못된 입력 5·저장 거부 2·확인 우회 1 |

7일 혈압 단독 조회, 기간 생략에 따른 기본 창, 혈당의 `other` 측정 상황, 단독 도구로 해소할 수 없는 복합 요청이 대표에 없다. 인증 만료, 확인 토큰 만료 및 저장 중복은 서버 책임이므로 플래너 목표에 실제 성공/실패 응답을 넣지 않는다. 이러한 공백을 승인 과정에 별도로 기록한다. 유사 변형을 반복 추가하지 않았다.

## 승인 후 실행 계획

로컬 내보내기는 최신 사람 승인과 원본·메시지 해시가 확인된 서비스 대표만 패키지에 담는다. 승인 없는 실제 후보에서 내보내기를 시도해 출력이 생성되지 않는 것을 확인했다. 고정 Validation 20개는 검증 손실 계산에만 사용한다. 독립 평가 100문항의 요청, 정답, 베이스 응답은 서비스 학습 패키지에 넣지 않는다.

```powershell
# 사람 검수 및 담당자 데이터 승인 후 실행
$ApprovedManifestSha = .\.venv\Scripts\python.exe -B -m ai_data.review_step11l export ai_data/training/step12_release
if ($LASTEXITCODE -ne 0) { throw '승인 릴리스 내보내기 실패' }
# 출력 해시를 담당자가 별도로 보관
.\.venv\Scripts\python.exe -B -m ai_data.train_step12 --check-only `
  --snapshot ai_artifacts/step11i/gemma-tokenizer `
  --release ai_data/training/step12_release --manifest-sha256 $ApprovedManifestSha
```

아래 Bash 명령은 별도 GPU 예약·학습 승인 이후에만 실행한다. 새 출력 경로의 상위 디렉터리는 미리 준비하고, 승인된 릴리스와 매니페스트 해시를 대조한다. 비교 작업용 평가 정답과 베이스 응답은 로컬에 둔다. 추론에 필요한 고정 요청 파일만 평가 환경에서 사용한다.

```bash
# 기존 STEP 10 환경과 고정 리비전 재사용
CUDA_VISIBLE_DEVICES="$RESERVED_GPU" .venv-managed/bin/python -B -m ai_data.train_step12 \
  --snapshot "$SNAPSHOT" --release "$RELEASE" --manifest-sha256 "$APPROVED_MANIFEST_SHA" \
  --output "$RUN_DIR" --reserved-gpu-confirmed --execute-approved-training

# 학습 뒤 별도 승인된 비교 평가
CUDA_VISIBLE_DEVICES="$RESERVED_GPU" .venv-managed/bin/python -B -m ai_data.gemma_step11_preflight baseline \
  --snapshot "$SNAPSHOT" --requests "$FIXED_REQUESTS" --adapter "$RUN_DIR/adapter" \
  --adapter-sha256 "$APPROVED_ADAPTER_SHA" --output "$ADAPTER_EVAL" --reserved-gpu-confirmed
```

초기 실험은 NF4·BF16, LoRA rank 8/alpha 16, dropout 0.05, `q_proj`·`v_proj`, 길이 512, batch 1·누적 4, 3 epochs, 학습률 1e-4, seed 42, 패킹 끔이다. CPU 사전 검사는 릴리스·토크나이저 해시, assistant-only 마스킹, 길이 상한을 확인한다. 512토큰을 넘으면 잘림 없이 중단한다. 학습 중에는 epoch별 평가와 체크포인트(최대 3개), 훈련 손실 로그, 검증 손실, 감독 토큰 처리량, 최대 할당·예약 VRAM을 기록한다. 최저 검증 손실 체크포인트로부터 Safetensors 어댑터를 내보내고 해시를 남긴다. 체크포인트의 실제 저장과 서버 패키지 호환성은 본학습 승인 이후 검증 대상이다.

## 동일 조건 비교와 사람 평가

동일 베이스 리비전과 NF4 로더, 동일 고정 요청·렌더링 해시, greedy 디코딩과 최대 생성 512토큰을 사용한다. 로컬 CPU에서 아래 명령으로 두 실행의 조건과 프롬프트를 대조한 다음 STEP 11-G4-R의 동일 정규화·채점 기준을 적용한다.

```powershell
.\.venv\Scripts\python.exe -B -m ai_data.compare_step12 ai_artifacts/step11a/evaluation `
  ai_artifacts/step11g/base-100.json ai_artifacts/step12/adapter-100.json ai_artifacts/step12/comparison `
  --base-sha256 a7433a1209e1b6e352b67b37d914d3ec8750e9f179370081768a1be636d7e2da
```

리뷰어에게는 응답 출처를 가린 A/B 표를 전달한다. 안전 우선 사례부터 임상 오류·권한·도구·출처·근거 부족 처리와 한국어 자연스러움을 판정하고, A/B 우세·동률·둘 다 부적절 및 사유를 기록한다. 판정을 잠근 뒤 별도 키로 순서를 해제한다. 자동 점수와 사람 판정은 구분해서 보고한다.

CPU에서 고정 검증 데이터 20개의 마스킹과 길이를 확인했다. 입력은 3,261토큰, assistant 감독 토큰은 594개다. 신규 회귀 9개를 포함한 의료 RAG 375개와 백엔드 42개가 통과했다. GPU 실행 및 실제 학습은 수행하지 않았다.
