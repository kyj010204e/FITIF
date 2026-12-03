# STEP 14-A 팀 코드 통합 검토

비교 기준은 로컬 feature/fitif-app-integration의 8233c9c와 원격 main의 f07366b8bcb840a4df0229dfac0aa407327d9bca다. 공통 조상은 63a2214이며 고유 커밋은 로컬 17개, 원격 3개다. 원격 HEAD 목록을 조회하고 origin/main만 갱신했다. 비교한 팀 기능 브랜치의 원격 tip은 로컬 추적 ref와 일치했다. [기존 팀 검토](TEAM_CODE_INTEGRATION_REVIEW.md) 당시 main d5d7bd1에서 신장 연구용 SQL 한 파일이 바뀌었다. [원격 main 스냅샷](https://github.com/kyj010204e/FITIF/tree/f07366b8bcb840a4df0229dfac0aa407327d9bca)

| 기능 | 코드에서 확인한 상태 | 통합 조건 |
| --- | --- | --- |
| 로그인 | 로컬 JWT·CGM·채팅 인가 테스트가 있다. 팀 auth-persistence에는 HttpOnly 리프레시 쿠키와 /me·/refresh·/logout이 있다. | 갱신·로그아웃·만료 후 접근과 오류 형식을 두 합성 회원으로 검증한다. |
| 혈당 | main의 수동 혈당 GET/POST와 CGM GET은 요청 회원 ID를 받는다. 로컬 CGM은 JWT 회원과 요청 대상의 일치를 요구한다. 로컬 CGM 클라이언트는 Bearer를 전달하고 응답 소유자를 확인한다. 로컬 프런트의 수동 GET/POST/PUT/DELETE 호출에 대응하는 수동 라우터는 로컬 앱에 등록되지 않았다. 팀 member-auth의 수정·삭제는 인증 의존성을 사용한다. | 수동 라우터를 선별 통합하고 인증 주체를 서버에서 결정한다. |
| 혈압·종단 기록 | 공용 vital_sign에는 수축기·이완기 컬럼이 있다. 확인한 main·로컬 라우터에는 혈압 CRUD가 없다. 최신 연구 SQL은 약물 분류·상한, 신장 마트 종합 컬럼을 추가하고 f3_tir_below_range를 f3_tir_out_rate로 바꾼다. | CREATE TABLE IF NOT EXISTS로 기존 테이블의 컬럼 변경을 적용할 수 없다. 지표 이름·의미와 타깃 정의를 합의하고 증분 마이그레이션을 검증한다. 연구 마트를 서비스 처방 판단에 연결하는 작업은 별도다. |
| OCR | 팀 feat/ocr에는 독립 도구, member-auth에는 JWT 보호 OCR 프록시와 문서 API가 있다. 로컬 구형 저장 라우터에는 X-Member-Id가 남아 있다. | 공개 진입점에서 JWT 소유권을 확인하고, 사용자가 검토한 항목만 저장한다. OCR의 서비스 간 전달과 보관 조건을 확인한다. |
| STT·TTS | 팀 UI에 브라우저 SpeechRecognition·SpeechSynthesis와 localStorage가 있다. 별도 STT 브랜치에 Whisper/Gemma 벤치마크가 있다. 배포 STT·TTS 서버 API와 최신 운영 성능은 확인하지 못했다. | 오디오 처리 위치, 대화 보관·동의 범위를 합의한다. 쓰기 전 숫자·단위·부정·자기 수정을 확인한다. |
| 채팅·RAG·Gemma | [로컬 채팅](../backend/routers/gemma_chat.py)은 JWT, 승인 근거, DOI/ISBN·페이지·문자 범위와 출처를 보존한다. ChatKnowledge가 미구성되거나 근거가 부족하면 답변을 제한한다. [환자 문맥](../backend/patient_context.py)은 출생연도로 계산한 연령 범위만 사용한다. 팀 채팅·기존 환자 도구는 다른 응답 계약과 자체 DB 조회가 있다. | 팀 UI와 evidence_status·citations·missing_fields를 합의한다. 인증된 환자의 인가 범위 내 최소 구조화 조회만 연결하고 출처·도구 응답을 검증한다. |

[main 수동 혈당](https://github.com/kyj010204e/FITIF/blob/f07366b8bcb840a4df0229dfac0aa407327d9bca/backend/routers/glucose.py) · [연구 SQL](https://github.com/kyj010204e/FITIF/blob/f07366b8bcb840a4df0229dfac0aa407327d9bca/db/01_extend_team_project_schema.sql) · [팀 채팅 UI](https://github.com/kyj010204e/FITIF/blob/0b81ed7bc3518197711e0bf7c6c4ec249e11f1e1/frontend/src/pages/ChatPage.tsx) · [STT 벤치마크](https://github.com/kyj010204e/FITIF/blob/92bb86fec4ad37d099e9b75334341dc61dcba799/benchmarks/stt/README.md)

## 중첩 변경 및 기존 문서와의 차이

공통 조상 대비 양쪽에서 바뀌고 현재 내용이 다른 경로는 main 2개(backend/database.py와 backend/main.py), member-auth 5개(backend/routers/gemma_chat.py 포함), auth-persistence 12개, glucose-visualization 10개다. STT 벤치마크와 독립 OCR 브랜치는 경로 중첩 0개다. 이는 병합 충돌 확정 수가 아니다. 경로가 분리돼도 인증·입출력·의존성과 배포 환경이 충돌할 수 있다.

기존 팀 문서의 CGM Bearer 미전달, 인가 실패, 로컬 대화 200개는 당시 기록이다. 현재 로컬에는 Bearer 전달과 응답 소유자 검증이 있고 합성 검수는 960개를 기준으로 한다. 원격 main과 회원 ID 계약 차이는 남아 있다. 운영 DB나 서비스 배포 상태는 확인하지 않았다. 기존 미추적 팀 공유 문서 2개는 보존했다.

기존 경과 보고의 207개 테스트와 GPU 미확정 표기도 작성 시점의 상태다. 이후 STEP 10-E 비의료 GPU 파일럿의 작업자 실측 기록과 STEP 11-F2 실행서가 추가됐다. 현재 GPU 사용 가능 여부와 본학습 실행 상태는 별개다. [파일럿 기록](STEP_10_E_GPU_PILOT_RESULTS.md) · [학습 직전 검증 절차](STEP_11_F2_EXECUTION_AND_COMMIT.md)

## 다음 구현 우선순위

1. 인증과 도구의 환자 경계부터 통합한다. 채팅·CGM·수동 혈당·OCR에서 사용자 인가와 소유자 검증을 공통화하고 만료, 교차 회원, 서비스 실패를 합성 환자로 검증한다.
2. 종단 건강기록에 읽기 전용 조회 계약을 정한다. 시각·단위·출처·측정 방법·가용 시각을 보존하고 CGM과 수동 혈당을 분리한다. 혈압·검사·복약의 마이그레이션과 정정 정책은 DB 담당자와 확인한다.
3. 채팅의 부족 상태·출처 필드와 최소 환자 문맥을 팀 UI에 연결한다. 임의 도구 실행을 막고 승인된 의료 근거에 적용 조건·만료 검사를 유지한다. 환자 기록은 의료 문헌 인덱스나 학습 데이터에 넣지 않는다.
4. 음성 및 OCR 흐름에서 수치·단위·부정 오류, 사용자 확인 후 저장, 공유 기기의 대화 보관 정책을 검증한다.

실제 환자 데이터·DB·운영 서버 호출, 병합·커밋·푸시는 수행하지 않았다.
