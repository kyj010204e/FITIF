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

임베딩·벡터 검색, Gemma-RAG 연결, 생성 응답의 출처 검증, 의료 안전성 평가는 후속 범위다.

## 기존 LLM 연동 후보

로컬 한영 용어 확장은 `KoreanMedicalSearch(ReviewedCorpus()).search(query)`에서 사용한다. 먼저 검수·권한이 확인된 문헌으로 코퍼스를 구축한다. `expand_korean_query()`의 `QueryPlan`은 원래 질의와 영어 확장 용어를 분리하고, BM25에는 두 값을 합친 질의를 전달한다. [승인 범위 검색 검증](evaluation/STEP_07_G_APPROVAL_PREP.md)

후속 다국어·하이브리드 검색은 `ContextSearchBackend`의 검색 응답 계약을 사용한다. 의미 검색에는 원래 질의, BM25에는 확장 질의를 사용하도록 설계한다. 임베딩 대상은 별도 작업 권한을 검증한 코퍼스에 한정하고, 두 랭킹의 결과는 동일 승인 식별자로 결합한 뒤 문헌 철회와 필수 연관 근거를 다시 대조한다. 적용 조건과 연관 근거는 `ContextualSearchHit`에 보존한다.


1. [`llm_app/main.py`의 `chat()`](../llm_app/main.py#L495)에서 일반 문헌 질문을 분기해, 답변 생성 전에 근거를 검색한다. 근거가 부족한 경우의 처리를 서버에서 결정할 수 있어 초기 연동 후보로 적합하다.
2. 도구 호출로 연동할 경우 같은 파일의 `TOOLS`와 [`run_tool()`](../llm_app/main.py#L270)에서 별도 문헌 검색 도구를 검토한다. 현재 디스패처는 환자 도구에 회원 ID를 넘기므로 문헌 도구에는 독립적인 입력 계약을 사용한다. 최종 답변 전에 `tool` 메시지로 근거를 전달할 수 있다.
3. 프런트엔드에 근거를 표시하려면 같은 파일의 [`ChatResponse`](../llm_app/main.py#L243)에 문헌 ID·버전·원문 위치를 담는 응답 필드를 팀과 합의한다. 기존 `glucose_api.py` 및 `patient_tools.py`는 환자별 조회 경로로 구분하고, 연동 전에 해당 경로의 접근 통제를 검토한다.

## 구현 단계의 도구 후보

- PDF의 텍스트·메타데이터 추출에는 `pypdf`를 사용한다. [공식 문서](https://pypdf.readthedocs.io/en/stable/)
- 벡터 방식을 채택하면 `sentence-transformers`(임베딩)와 `faiss-cpu`(인덱스)를 후보로 비교한다. Python·Windows 호환성, 모델 사용 조건 및 팀 배포 환경을 검증한 뒤 확정한다. [Sentence Transformers 문서](https://sbert.net/) · [Faiss 문서](https://faiss.ai/)

## 문헌 및 데이터 보호

루트 [Git 제외 규칙](../.gitignore)은 다음 경로를 보호한다.

- 문헌 원본과 파생 파일은 `medical_rag/sources/raw/`, `medical_rag/ingestion/extracted/`, `medical_rag/ingestion/chunks/`, `medical_rag/ingestion/cache/`에 둔다.
- 임베딩과 인덱스는 `medical_rag/embeddings/`, `medical_rag/indexes/`에 둔다.
- 비공개 데이터, 학습 데이터, 모델 및 학습 산출물은 각각 `ai_data/private/`, `ai_data/training/`, `ai_artifacts/`에 둔다.

카탈로그는 원본 PDF와 분리된 메타데이터 목록이다. 메타데이터 등록 후에도 본문 이용에는 별도 권한 검증이 필요하다. 승인된 저장소를 사용하고 커밋에는 코드, 설정 예시, 허용된 메타데이터만 포함한다. Git 제외 규칙은 개인정보 및 저작권 보호를 돕는 보조 장치이며, 이용권한 확인과 접근 통제는 별도의 절차로 관리한다.
