# FITIF 작업 지침

- 사용자 승인 범위에서 단계별로 진행한다. 시작 전에 Git 브랜치와 변경사항, 작업 목적과 변경 대상 파일을 확인한다. API·클래스·파일은 실제 소스에서 확인한다.
- 재개 시 [다음 작업](docs/NEXT_TASK.md), [프로젝트 개요](docs/PROJECT_CONTEXT.md), [개발 상태](docs/DEVELOPMENT_STATUS.md), [로드맵](docs/ROADMAP.md), [기술 결정](docs/DECISIONS.md), [개발 이력](docs/DEV_LOG.md)을 읽는다. 문서와 코드가 다르면 실제 상태를 확인해 차이를 보고한다.
- 현재 단계의 기능만 구현하고 변경 이유, 주요 함수, 실행 방법을 한국어로 설명한다. 실패와 결함을 보고하며 테스트를 임의 삭제·완화·건너뛰지 않는다. 승인받지 않은 자동 복구를 금지한다. 완료 보고 후 다음 단계를 임의로 진행하지 않는다.
- 종료 시 개발 기록 갱신 필요성을 보고한다. 문서 갱신은 개별 작업의 허용 범위에 포함된 경우에만 수행한다.

## Git Worktree

개발 경로는 `C:\FITIF_Work`, 원본 저장소 및 main 작업 경로는 `C:\FITIF_Team`이다. Worktree 관리 경로는 `C:\FITIF_Team\.git\worktrees\FITIF_Work`, 공통 관리 경로는 `C:\FITIF_Team\.git`이다.

Codex에서 `fatal: Unable to create 'C:/FITIF_Team/.git/worktrees/FITIF_Work/index.lock': Permission denied`가 발생했고 사용자가 같은 Worktree의 Windows PowerShell에서 스테이징과 커밋에 성공했다. Codex 실행 권한 제한이 유력하지만 내부 권한 설정은 미확인이다.

Codex는 코드·문서·테스트와 읽기 전용 Git 검사를 맡는다. Git add·commit·push는 사용자가 별도로 승인하고 Windows PowerShell에서 수행한다. 원격 통신에는 명시적 승인이 필요하다. 승인된 개별 파일만 스테이징하고 `git add .` 및 `git add -A`는 피한다. Git 이력 강제 변경, Worktree 재생성, Windows ACL 및 샌드박스 설정의 임의 변경을 금지한다.

## 문헌 권한 및 환자 안전

메타데이터 등록, 원문 품질 검수, 이용권한은 별개다. `extract_local`, `chunk_local`, `search_bm25_local`, `embed`, `send_to_external_api`, `train_model`, `fine_tune_lora`, `fine_tune_qlora`, `cite_with_attribution`은 각각 독립 승인 대상이다. 권한을 임의 승인하지 않는다. 문헌 ID·DOI·판본·파일 SHA-256·페이지·문자 범위·원문 해시·근거를 확인한다.

테스트는 합성 자료로 수행한다. 승인 없이 환자 정보나 문헌을 외부 API로 보내지 않는다. 개인정보와 학습 데이터를 분리하고 실제 환자 기록을 모델 가중치에 저장하지 않는다. 위험 상황의 의료 안전성을 우선 검증한다. 자동 진단이나 임의 약물 용량 변경을 서비스 기능으로 가정하지 않는다. 환자별 접근 인가 해결 전 실제 환자 데이터 연결 및 외부 배포를 금지한다.

모델 다운로드·가중치 로드, GPU 서버 연결·CUDA 초기화, PyTorch 등 학습 패키지 설치, Gemma 추론·학습, LoRA·QLoRA 학습 및 실제 데이터셋 생성·처리는 명시적 승인 전까지 보류한다.
