# 개발 이력 — 2026-11-26

| 단계 | 기록 |
| --- | --- |
| 복원·STEP 00 | 개발 대화 삭제 후 저장소·코드·문서 기준으로 읽기 전용 감사 수행. |
| STEP 01 | 합성 RAG 테스트 128개 전체 통과. |
| STEP 02 | Git 등록 후보 24개 파일의 민감정보 및 보호 경로 검토. |
| STEP 02-A | 루트 Git 제외 규칙 보완. 가상 경로 61개 검사 통과. |
| STEP 02-B | RAG requirements와 README 정리. 기존 환경에서 128개 재통과. |
| STEP 02-C-1 작성자 확인 | 로컬 작성자 설정 누락으로 일시 중단. 사용자 설정 후 작성자와 커미터 식별 검사 통과. |
| STEP 02-C-1 Worktree 대응 | Codex에서 `index.lock` 쓰기 권한 오류. 사용자가 Windows PowerShell에서 선택적 스테이징과 커밋 수행. |
| STEP 02-C-1 첫 커밋 | `8ec605d6998681946d46681b5c4c0350097052a3` — `chore: protect sensitive data and generated AI artifacts`. 루트 Git 제외 규칙 49줄 추가. |
| STEP 02-C-1 두 번째 커밋 | 승인된 RAG 파일 23개를 읽기 전용 검사 후 커밋. `630ad246e94f6fafe1fb7374e6c4375c42ed5666` — `feat: add medical RAG baseline and scoped usage permissions`. 2,861줄 추가. |
| STEP 02-C-2 | 개발 관리 문서 7개 작성 및 검토. 문서 커밋은 수행하지 않음. |

두 기준선 커밋은 로컬에 보존됐다. 해당 작업에서 GitHub로 push하지 않았다.
