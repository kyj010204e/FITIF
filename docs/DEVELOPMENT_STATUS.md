# 개발 상태 — 2026-11-26

코드 기준선은 `630ad246e94f6fafe1fb7374e6c4375c42ed5666`이다. 아래 버전과 테스트 결과는 이전 감사 및 실행 기록이다. 이번 문서 작업에서 버전 재측정이나 테스트 재실행은 수행하지 않았다.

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
| [검수 게이트](../medical_rag/ingestion/review_gate.py) | `approved_text_blocks()`는 레거시 `UsagePermission`을 사용한다. 신규 `ScopedUsagePermission`과 `is_usage_allowed()`는 독립 구현이며 기존 검색 파이프라인에 미연결이다. |
| 검색 | [CPU BM25](../medical_rag/retrieval/keyword_search.py)와 [ReviewedSearchPipeline](../medical_rag/retrieval/pipeline.py)이 구현돼 있다. |

합성 테스트 기준선은 PDF 파서 10개, 청커 16개, BM25 20개, 기존 검수 게이트 21개, 기존 검색 파이프라인 20개, 출처 추적 15개, 작업별·범위별 권한 26개다. 총 **128개 통과**였다.

로컬 PDF 22개는 모두 Git 제외 상태로 확인됐다. [첫 문헌 이용권한 기록](../medical_rag/evaluation/FIRST_DOCUMENT_PERMISSION.md)은 최종 승인 전 초안이며 실제 이용권한은 확정 전이다.

## 모델과 서비스 통합

- [LLM 서비스](../llm_app/main.py)는 Ollama HTTP API를 호출한다. 기본 태그는 `gemma4:12b`, 기본 컨텍스트는 8192다. 팀 설치 모델 버전, 가중치와 학습 가능 체크포인트는 미검증이며 GPU 연결 전이다. 학습 데이터셋, SFT, LoRA, QLoRA는 구현 전이다.
- STT·TTS, 임베딩·벡터 검색, Gemma-RAG 연동, 생성 응답 출처 검증·의료 안전성 평가는 미구현이다.
- React 회원가입·로그인과 [JWT·Argon2 인증](../backend/routers/auth.py)이 구현돼 있다. 팀 PostgreSQL에서 인증 마이그레이션 적용은 미검증이다.
- [혈당 화면](../frontend/src/pages/GlucosePage.tsx)은 `/api/glucose/readings`를 사용하며 [백엔드](../backend/main.py)는 `/api/cgm/readings`를 제공한다. 경로·기능·응답 계약을 대조해야 한다. 백엔드가 읽는 `cgm_reading_old`와 [기본 스키마](../db/schema.sql)의 `cgm_reading` 명칭도 다르다.
- [진료기록 도구](../llm_app/patient_tools.py)와 OCR 적재 코드의 질병 분류 및 진료 데이터 계약은 실제 배포 스키마와 대조가 필요하다. CGM과 LLM 채팅의 요청 회원 ID 및 [OCR](../ocr_loader/ocr_router.py)의 `X-Member-Id`를 서버에서 검증된 환자 권한에 연결해야 한다.
- CGM 인가 테스트 7개 중 6개 실패는 과거 인수인계 기록이며 이번 작업에서는 재현하지 않았다.
