# FITIF AI 인수인계 및 격리 통합 검증

2026-12-02 KST · STEP 15-A · `feature/fitif-app-integration` · 로컬 기준 `1867d76`

STEP 15-A~C1의 조사 기록과 STEP 15-D 적용 순서를 함께 기록한다.


## STEP 15-D 공유와 서버 적용 순서

1. 개발 브랜치의 로컬과 GitHub는 `7dccf2d`, 원격 main은 `4fe45da`로 확인했다. C2 결합 소스는 79개 경로의 SHA-256을 대조해 작업 경로에 보존했다. 담당자의 공유 스크립트는 별도 복제본의 `feature/fitif-app-server-integration`에 이 79개와 갱신 문서 2개를 등록한다. 이 커밋의 부모는 개발 브랜치 기준선이며, main에 대한 병합이나 푸시는 별도 결정이다.
2. 실제 DB에서 CGM 관계 하나와 열·단위·역할 권한을 정한다. OCR 선행 구조와 `diagnosis.icd10_code`의 필수 여부, 적용된 마이그레이션의 버전·체크섬, 쓰기 역할·시퀀스 권한을 함께 확인한다. C2 합성 OCR 보완을 팀 DB 마이그레이션으로 사용하지 않는다.
3. 운영과 다른 데이터베이스 인스턴스·DB 역할·백엔드·프런트 포트로 격리한다. 먼저 합성 회원으로 확인하고, 기존 Ollama의 버전·태그·모델 ID를 조회한 후 확인된 Gemma 태그를 격리 앱에만 설정한다. GPU 점유 시 모의 모델로 검증한다. 일반 앱 기동만으로는 RAG 코퍼스가 연결되지 않으므로 Gemma 스모크에는 합성 구성만 주입한다. 운영 장애 대응은 기존 서비스 라우팅 복귀와 DB 복구 판단을 분리한다.
4. C2 결과는 합성 PostgreSQL·Chromium, 의료 RAG 390개, 백엔드 43개, TypeScript·Vite 빌드 통과다. 팀 DB 계약 확인과 실제 의료 코퍼스 연결은 남아 있다. 팀에는 필요한 코드와 문서만 전달하고 실제 환자·의료 원문·벡터·검수 원장 및 서버 비밀값의 전달은 제외한다.

### Gemma 실측 및 배포 설정

서버의 GPU 1에 제한한 일회성 인스턴스에서 기존 `gemma4:12b` 가중치를 읽기 전용으로 재사용했다. 초기 호출은 백엔드의 120초 제한에 걸렸다. 사전 로딩 시 합성 추론은 120.6초, 이어진 합성 환자의 7일 혈압 조회 도구 호출은 0.8초였다. 검증 인스턴스를 종료했고 공유 Ollama의 응답을 확인했다.

