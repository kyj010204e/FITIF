# STEP 15-C2 격리 통합 및 적용 순서

로컬 `7dccf2d4c17e5140c2f425a6627de0be82674791`, 팀 main `4fe45da49b94e371e483f3885e572fbb14c4b665`, 공통 조상 `63a2214`의 소스를 사용했다. 공통 조상 기준으로 팀 전용 변경을 적용하고 양쪽에서 다르게 변경한 17개 경로를 별도로 조정했다. 실제 Git 작업 트리와 별개인 이 디렉터리에서 검증한다.

## 통합 계약

- 인증된 사용자의 JWT 주체로 혈당·혈압·CGM·문서·채팅 환자를 선택한다. 브라우저는 동일 출처의 허용된 Origin에서 로그인하고 HttpOnly 갱신 쿠키를 사용한다. 외부 HTTP 클라이언트의 Origin 없는 로그인은 Bearer만 발급한다. HTTPS 배포에서 Secure 쿠키를 유지한다. 로그아웃은 갱신 세션을 폐기하며 이미 발급된 Bearer의 유효성은 JWT 만료 시각까지 유지된다.
- `FITIF_CGM_RELATION`은 두 테이블명만 허용한다. 초기 호환값은 `cgm_reading_old`다. 확인된 단일 원본을 CGM API와 종단 조회에서 공통 사용한다. 두 원본을 자동 합치거나 DB 오류 시 소스를 전환하지 않는다.
- 혈당 CRUD는 단일 라우터에서 처리한다. 팀의 혈당·체크인·OCR 화면과 개발 브랜치의 장기 통계·혈압 화면을 연결했다.
- 채팅은 의료 근거·출처·측정 도구 계약을 유지하고 팀의 구조화 내비게이션 `context/action`을 지원한다. 체크인 내비게이션은 허용된 결정론적 표현만 처리한다. 일반 의료 응답은 기존 근거 게이트를 거친다. 팀의 자유 생성 fallback 및 영속 대화 저장에 의존한 흐름은 통합 대상에서 제외했다. 화면 이동은 제안일 뿐이며 사용자 확인 없이 쓰지 않는다. 기록 화면에 전달하는 값은 현재 계정의 브라우저 메모리에 보관한다.
- 팀 OCR은 인증 후 루프백 OCR 라우트로 요청을 전달한다. 격리 검증에서는 해당 서비스만 모의 처리했다.

## 배포 전 DB 확인

1. 운영 담당자가 권한을 준 읽기 전용 접속에서 `docs/STEP_15_C2_DB_CONTRACT.sql`을 실행한다. 결과는 보안 저장소에서 비교한다. PostgreSQL 서버 버전, 적용 이력과 체크섬, 소유자·쓰기 권한, 데이터 유지 및 복구 조건을 기록한다.
2. `member` 인증 컬럼·가명 기본값과 시퀀스, 두 CGM 후보의 타입과 출처, 수동 혈당·혈압과 영수증 테이블의 제약을 확인한다. 기존 인증 컬럼이 있으면 `003_member_auth.sql`이 중단한다. 팀 DB의 실제 마이그레이션 적용 여부를 확인하고 파일명을 번호순으로 일괄 실행하지 않는다.
3. 격리 DB에서 사용한 순서는 팀 초기 스키마 → `003_member_auth` → `001_auth_refresh_session` → `002_stress_checkin` → `003_condition_checkin` → `004_manual_measurements` → `005_measurement_tool_receipt` → OCR 선행 구조 확인 → `ocr_review_submission`이다. 초기 `db/schema.sql`은 DROP을 포함하므로 비어 있는 합성 DB에만 사용한다. `db/01_extend_team_project_schema.sql`은 운영 역할 및 변경사항을 별도로 검토한다.
4. OCR 선행 구조는 `disease`, `lab_result`, `diagnosis.disease_id/diagnosed_date`를 포함한다. 파일의 컬럼 검증 이외에 `diagnosis.icd10_code`가 계속 필수인지, 코드 매핑과 FK가 기존 데이터에 유효한지, OCR INSERT가 필수 열을 모두 채우는지 확인한다. 격리 테스트가 만든 합성 스키마 보완은 배포 마이그레이션으로 사용하지 않는다.
5. 검증용 서비스 전용 DB·역할·같은 출처 프록시·포트·모델/OCR 설정을 분리하고 합성 계정 검증을 다시 실행한다. 앱과 검증용 라우팅을 전환하기 전에 운영 커밋과 이미지, 구성의 버전, DB 백업 및 복구 절차를 기록한다. 실패하면 통합 서비스로 라우팅을 중단하고 이전 서비스로 복귀한다. DB는 담당자가 백업·복구 또는 전진 보완을 결정한다. 자동 역마이그레이션과 DROP을 실행하지 않는다.

## 검증 재실행

PowerShell에서 격리 소스 루트로 이동하고 원본 워크트리의 Python 가상환경, 격리 PostgreSQL 및 Chromium 실행 파일을 사용한다. Windows에서는 `tzdata`가 없으면 PostgreSQL 배포본의 IANA timezone 디렉터리를 `PYTHONTZPATH`에 지정할 수 있다.

```powershell
Set-Location 'C:/Users/ji404/AppData/Local/Temp/FITIF-step15c2/app'
$env:CUDA_VISIBLE_DEVICES = '-1'
$env:PYTHONTZPATH = 'C:/Users/ji404/AppData/Local/Temp/fitif-step15c1-a34d2e89-35f7-4ed3-bf08-cd20a7bdaacd/pg/embedded_postgres/pginstall/share/timezone'
$python = 'C:/FITIF_Work/.venv/Scripts/python.exe'
npm --prefix frontend run build
if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed' }
& $python -B -X utf8 -m backend.tests.local_service_fixture --pg-bin 'C:/Users/ji404/AppData/Local/Temp/fitif-step15c1-a34d2e89-35f7-4ed3-bf08-cd20a7bdaacd/pg/embedded_postgres/pginstall/bin' --browser 'C:/Program Files/Google/Chrome/Application/chrome.exe'
if ($LASTEXITCODE -ne 0) { throw 'Isolated PostgreSQL or Chromium validation failed' }
& $python -B -X utf8 -m unittest discover -s backend/tests -p 'test_*.py'
if ($LASTEXITCODE -ne 0) { throw 'Backend regression failed' }
& $python -B -X utf8 -m unittest discover -s medical_rag/tests -p 'test_*.py'
if ($LASTEXITCODE -ne 0) { throw 'Medical RAG regression failed' }
```


## 검증 결과

- PostgreSQL 18.6에서 초기 OCR 선행 구조 누락을 재현했다. 합성 선행 구조를 만든 뒤 결합 순서, 체크인과 CGM 데이터 분리, OCR 매핑·저장·중복 재시도·롤백, 수동 측정 CRUD, 동시에 보낸 확인 요청의 멱등성을 확인했다.
- Chromium에서 세션 복구와 로그아웃, OCR 화면 진입, 채팅 체크인 제안과 미저장, 모의 STT/TTS, 의료 근거 표시, 혈압 확인·재시도·만료·환자 전환을 확인했다.
- 백엔드 회귀 43개 및 의료 RAG 회귀 390개가 통과했다. 의료 RAG 390개에는 승인된 E5 로컬 스냅샷의 오프라인 CPU 테스트 2개가 포함된다.
- TypeScript·Vite 빌드는 통과했다. 큰 프런트 번들 경고가 있었다. 팀 서버 스키마, 실제 OCR 백엔드, 운영 설치 권한·서비스는 별도 확인한다.
