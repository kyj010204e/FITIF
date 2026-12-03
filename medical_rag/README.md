# FITIF 의료 지식 RAG

중년층과 노년층 제2형 당뇨병 환자의 건강관리를 지원하기 위해 검수된 의료 지식을 검색하는 독립 모듈이다. 운동과 식이 관련 근거를 제공할 지식 기반을 구축하며, 원문 품질 검수와 문헌 이용권한 검증은 별도로 관리한다. 현재 기준선은 검색까지이며, Gemma 연동은 후속 작업이다. 진단과 처방은 의료진의 판단 영역이다.

## 개발 환경과 설치

- Python 3.11 이상을 요구한다. 권한 모델은 `enum.StrEnum`을, PDF 테스트는 `unittest.TestCase.enterClassContext()`를 사용한다. 두 API는 Python 3.11에 추가되었다.
- 기준선은 Python 3.11.9와 `pypdf==6.21.4`에서 검증했다. [requirements.txt](requirements.txt)의 Python 버전 주석에는 버전을 강제하는 기능이 없으며, 다른 상위 버전 조합의 실행은 미검증이다.
- 외부 필수 패키지는 PDF 처리용 `pypdf`이며, `unittest`는 표준 라이브러리다. 기준선 테스트는 GPU, CUDA, Gemma, DB 없이 실행한다.

Windows PowerShell에서 저장소 루트를 기준으로 실행한다. 가상환경이 없는 신규 개발 환경에서만 다음 명령으로 생성한다.

```powershell
py -3.11 -m venv .venv
```

기존 또는 새 가상환경에 의료 RAG 의존성을 설치한다.

```powershell
.venv\Scripts\python.exe -m pip install -r medical_rag\requirements.txt
```

## 테스트

전체 합성 데이터 회귀 테스트를 실행한다.

```powershell
.venv\Scripts\python.exe -B -m unittest discover -s medical_rag/tests -p "test_*.py" -v
```

작업별·범위별 이용권한 테스트만 실행하려면 다음 명령을 사용한다.

```powershell
.venv\Scripts\python.exe -B -m unittest discover -s medical_rag/tests -p "test_scoped_usage_permission.py" -v
```

STEP 05-D-2 독립 재검증에서 STEP 04-B 기준선 148개, STEP 05-C 신규 14개, STEP 05-D-1 만료 회귀 4개를 합한 **166개가 모두 통과**했다. 실패·오류·건너뜀은 각각 0개였다. 테스트에는 합성 문자열과 자동 정리되는 임시 합성 PDF를 사용한다.

## 검색과 답변의 경계

- 문헌 검색은 일반 의료 지식을 다룬다. 입력은 비식별 질문과 문헌 검색 조건으로 제한한다. 회원 ID, 인증 토큰, 개인 혈당·처방 이력은 검색 입력에 포함하지 않는다.
- 환자별 혈당·처방은 인증·인가가 적용된 별도 경로에서 처리한다. RAG 모듈에는 환자 DB 연결이나 환자 API 자격증명을 부여하지 않는다.
- 문헌 ID, 버전, 페이지·절 등 근거 위치를 검색 결과에 포함한다. 답변 단계에서는 반환된 근거만 인용하고 출처와 근거 위치를 사용자에게 표시한다.
- 근거가 부족하거나 서로 충돌하면 그 한계를 표시하고 답변 범위를 제한한다. 검색 결과가 없으면 검증 가능한 근거를 찾지 못했다는 상태를 반환한다.

## 구성

| 경로 | 역할 |
| --- | --- |
| [configs](configs/README.md) | 수집·인덱스·검색 설정과 버전 관리 |
| [sources](sources/README.md) | 문헌 출처, 승인과 라이선스 기록 |
| [ingestion](ingestion/README.md) | PDF 텍스트와 위치를 추출하고 검수된 범위를 청킹 |
| [retrieval](retrieval/README.md) | 검색 및 근거 반환 계약 |
| [evaluation](evaluation/README.md) | 검색과 답변의 품질·안전성 평가 |
| [tests](tests/README.md) | 합성 자료 기반의 회귀 테스트 |

