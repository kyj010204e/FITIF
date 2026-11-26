# 회귀 테스트

STEP 04-B 기준선 148개에 수집 계층 테스트 14개와 수집 결과를 사용하는 검색 통합 테스트 4개를 추가했다. STEP 05-D-2 독립 검증에서 **전체 166개가 통과**했고 실패·오류·건너뜀은 각각 0개였다.

[수집 테스트](test_source_intake.py)는 합성 PDF로 승인과 원본 해시 대조, 파일 교체 후 동일 바이트 파싱, 크기 제한 및 만료 경계를 검증한다. 결정론적 합성 시계로 진입 시 만료, 읽기·해시 계산 중 만료, 만료 시각과 정확히 같은 경계, 두 검사에서 권한이 유효한 경우를 확인한다. [검색 통합 테스트](test_pipeline.py)는 수집 결과의 독립 해시, 검수와 작업별 권한 분리, 검색 결과의 출처 추적을 검증한다.

테스트에는 합성 문자열과 합성 PDF만 사용한다. 실제 의료 PDF와 환자 데이터를 사용하지 않으며 모델 서버나 실제 DB에 의존하지 않는다.

저장소 루트의 PowerShell에서 실행한다.

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s medical_rag/tests -p "test_source_intake.py" -v
.\.venv\Scripts\python.exe -B -m unittest discover -s medical_rag/tests -p "test_*.py" -v
```
