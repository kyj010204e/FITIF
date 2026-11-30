# STEP 14-B/C 환자 인증과 종단 측정 기록

채팅·CGM·수동 혈당·혈압·OCR는 기존 JWT 검증에서 확인한 회원을 사용한다. 호환용 member_id 및 OCR의 X-Member-Id가 인증 회원과 다르면 403, 만료·미인증 요청은 401이다. 개별 측정 기록은 SQL에서 회원 ID와 기록 ID를 함께 비교해 미존재와 타인 기록에 동일한 404를 반환한다. 수정과 삭제는 같은 SQL에서 소유권을 강제한다.

| API | 계약 |
| --- | --- |
| /api/glucose/readings 및 /{reading_id} | 목록 GET과 등록 POST, 개별 GET·PUT·DELETE. 기존 화면의 Bearer와 readings 배열, glucose_mg_dl·measured_at·measurement_context·measurement_method·input_method·note를 사용한다. 목록의 start_at은 포함, end_at은 제외한다. PUT은 input_method와 recorded_at을 유지한다. |
| /api/blood-pressure/readings 및 /{reading_id} | 혈압 CRUD. systolic_mm_hg·diastolic_mm_hg·시간대가 있는 measured_at과 선택 note를 사용한다. 두 값의 순서와 저장 범위를 검증한다. 혈당과 혈압 모두 POST 201, DELETE 204를 반환한다. |
| GET /api/patient/measurements | 본인 기록을 수동 혈당·CGM·혈압별로 반환한다. limit 기본 10, 최대 100이다. before는 해당 시각을 제외하는 상한이다. latest·readings·unit·status를 제공한다. CGM의 device와 is_interpolated를 보존한다. |
| POST /api/chat | 기존 messages와 answer·evidence_status·citations·missing_fields를 유지한다. include_measurements=true이면 소스별 최대 3건의 읽기 전용 read_own_measurements 결과를 tool_results에 추가한다. 조회 상태는 ok 또는 unavailable이다. |
| POST /api/documents/ocr/save 및 /ocr/save | 기존 검수 입력을 인증 회원에 연결한다. 두 경로 모두 JWT가 필요하다. dry_run 기본값은 true이며 기존 로더가 롤백한다. |

혈당 단위는 mg/dL, 혈압은 mmHg다. 조회 범위에 값이 없으면 missing, 측정 후 7일 이상 지나면 stale, 그보다 새로운 값은 recent다. 7일은 화면과 API에서 사용하는 기록 신선도 기준이다. 저장소 연결 또는 시간대 검증 실패 시 이력은 503, 채팅의 도구 결과는 unavailable이다.

측정치는 인증된 클라이언트에 서버 도구 결과로만 제공한다. Ollama에 보내는 프롬프트에는 해당 측정값을 추가하지 않는다. 기존 RAG 적용 판정은 검증된 출생연도 기반 연령 범위를 사용하며 측정치로 질환·치료 조건을 추정하지 않는다. 문헌 승인·검색 정책·출처 범위를 유지했다. Gemma가 모델 출력에서 도구를 호출하는 경로는 추가하지 않았다.

## 변경 파일과 배포 확인

- API 및 저장 계층은 backend/main.py, backend/routers/auth.py, backend/routers/measurements.py, backend/health_records.py, backend/patient_context.py, backend/routers/gemma_chat.py다.
- OCR는 ocr_loader/ocr_router.py와 standalone 앱을 수정했다. standalone 앱은 저장소 루트에서 ocr_loader.test_app:app 모듈 경로를 사용한다.
- backend/migrations/004_manual_measurements.sql은 두 수동 기록 테이블과 인덱스를 추가한다. 기존 팀 DB의 수동 혈당 테이블과 CGM·OCR 테이블 구조, 시각 타입, 쓰기 권한을 배포 전에 확인해야 한다. 이번 검증에 실제 PostgreSQL 연결과 마이그레이션 적용은 포함되지 않았다.
- backend/tests/test_measurement_integration.py와 test_chat_rag_integration.py에서 합성 회원, 모의 DB와 Ollama, 기존 프런트 요청을 검증한다. 혈압 전용 UI와 채팅 도구 결과 표시는 후속 범위다.

의료 RAG 340개와 백엔드 30개가 통과했다. 실패·오류·건너뜀은 0개였고 기존 프런트엔드 TypeScript 검사 및 Git diff 검사도 통과했다.
