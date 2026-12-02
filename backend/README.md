# FITIF Health Data Backend

FITIF 프로젝트의 A파트에서 개발하는 **건강정보 조회 및 분석용 FastAPI 백엔드**입니다.

사용자별 혈당 조회·기록, 스트레스·컨디션 체크인, 건강 대화, 의료문서 OCR 검수 및 저장을 제공합니다.

## 1. 개발 환경

| 항목 | 기술 |
|---|---|
| 언어 | Python 3.12 |
| API 프레임워크 | FastAPI |
| 웹 서버 | Uvicorn |
| 데이터베이스 | PostgreSQL |
| DB 연결 | psycopg2 |
| 환경변수 관리 | python-dotenv |

## 2. 프로젝트 구조

```text
backend/
├── __init__.py
├── main.py            # FastAPI 실행 및 API 엔드포인트
├── database.py        # PostgreSQL 연결
├── requirements.txt   # Python 패키지 목록
├── .env.example       # 환경설정 예시
└── README.md          # 백엔드 개발 문서
```

## 3. 실행 방법

### 3-1. Python 환경 준비

Python 3.12가 설치된 환경에서 진행합니다.

3060 개발 서버에서 사용하는 Conda 환경은 `fitif-api`입니다.

```bash
conda activate fitif-api
cd ~/FITIF
```

### 3-2. 라이브러리 설치

```bash
python -m pip install -r backend/requirements.txt
```

### 3-3. PostgreSQL 연결 설정

`backend/.env.example`을 참고하여 `backend/.env`를 작성합니다.

필요한 환경변수는 다음과 같습니다.

- `DB_HOST`: PostgreSQL 접속 주소
- `DB_PORT`: PostgreSQL 접속 포트
- `DB_NAME`: 데이터베이스 이름
- `DB_USER`: 데이터베이스 사용자
- `DB_PASSWORD`: 데이터베이스 비밀번호

**`.env`는 GitHub에 업로드하지 않습니다.**

### 3-4. FastAPI 실행

프로젝트 최상위 경로에서 실행합니다.

```bash
uvicorn backend.main:app --host 127.0.0.1 --port 18002
```

`127.0.0.1`은 서버 내부에서만 접근할 수 있도록 제한하는 설정입니다. 로그인 후 건강기록 API에 접근할 수 있습니다.

## 4. API 명세

### GET /

서버의 기본 정보를 반환합니다.

### GET /health

FastAPI 서버의 실행 상태를 확인합니다.

```json
{
  "status": "ok"
}
```

### GET /api/cgm/readings

Bearer 토큰으로 인증된 사용자의 과거 CGM 혈당 기록을 조회합니다.

| 파라미터 | 자료형 | 필수 여부 | 설명 |
|---|---|---|---|
| `start_at` | datetime | 선택 | 조회 시작 시각(포함) |
| `end_at` | datetime | 선택 | 조회 종료 시각(미포함) |
| `limit` | integer | 선택 | 최대 조회 건수, 기본 100건 |

날짜·시간은 UTC 오프셋 또는 `Z`가 포함된 ISO 8601 형식을 사용합니다.

요청 예시:

```bash
curl -sG "http://127.0.0.1:8002/api/cgm/readings" \
  --data-urlencode "member_id=28" \
  --data-urlencode "limit=3"
```

응답에는 기록 ID, 측정 시각, 혈당값, 기기 정보, 보간 여부 등이 포함됩니다.

`count`는 전체 데이터 수가 아니라 **현재 요청에서 반환된 기록 수**입니다.

## 5. 테스트 및 검증

현재 완료한 검증:

- PostgreSQL 연결 확인
- 사용자별 CGM 조회
- 기간별 CGM 조회
- 잘못된 날짜 입력 검증
- 과거 CGM 데이터 127,982건에 대한 기본 무결성 검사
- DB 조회값과 API 응답의 샘플 비교
- 3060 서버와 5090 서버 간 SSH 터널을 통한 API 통신 확인

기존 CGM 테이블의 PK, FK 및 UNIQUE 제약조건을 확인했습니다.

다만 전체 API 자동화 테스트, 인증·인가, 실제 의료 데이터의 임상적 정확성 검증은 아직 완료되지 않았습니다.

## 6. 주의사항

현재 API는 개발 및 통합 검증용입니다.

- `cgm_reading_old`는 과거 테스트 데이터입니다.
- 해당 기록을 현재 사용자의 실시간 혈당으로 설명해서는 안 됩니다.
- API에 사용자 인증 기능이 아직 없습니다.
- 운영 환경에서는 로그인 사용자와 조회 대상의 일치 여부를 검증해야 합니다.
- DB 비밀번호나 개인 의료정보를 GitHub에 업로드해서는 안 됩니다.

## 7. 향후 개발 계획

- CGM 혈당 통계 API
- 사용자 인증 및 접근 제어
- 음성·수동 혈당 입력 데이터 저장 API
- C파트 Gemma Tool Calling과 실제 API 통합
- 자동화 테스트 및 API 문서 고도화


## 서버 시작 시 의료 RAG 연결

운영자가 관리하는 환경에 `FITIF_RAG_FACTORY=reviewed_release:load`와 `FITIF_RAG_APPROVALS_FILE`의 절대 경로를 함께 지정한다. `reviewed_release:load`는 승인 자료를 관리하는 서버 모듈의 예시 이름이다. 함수는 `backend.rag_startup.CorpusInputs`에 검수된 `ReviewedDocument` 튜플, 로컬 오프라인 임베더 생성 함수, 의도별 질의 계획 함수, `(문헌 ID, 판본, 소문자 파일 SHA-256)`별 `SourceAttribution` 매핑을 담아 반환한다. 코드 모듈과 환경 설정은 관리자만 변경한다.

문헌은 기존 승인 수집 경로에서 원본 바이트의 SHA-256을 대조한 자료를 사용한다. 담당자는 문헌·판본·검수 범위·작업별 권한과 시작·만료 시각, 공식 출처·라이선스를 확인한 뒤 `backend.rag_startup.approval_digest(document, attribution)`의 값을 배포 승인 목록에 등록한다. 지문은 확인한 검수 기록과 이용권한, 출처 메타데이터를 묶는다. 지문 계산으로 이용권한이 부여되지는 않는다. 파일은 `{"active_approvals":["<승인된 64자리 SHA-256>"]}` 형식의 UTF-8 JSON으로 저장한다. 애플리케이션 계정에는 읽기만 허용하고 변경은 원자적 파일 교체로 적용한다.

시작 시 설정·승인 목록·자료가 없거나 일치하지 않으면 채팅은 `insufficient_evidence`를 반환하고 기존 환자 기록 경로는 유지한다. 기본 RRF 정책과 검색·임베딩·인용의 독립 검사를 유지한다. 승인 목록에서 문헌의 지문을 제거하면 해당 문헌의 모든 로드된 판본이 이후 검색과 근거 확인에서 차단된다. 진행 중 Gemma 요청은 취소하지 않으며 호출 이후 철회가 관측되면 답변과 인용을 폐기한다. 철회된 문헌을 다시 편입하거나 범위를 바꾸려면 새 승인 상태를 검토하고 서버를 재시작한다.

```bash
export FITIF_RAG_FACTORY='reviewed_release:load'
export FITIF_RAG_APPROVALS_FILE='/absolute/path/to/active-approvals.json'
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
./.venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 18052
```
