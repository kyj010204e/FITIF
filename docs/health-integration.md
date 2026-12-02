# FITIF 건강기록 통합 인수인계

| 실행 환경 | 기능 | 기본 주소 |
| --- | --- | --- |
| Windows · 프론트엔드 | 홈 기간별 요약, 건강기록, 채팅, OCR 검수 | Vite `localhost:5173` |
| RTX 3060 · FastAPI/PostgreSQL | 인증, 기록·조회, OCR 저장, Gemma 요청, 요청 로그 | FastAPI `127.0.0.1:18002` |
| RTX 5090 · GPU | Ollama Gemma, PaddleOCR | Ollama `127.0.0.1:11434`, OCR `127.0.0.1:18501` |

## 실행 순서

1. 3060의 팀 DB에 `backend/migrations/`의 SQL을 `001`, `002`, `003`, `ocr_review_submission.sql` 순서로 적용한다. OCR 마이그레이션은 팀 DB의 진단·약품 마스터 및 진료·측정 테이블을 검사한다.
2. 5090에서 기존 PaddleOCR 환경을 준비한다. [OCR 연동 방법](../ocr/review_integration/README.md)을 따라 검수 후보 추출을 연결한 뒤 OCR 서버를 시작한다. Ollama에는 `FITIF_GEMMA_MODEL`과 같은 이름의 모델을 준비한다.
3. 3060의 `backend/.env`에 DB와 JWT 설정을 입력한다. 백엔드의 `18501`이 5090의 OCR API로 이어지도록 터널을 연결한다. 양쪽 서비스에 동일한 `FITIF_OCR_SERVICE_TOKEN`을 설정한다. 3060에서 접근할 수 있는 Ollama 터널 주소를 `FITIF_OLLAMA_URL`에 입력한다.
4. 저장소 루트에서 `python -m uvicorn backend.main:app --host 127.0.0.1 --port 18002`로 실행한다. Windows에서 백엔드 터널을 `127.0.0.1:18002`에 연결하고 `frontend`에서 `npm ci`와 `npm run dev`를 실행한다. 로컬 HTTP에서 로그인 갱신을 테스트할 때는 백엔드에 `FITIF_ENV=development`를 설정한다.

## 동작 확인

- `/openapi.json`에서 `POST /api/auth/refresh`와 `HealthAction.metric`의 `condition`을 확인한다. 채팅에 “오늘 몸 상태 좀 남겨둘래”를 입력하면 컨디션 화면이 열린다. 화면에서 점수를 확인하고 저장한 다음 홈 컨디션 카드에 반영되는지 확인한다.
- 의료문서 사진을 인식한 뒤 진단·약품 토글에서 코드와 복용 정보를 검수한다. 화면을 이동했다 돌아오면 진행 중인 검수를 이어서 확인할 수 있다. 저장 성공 시 `POST /api/documents/review`의 응답과 관련 DB 행을 확인한다.
- 요청에 문제가 생기면 응답의 `X-Request-ID`로 FastAPI 로그의 `request_id`, `user_id`, `operation`, `status`, `error_code`를 확인한다.
- 혈압·운동·식이 모듈은 [홈 카드 연동 문서](../frontend/docs/health-summary-integration.md)를 따라 연결한다.
- [STT 성능 비교](../benchmarks/stt/README.md)에 재현 코드와 결과가 있다.
