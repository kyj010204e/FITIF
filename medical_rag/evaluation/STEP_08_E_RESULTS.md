# STEP 08-E 의료 근거 적용 가능성 검증

## 구현 계약

`MedicalContext`의 기존 표시용 메타데이터를 유지하고, 검수자가 근거의 적용 범위를 빠짐없이 구조화했음을 확인하는 `ApplicabilityRules`를 추가했다. 규칙은 질의 목적, 연령 범위, 당뇨병 유형, 동반질환, 치료·복약, 금기, 연구 대상, 적용 제한을 비교한다. 자유 서술 메타데이터만으로는 적용 가능성을 확정할 수 없다. 코드가 없거나 확인되지 않은 값은 추정하지 않는다.

| 판정 | 의미 |
| --- | --- |
| `applicable` | 검수된 적용 범위에 질의 목적과 입력 사실이 모두 맞음 |
| `incompatible` | 확인된 질의 목적 또는 환자 조건이 근거의 적용 범위를 벗어남 |
| `unknown` | 정보가 빠졌거나 상충함. 규칙·근거 범위가 불명확한 경우도 포함 |

`search_for_patient()`는 호출자가 분리한 질문 절의 목적과 명시적인 환자 조건을 받는다. 후보와 필수 연관 근거가 모두 `applicable`이고 모든 질문 절에 유효한 근거가 있어야 반환한다. 필수 입력 누락으로 응답할 수 없으면 문헌이 없는 `insufficient_evidence`와 필요한 항목의 코드만 돌려준다. 출처, 페이지·오프셋, 이용권한·만료, 기존 의료 적용 조건을 유지한다. 실제 근거에 구조화 범위가 없으면 보수적으로 차단된다.

## 오프라인 실측

STEP 08-D의 고정 E5-small 정책(코사인 0.82, RRF 1:1, BM25 단독 후보 차단)을 유지했다. 기존 질의 6개는 앞 단계 오반환의 회귀 확인에만 사용했다. 기존 평가와 다른 가상 문헌 9개, 한영 질의 14개(정답 있음 8개, 적용 불가 또는 미확인 6개)로 별도 평가했다.

| 지표 | 적용 판정 전 | 적용 판정 후 |
| --- | ---: | ---: |
| 기존 문맥 불일치 재현 | 6/6 | 0/6 |
| 신규 Recall@5 | 0.500 | 0.500 |
| 신규 MRR / nDCG@5 | 0.938 / 0.585 | 1.000 / 0.613 |
| 신규 질의 단위 부적합 근거 반환 | 11/14 | 0/14 |
| 신규 부적합 후보 / 전체 반환 후보 | 19/27 | 0/8 |
| 판정 전 검색된 정상 근거 차단 | — | 0/8 |
| 신규 검색 평균 / P95 | 12.96 / 15.61 ms | 13.05 / 17.33 ms |

정상 근거 차단율의 분모는 적용 판정 전에 검색된 정상 근거다. 정답 16개 중 검색 단계가 찾은 8개로 계산했다. 테스트는 4 CPU 스레드에서 순차 실행했고 지연에는 질의 임베딩을 포함했다. 표본이 작아 지연 차이를 일반화하기 어렵다. 실제 환자 정보나 의료 원문은 처리하지 않았다.

기존 257개와 신규 7개를 합해 264개가 통과했다. 기존 오프라인 E5 테스트와 신규 6건 재현을 실행했으며, 연령 경계·금기 입력 누락·상충 조건·복합 질의·필수 연관 근거의 만료 경계도 확인했다.

### 재현

STEP 08-C의 오프라인 환경과 `$model` 변수를 사용한다.

```powershell
.\.venv\Scripts\python.exe -B -m medical_rag.evaluation.applicability_benchmark --model-dir $model
$env:FITIF_APPROVED_E5_TEST_DIR = $model
.\.venv\Scripts\python.exe -B -m unittest discover -s medical_rag/tests -p 'test_*.py'
```

## 남은 검증

현재 규칙은 검수자가 지정한 조건의 일치를 확인한다. 연구 결과의 임상적 타당성, 자유 서술에서의 조건·목적 추론, 서로 다른 문헌의 권고 충돌 해소는 지원하지 않는다. 출처별 규칙을 작성·검수하고, 신뢰된 질의 목적·환자 사실 입력, 상충 근거 처리 및 Gemma의 빈 근거 대응을 별도로 검증해야 한다. 실제 의료 문헌 범위별 `EMBED` 승인과 환자 데이터 접근 인가도 선행 조건이다.

## STEP 08 커밋 대상 및 사용자 실행 명령

기준 HEAD는 `d15f98c`이며 대상은 26개다. 아래 명령은 Windows PowerShell을 사용하는 담당자용이다. 승인 목록과 정확히 일치하는 경우에 커밋하고, 작업 전에 다른 파일이 스테이징되어 있으면 중단한다.

```powershell
Set-Location -LiteralPath 'C:\FITIF_Work'
$files = @(
    'docs/DECISIONS.md'
    'docs/DEVELOPMENT_STATUS.md'
    'docs/DEV_LOG.md'
    'docs/MEDICAL_SOURCE_PERMISSION_EMAIL_DRAFTS.md'
    'docs/NEXT_TASK.md'
    'docs/ROADMAP.md'
    'medical_rag/README.md'
    'medical_rag/evaluation/STEP_08_C_RESULTS.md'
    'medical_rag/evaluation/STEP_08_D_RESULTS.md'
    'medical_rag/evaluation/STEP_08_E_RESULTS.md'
    'medical_rag/evaluation/applicability_benchmark.py'
    'medical_rag/evaluation/evidence_benchmark.py'
    'medical_rag/evaluation/independent_search_data.py'
    'medical_rag/evaluation/search_benchmark.py'
    'medical_rag/evaluation/synthetic_search_data.py'
    'medical_rag/ingestion/medical_context.py'
    'medical_rag/retrieval/applicability.py'
    'medical_rag/retrieval/corpus.py'
    'medical_rag/retrieval/e5_embedder.py'
    'medical_rag/retrieval/embeddings.py'
    'medical_rag/retrieval/evidence_policy.py'
    'medical_rag/retrieval/hybrid_search.py'
    'medical_rag/retrieval/pipeline.py'
    'medical_rag/tests/test_applicability.py'
    'medical_rag/tests/test_e5_benchmark.py'
    'medical_rag/tests/test_hybrid_search.py'
)
if ((git branch --show-current) -ne 'feature/fitif-app-integration' -or
    (git rev-parse --short=7 HEAD) -ne 'd15f98c') { throw 'Unexpected branch or HEAD' }
git diff --cached --quiet
if ($LASTEXITCODE -ne 0) { throw 'Git index is not empty or could not be checked' }
git add -- @files
if ($LASTEXITCODE -ne 0) { throw 'Staging failed' }
$staged = @(git diff --cached --name-only)
if ($LASTEXITCODE -ne 0 -or $staged.Count -ne 26 -or (Compare-Object $files $staged)) {
    throw 'Staged files differ from the approved list'
}
git diff --cached --check
if ($LASTEXITCODE -ne 0) { throw 'Staged diff check failed' }
git diff --cached --stat
if ($LASTEXITCODE -ne 0) { throw 'Staged diff stat failed' }
git commit -m 'feat: add CPU hybrid retrieval and medical applicability gating'
if ($LASTEXITCODE -ne 0) { throw 'Commit failed' }
git log -1 --oneline
git status --short --branch
```

기존 미추적 CGM 테스트, AI 인수인계·경과 보고서, 원본 PDF, 모델 및 캐시는 목록에서 제외했다.
