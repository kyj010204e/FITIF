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

STEP 01 기준선은 기존 102개와 신규 권한 테스트 26개로 구성된다. 전체 128개가 통과했고 실패, 오류, 건너뜀은 각각 0개였다. 테스트는 합성 문자열과 자동 정리되는 임시 합성 PDF를 사용한다.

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
| 문헌 카탈로그 | [카탈로그](sources/catalog.json)에 24건의 서지·권한 상태 메타데이터 등록 |
| PDF 파싱과 출처 추적 | [PDF 파서](ingestion/pdf_parser.py)는 특정 판본의 페이지·북마크 구조를 처리한다. [청커](ingestion/chunker.py)는 검수 범위를 청킹하고 추적 가능한 PDF 페이지별 문자 오프셋을 보존한다. |
| 검수와 검색 | [검수 게이트](ingestion/review_gate.py)의 `approved_text_blocks()`와 [ReviewedSearchPipeline](retrieval/pipeline.py)은 레거시 `UsagePermission`을 사용한다. 검수된 텍스트를 청킹하고 [로컬 BM25 검색](retrieval/keyword_search.py)에 등록한다. |
| 세분화된 이용권한 | `ScopedUsagePermission`과 `is_usage_allowed()`는 작업·문헌 판본·원본 파일 해시·페이지·문자 범위를 검사한다. [회귀 테스트](tests/test_scoped_usage_permission.py)가 있으며 기존 검수 게이트와 검색 파이프라인에는 아직 연결되지 않았다. |

실제 의료 문헌의 이용권한 승인과 검색 품질 검증은 남아 있다. 임베딩·벡터 검색, Gemma-RAG 연결, 생성 응답의 출처 검증, 의료 안전성 평가도 후속 범위다.

## 기존 LLM 연동 후보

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