## 현재 구현 상태

| 기능 | 구현 범위 |
| --- | --- |
| 문헌 카탈로그 | [카탈로그](sources/catalog.json)에 PDF 23건과 웹 자료 3건의 메타데이터 등록. [문헌 프로필](ingestion/document_profiles.py)에서 문헌·판본 ID와 작업별 검토 상태 검증 |
| PDF 수집·파싱과 출처 추적 | [수집 계층](ingestion/source_intake.py)은 추출 승인과 원본 바이트를 확인한다. [PDF 파서](ingestion/pdf_parser.py)는 특정 판본의 페이지·북마크 구조를 처리한다. [청커](ingestion/chunker.py)는 검수 범위의 PDF 페이지별 문자 오프셋을 보존한다. |
| 범용 수집 | `intake_profile_pdf()`는 등록된 프로필과 별도 승인을 검사하고 전체 또는 승인 페이지를 동일 해시 스냅샷에서 처리한다. 실제 파서 등록은 ADA/EASD 1건이며 DOI·ISBN 경로는 합성 검증을 마쳤다. [수집 계약](ingestion/README.md) · [WHO 등록 준비](sources/README.md#who-파서-프로필-등록-준비) |
| 검수 | [검수 게이트](ingestion/review_gate.py)는 품질 검수 로직을 공유한다. 독립 API `approved_text_blocks()`는 기존 `UsagePermission` 계약을 유지한다. |
| 권한과 검색 | [ReviewedSearchPipeline](retrieval/pipeline.py)은 `ScopedUsagePermission`과 `is_usage_allowed()`를 적용해 허용된 범위만 [로컬 BM25](retrieval/keyword_search.py)에 등록한다. 레거시 권한만 전달하면 인덱스를 생성하지 않는다. |

### 로컬 문헌 수집

```python
def intake_pdf(
    path: str | Path, *, approval: ExtractionApproval | None = None,
    max_bytes: int = MAX_SOURCE_BYTES,
) -> IntakeResult:
```

- `ExtractionApproval`의 필수 필드는 `document_id`, `doi`, `version`, `source_url`, `evidence_reference`, `approved_by`, `approved_at`, `expires_at`, `source_file_sha256`이다. 기본값은 `approved=False`, `revoked=False`, `allowed_operations=frozenset()`, `extraction_scope=None`이다.
- 지정 문헌·판본·출처 및 승인 근거를 대조하고, 정확히 `approved=True`와 `revoked=False`인 기록만 허용한다. 시간대가 있는 승인·만료 시각에 `approved_at <= now < expires_at`을 적용하며, 명시적 `EXTRACT_LOCAL`과 `ExtractionScope.FULL_DOCUMENT` 권한 및 승인 원본 SHA-256을 요구한다.
- 최초 검사 후 원본을 한 번 열고 최대 32 MiB까지 허용한다. 읽기 요청은 지정 한도에 1바이트를 더해 초과를 감지한다. 불변 `bytes`에서 SHA-256을 독립 계산해 승인 해시와 대조하고, 파서 호출 직전에 새 UTC 시각으로 승인을 재검사한 뒤 동일 바이트를 스트림으로 파싱한다.
- `IntakeResult`는 `parsed`, `source_file_sha256`, `document_id`, `doi`, `version`, `source_url`, `extraction_evidence_reference`를 담는다. 원본 바이트는 결과에 보관하지 않는다. 필드를 직접 채운 객체에는 신뢰된 수집 과정의 보증이 없다.
- `parse_pdf()`는 저수준 호환 API다. 운영 문헌 처리에는 권한을 확인하는 `intake_pdf()`를 사용한다. 서비스 진입점에서 이 경로를 강제하는 작업은 남아 있다.

### 검색 인덱스 구축

```python
def rebuild(
    self,
    parsed: ParsedPdf,
    reviews: Iterable[TextReview],
    *,
    version: str,
    permission: ScopedUsagePermission | None = None,
    source_file_sha256: str | None = None,
) -> None:
```

- 신뢰된 수집 결과의 `parsed`, `version`, 독립 계산한 `source_file_sha256`을 `ReviewedSearchPipeline.rebuild()`에 전달한다. 품질 검수 기록과 추출 후의 `ScopedUsagePermission`은 별도로 제공한다. 파이프라인은 전달받은 파일 해시와 권한 기록을 비교한다.
- 추출·청킹·검색 권한은 각각 독립적으로 확인한다. 검수 블록 전체의 `CHUNK_LOCAL` 권한을 확인한 뒤 블록별로 청킹한다. 하위 범위를 요청해도 이를 포함하는 단일 승인 구간의 전체 원문을 해시해 대조한다.
- 청크의 복사 텍스트와 오프셋을 원문에 대조하고 청커의 분할·렌더링 규칙으로 텍스트와 매핑을 재구성한다. 모든 원문 범위에 `SEARCH_BM25_LOCAL`이 확인된 청크만 등록한다. 제외된 청크는 문서 수·빈도·평균 길이 등 검색 통계에 참여하지 않는다.
- 구축 시작 시 기존 스냅샷을 비우고, 무효화 또는 새 구축으로 세대가 바뀌면 이전 구축 결과의 게시를 막는다. 권한 변경을 확인한 호출자는 `invalidate()` 후 최신 기록으로 재구축한다. 호출은 순차 실행 또는 외부 직렬화를 전제로 한다.

### 첫 실제 문헌 실증

ADA/EASD 2026 합의문 Diabetologia 판본의 PDF 57쪽을 승인된 수집 경로에서 로컬 추출했다. 물리 10쪽 `[378, 912)`의 승인된 534자는 문자 변경 없이 청크 1개로 등록됐다. 파일·페이지·범위 SHA-256이 기존 기록과 일치했고, 검색 결과의 페이지·문자 오프셋 및 `ChunkApproval`을 확인했다. 출처 표시 인용 권한은 독립적으로 검증했다. [이용권한 기록](evaluation/FIRST_DOCUMENT_PERMISSION.md) · [품질 검수 기록](evaluation/FIRST_DOCUMENT_REVIEW.md)

영어 질의 `Mediterranean`, `kidney`는 각각 1건을 반환했다. 인접 미승인 문단의 `ketogenic`, 무관 질의 `spaceship`, 한국어 질의 `지중해 식단`은 각각 0건이었다. 현재 BM25는 토큰 일치에 의존하므로 한국어 질의와 영어 원문을 의미로 연결하지 못한다. STEP 05-F-9에서 회귀 테스트 166개가 통과했다. 순위 품질과 다문헌 검색은 STEP 06에서 평가한다. [로드맵](../docs/ROADMAP.md#step-06-검색-품질-평가-순서)

실제 의료 문헌 임베딩, Gemma-RAG 연결, 생성 응답의 출처 검증, 의료 안전성 평가는 후속 범위다.

## 기존 LLM 연동 후보

로컬 한영 용어 확장은 `KoreanMedicalSearch(ReviewedCorpus()).search(query)`에서 사용한다. 먼저 검수·권한이 확인된 문헌으로 코퍼스를 구축한다. `expand_korean_query()`의 `QueryPlan`은 원래 질의와 영어 확장 용어를 분리하고, BM25에는 두 값을 합친 질의를 전달한다. [승인 범위 검색 검증](evaluation/STEP_07_G_APPROVAL_PREP.md)

`HybridMedicalSearch(corpus, offline_embedder, minimum_similarity=...)`는 `ContextSearchBackend`와 같은 응답 계약을 사용한다. 검수된 코퍼스를 구축한 뒤 `rebuild_vectors()`로 CPU 인메모리 벡터 인덱스를 생성하고 `search(query, top_k=5)`로 검색한다. 의미 검색에는 원래 질의를, BM25에는 한영 확장 질의를 전달한다. 정확 코사인 검색과 BM25 후보 순위를 기본 상수 60인 RRF로 결합한다.

벡터 후보는 모든 청크 원문 범위에 `EMBED` 권한이 별도로 검증된 경우에 한한다. 검색 시 권한 만료·철회, 코퍼스 교체 및 필수 연관 근거를 대조해 벡터 후보를 제거한다. `ContextualSearchHit`에 문헌·판본·페이지·오프셋과 의료적 적용 조건·연관 근거를 보존한다. 코퍼스 재구축 후 벡터를 사용하려면 `rebuild_vectors()`를 다시 호출한다. 인용 권한은 별도로 확인한다.


1. [`llm_app/main.py`의 `chat()`](../llm_app/main.py#L495)에서 일반 문헌 질문을 분기해, 답변 생성 전에 근거를 검색한다. 근거가 부족한 경우의 처리를 서버에서 결정할 수 있어 초기 연동 후보로 적합하다.
2. 도구 호출로 연동할 경우 같은 파일의 `TOOLS`와 [`run_tool()`](../llm_app/main.py#L270)에서 별도 문헌 검색 도구를 검토한다. 현재 디스패처는 환자 도구에 회원 ID를 넘기므로 문헌 도구에는 독립적인 입력 계약을 사용한다. 최종 답변 전에 `tool` 메시지로 근거를 전달할 수 있다.
3. 프런트엔드에 근거를 표시하려면 같은 파일의 [`ChatResponse`](../llm_app/main.py#L243)에 문헌 ID·버전·원문 위치를 담는 응답 필드를 팀과 합의한다. 기존 `glucose_api.py` 및 `patient_tools.py`는 환자별 조회 경로로 구분하고, 연동 전에 해당 경로의 접근 통제를 검토한다.

## 구현 단계의 도구 후보

- PDF의 텍스트·메타데이터 추출에는 `pypdf`를 사용한다. [공식 문서](https://pypdf.readthedocs.io/en/stable/)
- 벡터 인덱스는 Python 표준 라이브러리를 사용하며 전체 후보를 정확 비교한다. `LocalEmbedder`는 고정 차원의 `embed_query()`와 `embed_passage()`를 제공하는 오프라인 어댑터 계약이다. [E5 어댑터](retrieval/e5_embedder.py)는 승인된 로컬 스냅샷의 Safetensors 가중치만 불러오고 CPU에서 실행한다.

| 다국어 모델 | 라이선스 | 벡터 차원 / 입력 한도 | 단일 가중치 파일 | FITIF 적용 판단 및 근거 |
| --- | --- | --- | --- | --- |
| multilingual-e5-small | MIT | 384 / 512 토큰 | 약 471 MB | CPU 첫 기준선 후보. 질의와 문서 각각에 `query: `, `passage: ` 접두사를 적용한다. [모델 카드](https://huggingface.co/intfloat/multilingual-e5-small) · [파일 목록](https://huggingface.co/intfloat/multilingual-e5-small/tree/main) |
| multilingual-e5-base | MIT | 768 / 512 토큰 | 약 1.11 GB | 같은 E5 입력 계약으로 CPU 메모리 여유가 있거나 GPU가 확보되면 검색 품질을 비교한다. [모델 카드](https://huggingface.co/intfloat/multilingual-e5-base) · [파일 목록](https://huggingface.co/intfloat/multilingual-e5-base/tree/main) |
| BGE-M3 | MIT | 1,024 / 8,192 토큰 | 약 2.27 GB | 긴 입력과 dense·sparse·multi-vector 비교 후보. 현재 인터페이스에는 dense 벡터를 연결할 수 있다. GPU 확보 후 긴 입력과 배치를 평가한다. [모델 카드](https://huggingface.co/BAAI/bge-m3) · [파일 목록](https://huggingface.co/BAAI/bge-m3/tree/main) |

가중치 파일 크기는 디스크 기준이다. CPU 최대 RAM, 쿼리 지연, 문헌 토큰 잘림, 한국어·영어 검색 품질은 모델과 실행 환경을 확정한 뒤 실측한다. 모델 및 문헌 이용권한은 별도로 확인한다. STEP 08-A는 대체 임베더와 합성 데이터로 한영 검색 경로 및 권한 통제를 확인했으며 의료 RAG 회귀 테스트 241개가 통과했다.

### STEP 08-B 합성 검색 평가

모델 후보를 `intfloat/multilingual-e5-small`로 선정하고 승인 요청용 리비전을 `614241f622f53c4eeff9890bdc4f31cfecc418b3`로 고정했다. 필요한 Safetensors·토크나이저·설정 파일은 표시 용량 기준 약 0.49 GB다. CPU PyTorch·Transformers·Safetensors 및 전이 의존성 공간은 별도이며, 가중치 용량만으로 최대 RAM을 예측할 수 없다. 승인 후 해당 리비전의 파일과 체크섬을 확인한 스냅샷을 Git 제외 경로의 별도 폴더에 배치한다. 어댑터는 파일의 존재를 확인하며 리비전의 진위는 설치 시 확인한다. [고정 리비전 파일 목록](https://huggingface.co/intfloat/multilingual-e5-small/tree/614241f622f53c4eeff9890bdc4f31cfecc418b3) · [PyTorch CPU 설치 안내](https://pytorch.org/get-started/locally/)

`E5SmallEmbedder`는 질의·문서 접두어, 어텐션 마스크 기반 평균 풀링, L2 정규화와 문서 배치 인코딩을 지원한다. 512토큰에는 접두어와 특수 토큰도 포함된다. 검색 경로에서 한도를 넘는 입력은 거부한다. 배치 API에서 잘림을 명시적으로 허용하면 원래 토큰 수와 잘림 여부를 함께 반환한다.

[평가 도구](evaluation/search_benchmark.py)는 앱 사용 안내 합성 문서 24개와 한영 질의 56개를 사용한다. 질의 중 무관 질의는 8개다. 전체·언어별 Recall@K, MRR, nDCG@K와 무관 질의의 오검색률을 보고한다. MRR은 반환 가능한 전체 순위를 대상으로 한다. 모델 로딩·벡터 구축 시간, 질의 p50·p95 지연, 모델 라이브러리까지 포함한 프로세스 최대 RSS를 기록한다.

```powershell
.\.venv\Scripts\python.exe -B -m medical_rag.evaluation.search_benchmark --k 5
```

모델 다운로드·실행 및 CPU 의존성 설치 승인 후 같은 명령에 `--model-dir <승인된-로컬-스냅샷>`을 지정하면 세 검색 방식을 비교한다. 기본 코사인 하한 0.8은 평가 시작값이다. 합성 질의의 오검색과 누락을 비교해 조정한다.

BM25 기준선은 Recall@5 0.396, MRR 0.666, nDCG@5 0.434이며 무관 질의 8개 중 5개에서 결과를 반환했다. STEP 08-B에서 합성·회귀 테스트 249개가 통과했다.

### STEP 08-C 실제 모델 평가 재현

승인된 로컬 스냅샷과 CPU 패키지를 설치한 상태에서 다음 명령을 사용한다. 오프라인 통합 테스트는 `FITIF_APPROVED_E5_TEST_DIR`로 명시적으로 실행하며, 기본 회귀 테스트에서는 모델 파일이 필요하지 않다. 벤치마크는 Recall@1·3·5, MRR, nDCG@5와 전체·언어별 무관 질의 반환 비율을 출력한다. 각 관련 질의에는 정답 2개가 있어 Recall@1의 상한은 0.5다.

```powershell
$model = 'ai_artifacts/models/multilingual-e5-small/614241f622f53c4eeff9890bdc4f31cfecc418b3'
$env:HF_HOME = Join-Path (Get-Location) 'ai_artifacts/cache/huggingface'
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
$env:HF_HUB_DISABLE_TELEMETRY = '1'
$env:FITIF_APPROVED_E5_TEST_DIR = $model
.\.venv\Scripts\python.exe -B -m medical_rag.evaluation.search_benchmark --model-dir $model --cpu-threads 4 --batch-size 8 --k 5
.\.venv\Scripts\python.exe -B -m unittest discover -s medical_rag/tests -p 'test_*.py'
```

합성 평가에서 Recall@5는 BM25 0.396, E5 0.750, RRF 0.750이었다. 무관 질의 반환은 각각 5/8, 5/8, 7/8이었다. 오프라인 통합 테스트를 포함해 250개가 통과했다. 언어별 점수·자원 사용량·가중치 탐색은 [STEP 08-C 결과](evaluation/STEP_08_C_RESULTS.md)에 기록했다.

### STEP 08-D 독립 검증 및 생성용 검색 응답

E5-small을 유지했다. 고정 정책은 코사인 하한 0.82, 동등 가중치 RRF, BM25 단독 후보 차단이다. 가상 한영 검증에서 정답이 없는 12건 중 6건에 후보를 반환했으며, 모두 적용 문맥이 다른 근거였다. 검색 점수만 사용하는 서비스 적용은 보류한다. [독립 평가 및 커밋 후보](evaluation/STEP_08_D_RESULTS.md)

`search_for_generation(clauses, policy=INITIAL_E5_POLICY, is_applicable=...)`은 호출자가 분리한 질문 절과 적용 가능성 판정을 받는다. 어느 한 절이라도 유효하고 적용 가능한 근거가 없으면 `insufficient_evidence`와 빈 `hits`를 반환한다. Gemma 연동 시 이 상태에서는 후보 문헌을 프롬프트에 넣지 않는다. 독립 평가 재현에는 위 환경에서 `python -B -m medical_rag.evaluation.evidence_benchmark validate --model-dir <승인된-로컬-스냅샷>`을 사용한다. 실제 E5 검증을 포함한 257개 회귀 테스트가 통과했다.

### STEP 08-E 의료 근거 적용 가능성

`search_for_patient(questions, patient, policy=INITIAL_E5_POLICY)`는 각 질문 절의 목적과 명시적인 `PatientContext`를 받는다. 검수된 `MedicalContext.applicability`의 조건과 후보·필수 연관 근거를 대조해 `applicable`, `incompatible`, `unknown`을 구분한다. 필수 입력이 누락돼 근거를 반환할 수 없으면 `insufficient_evidence`, 빈 `hits`, 필요한 필드 코드를 돌려준다. 미확인 조건이나 자유 서술만 있는 근거는 적용 가능성을 확정할 수 없다. 기존 RRF 설정에서 문맥 불일치 회귀 6건을 모두 차단했고 총 264개 테스트가 통과했다. [실측과 커밋 대상](evaluation/STEP_08_E_RESULTS.md)

## 문헌 및 데이터 보호

루트 [Git 제외 규칙](../.gitignore)은 다음 경로를 보호한다.

- 문헌 원본과 파생 파일은 `medical_rag/sources/raw/`, `medical_rag/ingestion/extracted/`, `medical_rag/ingestion/chunks/`, `medical_rag/ingestion/cache/`에 둔다.
- 임베딩과 인덱스는 `medical_rag/embeddings/`, `medical_rag/indexes/`에 둔다.
- 비공개 데이터, 학습 데이터, 모델 및 학습 산출물은 각각 `ai_data/private/`, `ai_data/training/`, `ai_artifacts/`에 둔다.

카탈로그는 원본 PDF와 분리된 메타데이터 목록이다. 메타데이터 등록 후에도 본문 이용에는 별도 권한 검증이 필요하다. 승인된 저장소를 사용하고 커밋에는 코드, 설정 예시, 허용된 메타데이터만 포함한다. Git 제외 규칙은 개인정보 및 저작권 보호를 돕는 보조 장치이며, 이용권한 확인과 접근 통제는 별도의 절차로 관리한다.
