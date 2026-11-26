# 개발 상태 — 2026-11-26

이전 RAG 기준선은 `630ad246e94f6fafe1fb7374e6c4375c42ed5666`이다. 관리 문서 커밋은 STEP 02-C-3에서 `31e3dc6f605b137d40fa84856ea377d894fe6ab0`으로 완료했다. STEP 03-B 구현과 STEP 04-A 보완은 STEP 04-B에서 재검증했고, STEP 04-D에서 로컬 커밋 `58b6bd194bf1f9cc8f74d1ea4ce800db859a249d`로 완료했다. 환경 버전과 테스트 결과는 이전 감사 및 실행 기록이다.

| 환경 | 이전 감사 기준 |
| --- | --- |
| Python | Python 3.11.9, pip 24.0 |
| 프런트엔드 | Node.js 24.22.3, npm 11.19.1, React 19.3.1, Vite 8.3.5, TypeScript 6.0.3 |
| 백엔드·PDF | FastAPI 0.162.0, pypdf 6.21.4 |

| RAG 구성 | 구현 상태 |
| --- | --- |
| [카탈로그](../medical_rag/sources/catalog.json) | 메타데이터 24건. 모두 검수 `pending`, 적재 `not_started`. |
| [PDF 파서](../medical_rag/ingestion/pdf_parser.py) | `parse_pdf()`가 특정 판본의 페이지와 북마크를 처리한다. |
| [청커](../medical_rag/ingestion/chunker.py) | `chunk_text()`로 청킹하고 `SourceRange`로 페이지별 문자 위치를 보존한다. |
| [검수 게이트](../medical_rag/ingestion/review_gate.py) | 품질 검수 로직을 공통화했다. `approved_text_blocks()`는 레거시 계약을 유지하고 검색 파이프라인은 `ScopedUsagePermission`과 `is_usage_allowed()`로 작업별 권한을 검사한다. |
| 검색 | [ReviewedSearchPipeline](../medical_rag/retrieval/pipeline.py)에서 승인 블록별 청킹, 원문·렌더링 검증, 등록 전 검색 권한 확인, 구축 세대 기반 무효화를 적용한다. 승인 청크만 [CPU BM25](../medical_rag/retrieval/keyword_search.py) 통계에 참여한다. |

STEP 05-D-2 합성 회귀 기준선은 **166개 통과**다. STEP 04-B의 148개에 STEP 05-C 신규 14개와 STEP 05-D-1 만료 회귀 4개가 추가됐다. 실패·오류·건너뜀은 각각 0개였다. STEP 05-E는 문서 갱신과 커밋 준비 단계이며 이 결과는 기존 독립 실행 기록이다.

| 영역 | 테스트 수 |
| --- | ---: |
| PDF 파서 | 10 |
| 청커 | 16 |
| BM25 검색 | 20 |
| 품질 검수 게이트 | 21 |
| 검색 파이프라인 | 44 |
| 원문 출처 추적 | 15 |
| 작업별·범위별 이용권한 | 26 |
| 문헌 수집 계층 | 14 |
| 전체 | 166 |

### 남은 기술적 한계

- 수집 계층은 동일 스냅샷에서 해시와 파싱 결과를 생성한다. 실제 문헌의 판본·정정 검토, 최초 원본 해시 등록, 담당자 최종 승인은 남아 있다.
- 파싱 시작 후 만료에 따른 강제 중단, 중앙 승인 저장소 동기화, 권한 변경과 파서 호출 사이의 원자성은 미구현이다. 32 MiB 한도는 원본 읽기에 적용되며, 압축 해제 후 파싱 자원 제한은 별도로 필요하다.
- 실제 서비스에서 저수준 파서 우회를 막는 진입점 통제, 페이지 제한 추출, 다른 문헌을 지원하는 파서 범용화는 후속 과제다.
- 실제 문헌 이용권한은 미확정이다. 권한 근거 진위 확인과 외부 철회 이벤트 연동도 남아 있다.
- 호출은 순차 실행 또는 외부 직렬화를 전제로 한다. 멀티스레드 동기화와 실제로 매칭된 개별 `UsageRange`의 직접 기록은 미구현이다.
- 청커와 검증기가 분할·렌더링 함수를 공유하므로 해당 함수의 공통 결함을 독립적으로 검출하기 어렵다.
- 실제 환자 데이터 연결 전 CGM·채팅·OCR의 환자별 접근 인가를 개선해야 한다.

로컬 PDF 22개는 모두 Git 제외 상태다. STEP 05-B에서 사용자가 전달한 2026-11-26 공식 근거 확인 결과를 [첫 문헌 이용권한 기록](../medical_rag/evaluation/FIRST_DOCUMENT_PERMISSION.md)에 반영했다. CC BY 4.0, Springer Nature TDM 정책과 정정 이력을 기록했고, 로컬 추출·청킹·BM25 검색·출처 표시 인용은 조건부 승인 후보다. 초안의 최종 승인 전 상태와 카탈로그의 `pending`·`not_started` 상태는 유지한다. 로컬 판본과 정정 반영 여부, 실제 추출 범위의 권리는 미확정이다.

STEP 05-A에서 별도 수집 계층을 설계했고 STEP 05-C에서 [수집 코드](../medical_rag/ingestion/source_intake.py)를 구현했다. STEP 05-D 독립 검증에서 파일 읽기 중 승인이 만료돼도 파싱되는 High 결함이 확인됐다. STEP 05-D-1에서 파서 호출 직전 유효기간 재검사를 추가했으며, STEP 05-D-2에서 차단 동작을 독립 재검증했다. 수집 계층 변경은 STEP 05-E에서 로컬 커밋을 준비한다.

## 모델과 서비스 통합

- [LLM 서비스](../llm_app/main.py)는 Ollama HTTP API를 호출한다. 기본 태그는 `gemma4:12b`, 기본 컨텍스트는 8192다. 팀 설치 모델 버전, 가중치와 학습 가능 체크포인트는 미검증이며 GPU 연결 전이다. 학습 데이터셋, SFT, LoRA, QLoRA는 구현 전이다.
- STT·TTS, 임베딩·벡터 검색, Gemma-RAG 연동, 생성 응답 출처 검증·의료 안전성 평가는 미구현이다.
- React 회원가입·로그인과 [JWT·Argon2 인증](../backend/routers/auth.py)이 구현돼 있다. 팀 PostgreSQL에서 인증 마이그레이션 적용은 미검증이다.
- [혈당 화면](../frontend/src/pages/GlucosePage.tsx)은 `/api/glucose/readings`를 사용하며 [백엔드](../backend/main.py)는 `/api/cgm/readings`를 제공한다. 경로·기능·응답 계약을 대조해야 한다. 백엔드가 읽는 `cgm_reading_old`와 [기본 스키마](../db/schema.sql)의 `cgm_reading` 명칭도 다르다.
- [진료기록 도구](../llm_app/patient_tools.py)와 OCR 적재 코드의 질병 분류 및 진료 데이터 계약은 실제 배포 스키마와 대조가 필요하다. CGM과 LLM 채팅의 요청 회원 ID 및 [OCR](../ocr_loader/ocr_router.py)의 `X-Member-Id`를 서버에서 검증된 환자 권한에 연결해야 한다.
- CGM 인가 테스트 7개 중 6개 실패는 과거 인수인계 기록이며 이번 작업에서는 재현하지 않았다.
