# 개발 재개 지점

- 마지막 완료 기준선은 **STEP 02-C-1** 의료 RAG 로컬 커밋 `630ad246e94f6fafe1fb7374e6c4375c42ed5666`이다.
- **STEP 02-C-2** 관리 문서 작성 및 검토 완료. 문서는 미추적 상태로 작성됐으며 커밋은 미수행이다.
- 다음 기능 개발은 별도 승인 후 **STEP 03** 신규 `ScopedUsagePermission`을 기존 RAG 파이프라인에 연결하는 작업이다. 구현 방법은 실제 코드를 재확인한 뒤 확정한다.

## STEP 03 검토 대상과 목표

- 수집·검수 [review_gate.py](../medical_rag/ingestion/review_gate.py), [chunker.py](../medical_rag/ingestion/chunker.py)
- 검색 [keyword_search.py](../medical_rag/retrieval/keyword_search.py), [pipeline.py](../medical_rag/retrieval/pipeline.py)
- 회귀 [test_pipeline.py](../medical_rag/tests/test_pipeline.py), [test_scoped_usage_permission.py](../medical_rag/tests/test_scoped_usage_permission.py)

청킹과 BM25 검색 권한을 각각 검사한다. 문헌 ID·DOI·판본·파일 해시·페이지·범위·승인 근거를 대조하고 전체 허용 범위 원문의 해시를 재검증한다. 미승인 영역을 차단하고 레거시 권한만으로 신규 경로를 승인하지 않는다. 권한 변경·철회 시 결과 무효화 방식을 검토하고 합성 통합 테스트로 검증한다. STEP 02-C-2에서 STEP 03 코드는 변경하지 않았다.

## 보류

CGM 인가 개선과 기존 미추적 테스트, AI 인수인계 문서 공개 범위, 실제 문헌 이용권한 승인, GPU·Gemma 학습 환경 구성, GitHub push는 별도 작업이다. [로드맵](ROADMAP.md)에 단계별 완료 기준을 기록한다.
