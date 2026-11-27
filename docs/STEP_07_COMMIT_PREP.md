# STEP 07 로컬 커밋 준비

기준 브랜치는 `feature/fitif-app-integration`, 기준 HEAD는 `a324ab0`이다. 후보 28개는 STEP 07-A~H의 구현, 테스트, 카탈로그 및 개발 기록이다. 원본 PDF, CGM 테스트, 기존 AI 인수인계 및 중간 경과 보고서는 후보에서 제외한다. 이 명령은 사용자가 Windows PowerShell에서 실행할 로컬 커밋용이다.

```powershell
$fitifRoot = 'C:\FITIF_Work'
$fitifStep07Files = @(
    'docs/DEVELOPMENT_STATUS.md'
    'docs/DEV_LOG.md'
    'docs/MEDICAL_SOURCE_PERMISSION_EMAIL_DRAFTS.md'
    'docs/NEXT_TASK.md'
    'docs/STEP_07_COMMIT_PREP.md'
    'medical_rag/README.md'
    'medical_rag/evaluation/FIRST_DOCUMENT_PERMISSION.md'
    'medical_rag/evaluation/FIRST_DOCUMENT_REVIEW.md'
    'medical_rag/evaluation/STEP_07_D_REVIEW_BATCH.md'
    'medical_rag/evaluation/STEP_07_F_REEVALUATION.md'
    'medical_rag/evaluation/STEP_07_G_APPROVAL_PREP.md'
    'medical_rag/evaluation/WHO_SOURCE_REVIEW.md'
    'medical_rag/ingestion/chunker.py'
    'medical_rag/ingestion/medical_context.py'
    'medical_rag/ingestion/parser_profiles.py'
    'medical_rag/ingestion/pdf_layout.py'
    'medical_rag/ingestion/pdf_parser.py'
    'medical_rag/ingestion/review_gate.py'
    'medical_rag/retrieval/corpus.py'
    'medical_rag/retrieval/pipeline.py'
    'medical_rag/retrieval/query_expansion.py'
    'medical_rag/sources/README.md'
    'medical_rag/sources/catalog.json'
    'medical_rag/tests/test_layout_context.py'
    'medical_rag/tests/test_profile_pdf_parser.py'
    'medical_rag/tests/test_query_expansion.py'
    'medical_rag/tests/test_reviewed_corpus.py'
    'medical_rag/tests/test_timed_usage_and_candidate_context.py'
)

$fitifBranch = git -C $fitifRoot branch --show-current
if ($LASTEXITCODE -ne 0 -or $fitifBranch -ne 'feature/fitif-app-integration') {
    throw '예상 브랜치와 다릅니다.'
}
$fitifHead = git -C $fitifRoot rev-parse HEAD
if ($LASTEXITCODE -ne 0 -or $fitifHead -notlike 'a324ab0*') {
    throw '예상 기준 커밋과 다릅니다.'
}
$fitifStaged = @(git -C $fitifRoot diff --cached --name-only)
if ($LASTEXITCODE -ne 0 -or $fitifStaged.Count -ne 0) {
    throw '기존 스테이징이 비어 있는지 확인하세요.'
}

git -C $fitifRoot add -- @fitifStep07Files
if ($LASTEXITCODE -ne 0) { throw 'git add 실패' }

$fitifStaged = @(git -C $fitifRoot diff --cached --name-only)
if ($LASTEXITCODE -ne 0 -or $fitifStaged.Count -ne 28 -or
    (Compare-Object -ReferenceObject $fitifStep07Files -DifferenceObject $fitifStaged)) {
    throw '스테이징 목록이 승인된 후보 28개와 일치하지 않습니다.'
}
git -C $fitifRoot diff --cached --check
if ($LASTEXITCODE -ne 0) { throw '스테이징 diff 검사 실패' }
git -C $fitifRoot commit -m 'feat: add reviewed multilingual medical RAG corpus'
```
