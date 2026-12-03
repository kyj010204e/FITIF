# STEP 14-H 로컬 서비스 검증과 배포 준비

## 격리 환경과 재현

Windows PATH에 PostgreSQL·Docker·Podman이 없었다. WSL Ubuntu에도 PostgreSQL·Docker가 없었고 sudo는 대화형 인증을 요구했다. 고정된 Windows용 embedded-postgres 18.6.3 휠을 사용자 임시 경로에 설치해 번들 PostgreSQL 18.6 바이너리만 사용했다. 시스템 서비스 등록과 프로젝트 의존성 변경 없이 새 임시 클러스터·무작위 포트·SCRAM 임시 암호를 사용했다. FastAPI와 DB는 127.0.0.1에서만 실행했고 접속 후 data_directory가 방금 만든 경로인지 검사했다. [휴대형 바이너리 배포](https://github.com/kainpl/embedded-postgres)

관리자 권한 없이 Windows PowerShell에서 재현할 수 있다. 이미 검증한 PostgreSQL 바이너리가 있을 때는 --pg-bin에 해당 설치의 bin 경로를 지정하면 된다.

```powershell
Set-Location 'C:\FITIF_Work'
$pgPortable = Join-Path ([IO.Path]::GetTempPath()) ('fitif-pg-' + [guid]::NewGuid())
.\.venv\Scripts\python.exe -B -m pip install --isolated --only-binary=:all: --no-deps --target $pgPortable 'embedded-postgres==18.6.3'
if ($LASTEXITCODE -ne 0) { throw 'Portable PostgreSQL setup failed' }
npm --prefix frontend run build
if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed' }
.\.venv\Scripts\python.exe -B -X utf8 -m backend.tests.local_service_fixture `
  --pg-bin (Join-Path $pgPortable 'embedded_postgres/pginstall/bin') `
  --browser 'C:/Program Files/Google/Chrome/Application/chrome.exe'
if ($LASTEXITCODE -ne 0) { throw 'Local fixture verification failed' }
```

## 실행 검증 범위

- 실제 PostgreSQL에서 최소 합성 회원·CGM 스키마에 003·004·005를 적용했다. 합성 회원 두 명의 Argon2 로그인과 JWT를 사용해 수동 혈당 및 혈압 CRUD와 회원별 기록 분리를 확인했다.
- 같은 저장 제안의 HTTP 확인 두 건을 병렬 실행해 한 번만 쓰고 두 응답이 같은 기록 ID를 반환함을 확인했다. DB의 혈압 제약을 위반하게 했을 때 측정값과 예약 수신증이 함께 롤백됐다. JWT 만료, 저장 확인 만료, 다른 회원의 토큰 사용을 거부했다.
- 실제 프런트 빌드와 FastAPI·PostgreSQL을 루프백에서 연결했다. Ollama의 응답과 브라우저 음성 입출력만 대역으로 사용했다. 로그인부터 RAG 인용, 저장 확인, 혈압 화면 갱신까지 검증했다. DB 커밋 후 HTTP 성공 응답을 유실시킨 뒤 같은 확인의 재시도에서 중복 저장이 발생하지 않았다.
- 프로필에 로그아웃 버튼을 연결했다. JWT 만료 시각에는 화면의 세션 상태를 지우며, 서버는 서명과 만료를 별도로 검증한다. 로그아웃 후 환자 값이 DOM·localStorage·sessionStorage에 남지 않고 보호 경로가 로그인으로 돌아가는 것을 브라우저에서 검사한다. 브라우저 로그아웃은 이미 발급한 JWT를 서버에서 철회하지 않는다.

최소 합성 스키마의 성공은 팀 PostgreSQL의 실제 기존 테이블·권한·확장판 호환성을 확정할 수 없다. 팀 DB에는 접속하지 않았다.

백엔드 42개, 의료 RAG 340개, 프런트 빌드, TypeScript 검사와 git diff --check를 통과했다. 실제 로컬 Chrome에서 로그아웃 뒤 두 번째 합성 계정으로 다시 로그인하여 첫 계정의 혈압값이 남지 않는 것도 확인했다. 검증 종료 후 임시 PostgreSQL 서버를 정상 종료했다.

## 배포 체크리스트

1. 팀 DB의 실제 수동 혈당·혈압·CGM·OCR 스키마와 003–005 적용 이력 및 최소 권한을 대조한다. 읽기 전용 역할과 각 쓰기 권한을 점검한다. PostgreSQL 버전을 맞춘 격리 환경에서 동일 검사를 다시 수행한다.
2. 프로덕션 프런트와 FastAPI를 같은 HTTPS 출처의 경로로 내보내고 /api를 인증 백엔드로 연결한다. 개발 Vite 프록시는 기본적으로 루프백 18002를 사용한다. JWT 서명키와 DB 자격값은 저장소 밖에서 구성하고 토큰·제안·측정값이 포함된 로그를 제한한다. 서버 로그아웃·강제 만료 정책이 필요하면 배포 전에 별도 세션 폐기 계약을 확정한다.
3. FITIF_GEMMA_MODEL을 설치한 Ollama 태그로 바꾸고 FITIF_OLLAMA_URL은 승인된 루프백으로 지정한다. 전송은 비스트리밍 POST /api/chat이며 message.content를 파싱한다. 비루프백은 차단하고 연결 실패 503, 타임아웃 504를 합성 응답으로 검증했다. 실제 태그 가용성·응답 품질·운영 지연은 확인이 필요하다.
4. 환자 집계 전달은 기본 비활성이다. 모델 런타임의 데이터 처리 승인 전에는 FITIF_ALLOW_MODEL_MEASUREMENTS를 켜지 않는다. 실제 환자 데이터 및 문헌의 운영 인가·라이선스를 별도로 확인한다.
5. 실제 장치 검수는 합성 질문으로 진행한다. 브라우저의 마이크 권한을 허용·거부하고 한국어 수치, 단위, 측정 날짜/시각, 부정어가 잘못 받아 적힌 경우를 각각 시험한다. 초안 확인 전 미전송, 수정 후 전송, 저장 취소와 TTS 정지·근거 부족 안내를 확인한다. NVDA 또는 VoiceOver로 키보드만 사용해 폼 레이블, 초안 확인, 제안 포커스, 만료·오류 알림과 저장 확인/취소 순서를 읽는다. 작은 화면과 200% 확대에서도 문구와 버튼이 잘리지 않는지 기록한다. 실제 음성 처리 위치와 사용자 동의도 확인한다.

## 커밋 준비

기준 HEAD는 8233c9c다. 기존 미추적 팀 공유 문서 2개와 합성 데이터·검수표·모델·임시 DB·프런트 빌드 디렉터리는 스테이징 후보에서 제외한다. 아래 목록은 작업 트리 대조용이며 Git 인덱스를 변경하지 않는다.

후보 39개

- `ai_data/review_step11h.py`
- `backend/health_records.py`
- `backend/main.py`
- `backend/measurement_summary.py`
- `backend/measurement_tools.py`
- `backend/migrations/004_manual_measurements.sql`
- `backend/migrations/005_measurement_tool_receipt.sql`
- `backend/patient_context.py`
- `backend/routers/auth.py`
- `backend/routers/gemma_chat.py`
- `backend/routers/measurements.py`
- `backend/tests/isolated_measurements_postgres.sh`
- `backend/tests/local_service_fixture.py`
- `backend/tests/test_chat_rag_integration.py`
- `backend/tests/test_measurement_integration.py`
- `backend/tests/test_measurement_tools.py`
- `docs/DEVELOPMENT_STATUS.md`
- `docs/DEV_LOG.md`
- `docs/NEXT_TASK.md`
- `docs/ROADMAP.md`
- `docs/STEP_11_H_SYNTHETIC_REVIEW.md`
- `docs/STEP_14_A_TEAM_INTEGRATION.md`
- `docs/STEP_14_BC_PATIENT_MEASUREMENTS.md`
- `docs/STEP_14_DE_MEASUREMENT_TOOLS.md`
- `docs/STEP_14_FG_FRONTEND_INTEGRATION.md`
- `docs/STEP_14_H_LOCAL_RELEASE_CHECK.md`
- `frontend/src/App.tsx`
- `frontend/src/auth/AuthProvider.tsx`
- `frontend/src/care.css`
- `frontend/src/components/MeasurementSummary.tsx`
- `frontend/src/measurementApi.ts`
- `frontend/src/pages/BloodPressurePage.tsx`
- `frontend/src/pages/ChatPage.tsx`
- `frontend/src/pages/HealthRecordPage.tsx`
- `frontend/src/pages/ProfilePage.tsx`
- `frontend/tests/measurement-flow.mjs`
- `medical_rag/tests/test_step11h_candidate_review.py`
- `ocr_loader/ocr_router.py`
- `ocr_loader/test_app.py`