새 백엔드는 필요할 때만 빈 `/api/generate` 요청을 보낸다. 준비 완료 응답과 `/api/ps`의 태그·컨텍스트 길이를 확인한 뒤 기존 `/api/chat`을 호출한다. 사전 로딩에는 의료 문헌·환자 데이터가 포함되지 않는다. 준비와 추론의 초과 시간은 서로 다른 504 응답이다. 모델 유지는 마지막 요청 이후 유한한 시간으로 지정한다. 대기 중인 작업을 주기적으로 실행하거나 공유 모델을 강제 종료하지 않는다. [Ollama 사전 로딩·유지 시간](https://docs.ollama.com/faq#how-can-i-preload-a-model-into-ollama-to-get-faster-response-times) · [모델 상태 API](https://docs.ollama.com/api/ps)

| 배포 환경변수 | 기본값 | 허용 범위 |
| --- | --- | --- |
| `FITIF_OLLAMA_LOAD_TIMEOUT_SECONDS` | 180초 | 1~300초 |
| `FITIF_OLLAMA_INFERENCE_TIMEOUT_SECONDS` | 120초 | 1~300초 |
| `FITIF_OLLAMA_KEEP_ALIVE_SECONDS` | 30초 | 1~120초 |

같은 백엔드 프로세스의 준비 요청은 직렬화한다. Ollama 서버나 프록시 자체의 제한이 더 짧으면 백엔드 설정만으로는 해당 제한을 늘릴 수 없다. 프록시의 읽기 제한은 한 요청에 필요한 준비와 추론 시간을 고려한다. 환자 도구 계획과 근거 기반 답변에 별도 모델 호출이 필요한 경우도 함께 확인한다.

게시 후 검증할 커밋은 새 릴리스에 스테이징하고, 의존성·프런트 파일이 같은 경우 기존 빌드와 Python 환경을 재사용한다. 변경 코드의 검증에는 모의 Ollama만 사용했다. 운영 전에는 DB 계약, 서버 코퍼스 이용권한, 팀 GPU 가용 상태를 확인한다. 전환 실패 시 프록시를 직전 릴리스로 되돌린다.

## STEP 15-A 당시 기준선과 충돌 가능성

읽기 전용 `git ls-remote`와 GitHub API로 원격을 확인했다. 원격 `main` `4fe45da`에는 건강기록·채팅·OCR 검수·STT 벤치마크 PR #19가 포함돼 있다. 팀 `feature/fitif-health-integration` `f77240e`는 별도 커밋이며 main과 파일 트리가 같다. 로컬 추적 참조 `origin/main`은 이전 `f07366b`에 있고, 원격에 `feature/fitif-app-integration`은 조회되지 않았다. 두 원격 커밋의 변경을 중복 이식하지 않는다. [원격 main](https://github.com/kyj010204e/FITIF/commit/4fe45da49b94e371e483f3885e572fbb14c4b665) · [팀 통합 브랜치](https://github.com/kyj010204e/FITIF/commit/f77240ebc2162cff658f0c544e20131b52c7f278)

공통 조상은 `63a2214`이며 로컬 19커밋과 원격 main 4커밋이 갈라져 있다. 양쪽에서 변경한 42개 경로 중 25개는 파일 내용이 같고 17개는 다르다. `backend/main.py`, `backend/database.py`, `backend/.env.example`, `backend/requirements.txt`, 인증·채팅 라우터와 프런트의 인증·채팅·기록 화면이 우선 조정 대상이다. 파일 비교와 정적 API 검토를 수행했다. 실제 병합 충돌은 미검증이다.

| 경계 | 확인한 차이와 통합 기준 |
| --- | --- |
| 인증과 프런트 세션 | 원격은 `/api/auth/refresh`, `/api/auth/logout` 및 `fitif_refresh_token` 쿠키를 사용한다. 로컬은 JWT 기반 접근과 브라우저 세션 정리를 검증했다. 원격의 회전·폐기 및 쿠키 정책과 로컬의 소유권 검증을 함께 보존하고, 재인증·새로고침·로그아웃 시 A/B 계정 자료 격리를 확인한다. |
| 채팅과 건강 행동 | 둘 다 `POST /api/chat`을 등록한다. 원격은 `answer`와 선택적 `action`, 로컬은 `answer`, `evidence_status`, `citations`, `missing_fields`, `tool_results`를 반환한다. 단일 라우트의 계약을 정하고 화면 이동용 행동과 저장 제안·확인을 구분한다. 로컬 `POST /api/chat/measurements/confirm`의 본인 확인·만료·멱등성을 유지한다. |
| 혈당·혈압·CGM | 원격도 CGM과 수동 혈당에 인증을 요구한다. 원격 `glucose.py`·`glucose_manage.py`와 로컬 `measurements.py`의 수동 혈당 GET·POST·PUT·DELETE 경로가 겹친다. 한 구현만 등록하고 `member_id`를 인증 주체와 대조한다. 목록 필드·기간·측정 시각의 null 정책과 수정·삭제 상태를 계약 테스트로 확인한다. 로컬의 혈압·기간 요약도 연결 대상으로 둔다. 두 CGM 구현이 요구하는 `public.cgm_reading_old`의 존재·컬럼·권한은 팀에서 확인해야 한다. |
| OCR·건강 체크인 | 원격의 문서 OCR·약품 매칭·검수 저장, 스트레스·컨디션 기능을 유지한다. 로컬 OCR 저장과 원격 검수 저장의 주체·목적·레코드 중복 방지를 확정한다. 음성과 OCR이 연결될 때까지 합성 입력과 대역 응답으로 확인한다. |
| PostgreSQL | 로컬 003은 `public.member`의 인증 컬럼·제약·시퀀스, 004·005는 혈당·혈압과 저장 확인 수신증이다. 원격 001·002·003은 refresh 세션·스트레스·컨디션이며 별도 OCR 검수 마이그레이션이 있다. 양쪽 003의 내용이 다르므로 이름과 해시로 구분한다. `IF NOT EXISTS`는 기존 표의 타입·null·제약을 맞춰 주지 않는다. `db/01_extend_team_project_schema.sql`의 공유 역할 전제도 별도 대조한다. |

## STEP 15-C 대조 순서

기준은 로컬 `1867d76`, 원격 main `4fe45da`, 공통 조상 `63a2214`다. 아래는 양쪽 파일 내용이 다른 17개 경로다. 수정/수정·추가/추가는 공통 조상 기준의 변경 유형이다. 실제 Git 충돌은 별도 검증 브랜치에서 확인한다.

| 순서 | 변경 유형과 경로 | 해결 및 검증 기준 |
| --- | --- | --- |
| 1 | 수정/수정 3개 · `backend/.env.example`, `backend/database.py`, `backend/requirements.txt` | 격리 DB 접속 기본값, 읽기·쓰기 권한, 패키지 잠금과 비밀값 주입을 확정한다. 양쪽 마이그레이션의 이름·해시·선행 스키마도 대조한다. |
| 2 | 추가/추가 4개 · `backend/routers/auth.py`, `frontend/src/auth/AuthProvider.tsx`, `frontend/src/auth/ProtectedRoute.tsx`, `frontend/src/pages/LoginPage.tsx` | refresh 쿠키와 logout·만료, JWT 본인 인가와 로그인 리다이렉트를 합성 계정으로 확인한다. |
| 3 | 수정/수정 1개 · `backend/main.py` | 중복 혈당·채팅 라우트를 제거할 기준을 정한다. CGM과 OCR·스트레스·컨디션 연결을 한 앱에서 확인하고 OpenAPI 경로·메서드와 교차 접근 차단을 검증한다. |
| 4 | 추가/추가 2개 · `backend/routers/gemma_chat.py`, `frontend/src/pages/ChatPage.tsx` | 원격 `action`과 로컬 출처·도구 결과의 응답 계약을 합의한다. 화면 이동과 실제 저장을 분리하고 확인·만료·멱등성을 검증한다. |
| 5 | 추가/추가 7개 · `frontend/src/App.tsx`, `frontend/src/layouts/AppLayout.tsx`, `frontend/src/pages/GlucosePage.tsx`, `frontend/src/pages/GlucosePage.css`, `frontend/src/pages/HealthRecordPage.tsx`, `frontend/src/pages/HomePage.tsx`, `frontend/src/pages/ProfilePage.tsx` | 라우팅·레이아웃을 확정한 뒤 혈당·혈압·체크인·OCR 화면을 합의된 API에 연결한다. 계정 전환과 빈 상태를 브라우저에서 검증한다. |

## 기존 서비스를 유지하는 격리 배포와 롤백

1. 승인 후 운영과 별도 경로에 검증할 커밋을 고정한다. 현재 운영 커밋, 모델 태그, 포트, DB 대상·역할 및 마이그레이션 이력을 읽기 전용으로 기록한다. 두 브랜치 결합은 별도 검증 브랜치에서 리뷰한다.
2. 새 PostgreSQL 클러스터와 전용 역할, 합성 회원만 사용한다. 로컬 003·004·005와 원격 스키마 차이를 검토하고 격리 클러스터에만 적용한다. 기존 하네스는 새 DB·임시 루프백 포트·FastAPI·모의 모델로 검증한다. 팀 스키마 전체는 별도로 검증한다. [격리 검증 범위](STEP_14_H_LOCAL_RELEASE_CHECK.md)

   ```bash
   # 승인된 별도 검증 디렉터리에서 기존 도구 경로를 지정
   export CUDA_VISIBLE_DEVICES=-1
   npm --prefix frontend run build
   .venv/bin/python -B -X utf8 -m backend.tests.local_service_fixture \
     --pg-bin "$PG_BIN" --browser "$BROWSER_BIN"
   ```

3. 수동 점검도 별도 루프백 포트에서 진행한다. 예시는 합성 DB 55442, 백엔드 18052, 검증용 동일 출처 프런트 프록시 18053, 모의 Ollama 11454다. 실제 사용 전 포트 점유를 확인한다. Vite의 기본 프록시 18002는 기존 서비스에 닿을 수 있으므로 검증용 프록시의 `/api`를 18052로만 연결한다. 기존 ingress, 서비스 단위와 모델 태그는 그대로 둔다.
4. 합성 A/B 계정으로 401·교차 인가, refresh·logout, 정상/부족 근거, 저장 확인·만료·재시도 및 OCR 검수 저장을 확인한다. GPU는 **다른 팀이 사용하지 않을 때** 사용하며 별도 예약은 필요하지 않다. GPU 점유가 확인되면 CPU와 모의 모델로 진행한다. 사람 검수와 학습 실행 승인 조건은 유지한다.
5. 실패 시 검증용 프로세스와 별도 라우팅만 종료·복원한다. 격리 DB의 재현 정보를 보관하고 합성 클러스터 재생성 여부를 담당자가 결정한다. 운영 DB에 역마이그레이션을 실행하지 않는다. 운영 전환이 승인될 경우에도 서비스 복귀와 DB 복구는 별도 계획으로 관리한다. [Gemma 태그 복귀 절차](STEP_13_PRE_DEPLOYMENT.md)

격리 환경 예시의 실제 비밀값은 저장소 밖에서 주입한다.

```dotenv
DB_HOST=127.0.0.1
DB_PORT=55442
DB_NAME=fitif_step15a
DB_USER=fitif_step15a
DB_PASSWORD=
JWT_SECRET_KEY=
FITIF_OLLAMA_URL=http://127.0.0.1:11454
FITIF_GEMMA_MODEL=synthetic-local
FITIF_ALLOW_MODEL_MEASUREMENTS=0
CUDA_VISIBLE_DEVICES=-1
```

## 공유 범위와 검증

공유 대상은 의료 RAG·인증·건강기록·검수 UI 코드, SQL·테스트, 문서와 비밀값 없는 설정 예시다. 실제 환자 기록·원본 의료 문헌·AI-Hub·음성/OCR 자료, 실제 환경변수·자격정보, 승인 및 검수 원장·대화 원본, 모델·어댑터·벡터·평가 원본·DB 덤프·캐시·빌드 산출물은 제외한다. 로컬 검수는 기존 사람 승인 기준으로 병행한다. 코드 공유로 문헌이나 학습 데이터의 이용 승인 범위를 넓히지 않는다.

로컬 의료 RAG 390개, 백엔드 43개와 TypeScript·Vite 빌드가 통과했다. 이번 단계에서 팀 서버 DB·API를 호출하거나 실제 병합을 진행하지 않았다.

## 승인 후 사용자 Windows PowerShell

추가 커밋 후보 7개는 STEP 11-M 코드·테스트·문서 5개와 이번 팀 공유 문서 2개다. 승인 후 아래 명령을 실행한다.

```powershell
Set-Location -LiteralPath 'C:\FITIF_Work'
$branch = 'feature/fitif-app-integration'
$paths = @(
    'ai_data/review_step11l.py'
    'ai_data/review_step11m_web.py'
    'docs/AI_DEVELOPMENT_PROGRESS.md'
    'docs/AI_INTEGRATION_HANDOFF.md'
    'docs/NEXT_TASK.md'
    'docs/STEP_11_L_STEP_12_PREP.md'
    'medical_rag/tests/test_step11m_web.py'
)
if ((git branch --show-current) -cne $branch -or (git rev-parse --short HEAD) -ne '1867d76') {
    throw '기준 브랜치 또는 HEAD 변경'
}
$before = @(git --no-optional-locks diff --cached --name-only)
if ($LASTEXITCODE -ne 0 -or $before.Count) { throw '스테이징된 변경을 먼저 확인하세요.' }
$changed = @(git --no-optional-locks diff --name-only)
if ($LASTEXITCODE -ne 0) { throw '추적 파일 확인 실패' }
$new = @(git --no-optional-locks ls-files --others --exclude-standard)
if ($LASTEXITCODE -ne 0 -or (Compare-Object $paths @($changed + $new))) { throw '공유 후보 목록 변경' }
git add -- @paths
if ($LASTEXITCODE -ne 0) { throw '스테이징 실패' }
$staged = @(git --no-optional-locks diff --cached --name-only)
if ($LASTEXITCODE -ne 0 -or $staged.Count -ne 7 -or (Compare-Object $paths $staged)) { throw '스테이징 목록 불일치' }
git --no-optional-locks diff --cached --check
if ($LASTEXITCODE -ne 0) { throw '스테이징 검사 실패' }
git --no-pager --no-optional-locks diff --cached --stat
if ($LASTEXITCODE -ne 0) { throw '스테이징 요약 실패' }
if ((Read-Host '스테이징한 7개 파일을 검토했다면 COMMIT 7 입력') -cne 'COMMIT 7') { throw '커밋 취소' }
git commit -m 'feat: add local data review UI and team integration handoff'
if ($LASTEXITCODE -ne 0) { throw '커밋 실패' }
```

커밋을 확인하고 공유 승인을 받은 뒤 **기능 브랜치만** 원격에 보낸다. 원격 브랜치가 그 사이 생겼다면 담당자와 커밋을 먼저 대조한다.

```powershell
Set-Location -LiteralPath 'C:\FITIF_Work'
if ((git branch --show-current) -cne 'feature/fitif-app-integration') { throw '대상 브랜치 불일치' }
$dirty = @(git --no-optional-locks status --porcelain)
if ($LASTEXITCODE -ne 0 -or $dirty.Count) { throw '커밋 상태를 먼저 확인하세요.' }
$remoteRef = @(git ls-remote --heads origin 'refs/heads/feature/fitif-app-integration')
if ($LASTEXITCODE -ne 0 -or $remoteRef.Count) { throw '원격 조회 실패 또는 원격 브랜치가 이미 존재함' }
git push -u origin 'HEAD:refs/heads/feature/fitif-app-integration'
if ($LASTEXITCODE -ne 0) { throw 'Push 실패' }
```
