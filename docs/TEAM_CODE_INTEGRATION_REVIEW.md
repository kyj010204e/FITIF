# FITIF 팀 코드 통합 검토

2026-11-27 KST 기준. `C:\FITIF_Work`의 `feature/fitif-app-integration` HEAD는 `154998f`다. `origin`에서 fetch한 결과 원격 `main`이 `63a2214 → d5d7bd1`로 갱신되고 STT 브랜치 `92bb86f`가 추가됐다. 로컬 `main`은 별도 worktree에 있으며 여전히 `63a2214`다. 검토 기준은 fetch 후 원격 ref다. 서버, DB, 모델, GPU와 데이터 처리 코드는 실행하지 않았다. [원격 저장소](https://github.com/kyj010204e/FITIF) · [원격 main 기준점](https://github.com/kyj010204e/FITIF/tree/d5d7bd14a51af916fe17accc8c999e14a6c820b9)

## 커밋과 파일 차이

- `HEAD...origin/main`의 고유 커밋 수는 로컬 13, 원격 2다. 공통 조상 `63a2214`에서 로컬은 114개 파일을 변경했다. React·인증·보안 테스트에서 시작해 검수 기반 수집과 STEP 08 다국어 의료 RAG까지 이어진다. STEP 09-A/B는 작업 트리의 변경·미추적 파일로 남아 있다.
- 원격 main의 두 커밋은 수동 혈당 쓰기·읽기 `ab90aa3`와 연구용 스키마 `d5d7bd1`이다. 원격 쪽 변경 5개는 `backend/database.py`, `backend/main.py`, `backend/routers/__init__.py`, `backend/routers/glucose.py`, `db/01_extend_team_project_schema.sql`이다. 양쪽에서 변경돼 내용이 다른 경로는 `backend/database.py`와 `backend/main.py`다.
- 아래의 로컬/원격은 각 브랜치와 HEAD의 고유 커밋 수이며, main 밖은 해당 원격 브랜치에만 있는 커밋 수다. 분기 이후 서로 다른 브랜치에 동일 패치가 들어갈 수 있다. 예를 들어 `cgm-analysis`의 `e12a4ae`는 `git cherry`에서 main의 패치와 동등했다.

| 원격 브랜치 | tip | 로컬/원격 | main 밖 | 주요 변경 |
| --- | --- | ---: | ---: | --- |
| main | d5d7bd1 | 13/2 | 0 | 수동 혈당·신장 연구 DDL |
| benchmarks/aihub107-stt | 92bb86f | 13/3 | 3 | STT 스크립트, 실측 문서, 데이터 제외 |
| dev | 0cab1de | 43/1 | 1 | React·인증 화면 |
| docs/project-documentation | 674a12d | 40/0 | 0 | 프로젝트 문서 |
| feat/ocr | d57010b | 43/1 | 1 | 독립 OCR 처리·편집·내보내기 |
| feature/auth-persistence | 2f13b8b | 43/2 | 2 | 리프레시 세션 DB·회전·프런트 복구 |
| feature/cgm-analysis | e12a4ae | 15/1 | 1 | main에 동등한 수동 혈당 패치 |
| feature/db-schema | fbdf3e2 | 38/0 | 0 | PostgreSQL 기반 스키마 |
| feature/drug-edi-validity | 872fd31 | 34/0 | 0 | 약품 코드·유효기간 |
| feature/drug-strength-unit | 0f26c78 | 24/1 | 1 | PostgreSQL 환자 조회 도구 버전 |
| feature/glucose-crud-dev | 84a0be9 | 43/2 | 2 | 인증과 혈당 CRUD |
| feature/glucose-visualization | 0b81ed7 | 43/4 | 4 | 혈당 그래프·기록·채팅·OCR·스트레스 UI |
| feature/health-data-api | b0b1ff7 | 16/0 | 0 | CGM 조회 |
| feature/ingest-mimic | 037209a | 34/0 | 0 | MIMIC-IV 데모 적재 |
| feature/ingest-shanghai | 60434ba | 38/0 | 0 | Shanghai 데이터 적재 |
| feature/llm-api-integration | 88f0fb9 | 14/0 | 0 | Gemma와 CGM 도구 |
| feature/llm-patient-tools | 3082746 | 18/0 | 0 | PostgreSQL 환자 기록 도구 |
| feature/member-auth | 2ae986e | 15/4 | 4 | 인증 백엔드, 문서 OCR·채팅·스트레스 |
| feature/ocr-disease-id | 68acae2 | 22/0 | 0 | OCR 결과 저장 및 질환 매핑 |
| feature/ocr-loader | 586b23f | 26/0 | 0 | OCR 로더·설치 안내 |
| feature/react-frontend | 45d7ef0 | 13/1 | 1 | React·개인정보 동의 화면 |
| feature/react-frontend-clean | fdc35b2 | 43/2 | 2 | 혈당 CRUD UI |
| feature/source-document | eba61eb | 30/0 | 0 | 원본 문서·OCR 텍스트 스키마 |

## 팀원별 구현

아래 이름은 Git 커밋 작성자 표기를 따른다. 비슷한 표기가 동일인인지와 운영 담당자는 이번 검토에서 확인하지 않았다.

| 작성자 표기 | 확인한 작업 | AI 개발에서 재사용할 부분 |
| --- | --- | --- |
| KimYeongjun | React 인증·혈당 그래프와 서비스 UI, JWT/세션 브랜치, 보호된 환자 라우트와 Gemma 프록시, STT 평가 | 그래프·문서 검토 UI, 인증된 채팅 경로, AI Hub 평가와 합성 STT 오류 케이스 설계 |
| kyj010204e | 독립 OCR 파이프라인, Gemma 도구 선택과 CGM API 연동 | OCR 품질 검사·편집, 로컬 추론 호출과 도구 응답 패턴 |
| jungjeeo0428 | PostgreSQL 스키마, 약품·문서·질환 매핑, MIMIC/Shanghai 적재, 환자 조회 도구 | 인가된 조회 계층에서 분리·재사용할 데이터 모델과 정규화 |
| lhmmor4889 | main의 연구 확장 SQL | 코호트·결과 가용 시각·분석 마트 설계 |

## 기능별 통합 분석

| 영역 | 코드에서 확인한 범위와 통합 조건 |
| --- | --- |
| React / FastAPI | `glucose-visualization`의 React·Vite UI에 로그인, 수동 혈당 CRUD, CGM 차트, 마이크·음성 재생, OCR 검토·저장, 스트레스가 있다. `AuthProvider.tsx`는 `/api/auth/me`, `refresh`, `logout`을 요청한다. `member-auth`에는 refresh/logout이 없고 `auth-persistence`에 HttpOnly 리프레시 쿠키, 회전·폐기, 별도 SQL이 있다. UI·인증 계약을 먼저 합의한다. `member-auth`의 auth 라우터에는 로컬의 인증 요청 검증 오류 정제 클래스가 확인되지 않아 기존 테스트·보호를 보존한다. |
| CGM / 수동 혈당 | main의 `GET /api/cgm/readings`와 수동 `GET/POST /api/glucose/readings`는 요청 회원 ID를 받는다. `member-auth`는 JWT에서 회원을 결정하고 수동 읽기·쓰기·수정·삭제를 지원한다. 기존 `llm_app/glucose_api.py`는 회원 ID 쿼리로 호출하며 Bearer를 전달하지 않으므로 보호 라우트와 그대로 연결할 수 없다. 회원 ID를 서버 인증 문맥에서 가져오도록 계약을 통일한다. |
| 혈압 및 종단 데이터 | `db/schema.sql`의 `vital_sign`에 수축기·이완기와 측정 시각이 있고, MIMIC OMR/ICU 적재 코드가 이를 채운다. 최신 UI의 혈압은 카드 라벨 수준이며, 확인한 브랜치에서 혈압 측정 조회·저장 API와 환자 화면 연동은 확인되지 않았다. main의 연구 SQL은 코호트 분할, 검사 결과와 가용 시각, 식단 로그, 약동학 참조, 신장 부하 마트를 정의한다. 이 DDL은 배포·데이터 적재·예측기가 실행됐다는 증거가 아니다. |
| PostgreSQL 배포 | CGM/수동 조회는 `cgm_reading_old`·`glucose_reading_manual`을 참조하고 기반 DDL은 `cgm_reading`을 만든다. OCR·환자 도구의 `disease` 테이블과 함께 실제 DB의 존재·이름·권한을 스키마 담당자와 대조해야 한다. 베이스 스키마에 DROP 문이 있으므로 기존 DB에는 적용 순서와 증분 마이그레이션을 확인한다. auth refresh 001 및 OCR·스트레스의 002 파일 번호도 합의한다. |
| OCR | `feat/ocr`의 PaddleOCR-VL·Streamlit 도구는 이미지 품질, 날짜 후보, 문서 편집과 적재용 JSON을 지원한다. `member-auth`의 JWT 보호 `/api/documents/ocr` 프록시와 `/api/documents/records`는 검토 후 저장·조회 경로다. main의 별도 `ocr_loader/ocr_router.py`는 `X-Member-Id`를 사용하므로 공개 진입점과 동일하게 취급하지 않는다. OCR 서버 주소·토큰·터널 및 문서 유형/필드 계약은 실행 검증 전이다. |
| STT / TTS | UI는 브라우저 SpeechRecognition과 `ko-KR` SpeechSynthesis를 사용하고 대화 기록을 localStorage에 저장한다. 별도 STT 벤치마크는 브라우저 STT와 독립된 faster-whisper/Gemma 평가다. 확인한 브랜치에서 서버용 STT·TTS 제품 API는 발견하지 못했다. 브라우저 음성 처리 위치·전송 여부 및 공유 기기의 대화 저장 정책을 확정해야 한다. |
| LLM / Gemma | main의 `llm_app/main.py`는 Ollama `gemma4:12b` 기본 태그, `POST /chat`, 환자·CGM 도구 호출을 제공한다. 요청의 `member_id`가 도구에 전달되므로 직접 사용자 진입점으로 사용하기 전에 인가가 필요하다. `member-auth`의 별도 `POST /api/chat`은 JWT와 루프백 Ollama 설정을 요구하고, `messages → answer`가 UI와 일치한다. 이 경로에는 환자 도구, RAG 및 출처 필드가 아직 없다. |
| 학습 / 파인튜닝 | 원격에서 학습 데이터 또는 어댑터, SFT·LoRA·QLoRA 트레이너와 학습 실행 계약을 찾지 못했다. 연구용 DDL의 분할·피처·타깃은 신장 예측 설계이며 Gemma 학습 데이터로 전용할 근거가 없다. AI Hub 발화·전사·발화별 결과는 STT 브랜치에서 로컬 자료로 관리한다. |

주요 비교 소스는 고정 커밋에서 열 수 있다. [main 혈당 라우터](https://github.com/kyj010204e/FITIF/blob/d5d7bd14a51af916fe17accc8c999e14a6c820b9/backend/routers/glucose.py) · [종단 데이터 확장 SQL](https://github.com/kyj010204e/FITIF/blob/d5d7bd14a51af916fe17accc8c999e14a6c820b9/db/01_extend_team_project_schema.sql) · [JWT 채팅 프록시](https://github.com/kyj010204e/FITIF/blob/2ae986ead33d61daaa3afb0cc7e4b3e19efe3257/backend/routers/gemma_chat.py) · [채팅 UI](https://github.com/kyj010204e/FITIF/blob/0b81ed7bc3518197711e0bf7c6c4ec249e11f1e1/frontend/src/pages/ChatPage.tsx)

## GPU 및 STT 확인 수준

STT 브랜치에는 **RTX 5090에서 실행했다고 기록된 파일럿**이 있다. faster-whisper 코드는 CUDA/FP16, 문서는 CUDA 12용 cuBLAS와 cuDNN 9를 요구한다. 전체 25발화 중 모든 모델이 성공한 18발화 기준으로 Whisper large-v3-turbo는 CER 1.83%, 중앙값 0.11초였다. 완료는 25/25다. Gemma 직접 전사는 CER 22.56%, 중앙값 92.98초, 완료 18/25였다. 화자 5명의 작은 파일럿이며 제품의 숫자·단위 전사나 녹음부터 답변까지의 지연은 미검증이다.

채팅 프록시의 오류 메시지는 3060 백엔드를 언급한다. 서버 GPU 실제 사양·VRAM·드라이버·CUDA 버전·배포 모델 태그, 5090 벤치 환경과의 연결, 파인튜닝 가능 여부는 코드만으로 확인할 수 없다. GPU 접속·실측 전에는 Whisper 전사와 Gemma 텍스트 응답의 분리를 비교안으로 두고, 로컬 E5-small CPU 검증 경로도 유지한다. [STT 실측 및 재현 조건](https://github.com/kyj010204e/FITIF/blob/92bb86fec4ad37d099e9b75334341dc61dcba799/benchmarks/stt/README.md)

## 로컬 AI 구성과 통합 순서

1. **환자 데이터 접근 경계.** JWT 세션과 API 계약을 먼저 통합한다. CGM·수동 혈당·문서·LLM 도구에서 서버의 인증 회원 ID를 사용하고, 두 합성 환자의 교차 접근 및 만료를 검증한다. 로컬 인증 오류 테스트와 미추적 CGM 테스트는 보존한다. 혈압·검사·처방의 단위와 시각, 데이터베이스 마이그레이션을 팀과 합의한다.
2. **채팅과 의료 근거.** 프런트의 `/api/chat` UI와 인증 프록시를 재사용할 수 있다. 로컬 RAG는 환자 기록 조회와 별도 서비스 경계에 유지한다. 승인된 구조화 문맥만 `search_for_patient()`에 전달하고 `insufficient_evidence`일 때 문헌을 전달하지 않는 응답을 정의한다. 출처·페이지·범위, 적용 조건과 연관 근거는 응답 필드로 합의한다. 의료 문헌의 개별 `EMBED`와 지속 저장 승인도 선행한다.
3. **음성 및 OCR.** STT 평가 스크립트를 재사용해 한국어 고령 화자의 숫자, 소수점, 단위, 수정·확인과 녹음 종료율을 검증한다. 스키마 확인 전 STT 텍스트나 OCR 결과를 자동 적재하지 않는다. 브라우저 음성·localStorage의 개인정보 처리와 OCR 터널의 접근 제어를 먼저 검토한다.
4. **Gemma 합성 대화.** 로컬 검수본은 200개(160/20/20)이며 원격 코드의 채팅 `role/content` 형식으로 변환할 수 있다. 독립 검수·학습 승인 이후 목표 체크포인트의 채팅 템플릿과 토큰 한도를 확인한다. 평가 분할·위험 태그·출처 추적 메타데이터를 보존한다. 환자 DB, OCR 산출물 및 AI Hub 전사를 이 학습 파일과 분리한다. [로컬 대화 계획](GEMMA_SYNTHETIC_DIALOGUE_PLAN.md)

### 중복과 충돌 가능성

| 통합 대상 | 공통 조상 기준으로 양쪽에서 바뀌고 내용이 다른 경로 | 검토 우선순위 |
| --- | ---: | --- |
| main | 2 | DB 연결과 앱 라우터 조합 |
| member-auth | 4 | `backend/.env.example`, `database.py`, `main.py`, `routers/auth.py` |
| auth-persistence / glucose-crud-dev | 각각 12 | 인증 공급자, 혈당 UI, 의존성·환경·Git 제외 |
| glucose-visualization | 10 | AuthProvider, ChatPage, GlucosePage, App·Vite |
| dev | 6 | 앱과 인증·페이지 초기 구현 중복 |
| STT 벤치마크 / 독립 OCR | 각각 0 | 경로 충돌은 낮으며 계약·의존성·데이터 권한 별도 검토 |

이 수치는 텍스트 충돌 확정 수가 아니다. 인증·혈당 UI는 여러 브랜치에서 겹치므로 한 기준 브랜치에서 기능을 선별하고, 동일 수동 혈당 패치를 중복 적용하지 않는다. 원격 개발 브랜치에는 로컬 의료 RAG와 합성 대화 검수본이 확인되지 않았다. 두 경로는 권한과 저장 경계를 유지한 채 인터페이스만 연결할 수 있다.

검토 전후 기존 추적·미추적 파일 158개의 경로·SHA-256 집계가 일치했다. 작업 트리의 추가 변경은 이 보고서 한 개다. 스테이징은 비어 있다.
