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
| STEP 02-C-3 | 관리 문서 7개를 로컬 커밋 `31e3dc6f605b137d40fa84856ea377d894fe6ab0`에 기록. |
| STEP 03-A | 권한 모델과 기존 RAG 파이프라인을 읽기 전용으로 분석하고 scoped 통합 설계 확정. |
| STEP 03-B | scoped 파이프라인 구현. 기존 128개에 통합 테스트 12개를 추가해 합성 테스트 140개 통과. |
| STEP 04 | 독립 검증에서 140개 통과. 별도 합성 검사에서 무효화 후 구축 재게시(High)와 공백 제거로 인한 결합 토큰(Medium) 재현. |
| STEP 04-A | 구축 세대 관리와 원문 렌더링 대조로 두 결함 보완. 회귀 테스트 8개 추가. |
| STEP 04-B | 독립 재검증에서 파이프라인 40개와 전체 의료 RAG 148개 통과. 실패·오류·건너뜀 각 0개. 추가 결함 미재현. |
| STEP 04-C | 구현 기록을 문서 6개에 반영하고 Python 3개를 포함한 커밋 후보 9개 검토. 구현 커밋은 미수행. |

두 기준선 커밋은 로컬에 보존됐다. 해당 작업에서 GitHub로 push하지 않았다.
