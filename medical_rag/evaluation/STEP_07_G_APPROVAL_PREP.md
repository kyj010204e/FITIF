# STEP 07-G 승인 준비 및 한영 검색 실증

## W23-01 최종 원문 대조

WHO 2023 노인 신체활동 도구집 물리 19쪽(인쇄 11쪽), `2.1 Educate and encourage`의 오른쪽 단 두 번째 문단을 확인했다. `[1429, 1706)` 277자는 문단 시작부터 끝까지이며, 이어지는 `Action 1`과 세로 표제는 범위 밖이다. 화면 대조에서 문장·문단 혼입 또는 이 문단에 직접 적용되는 별도 크레디트를 발견하지 못했다. 적용 대상은 고령층을 지원하는 의료 인력의 맞춤 상담과 지역사회 자원 연결이다. 임상 운동처방 근거로 분류하지 않는다.

| 항목 | 검증값 |
| --- | --- |
| 원시 페이지 SHA-256 | `4d96f68d74b5e00b541238c101a6dc8b7498e74b22156eb036a16246b92c927f` |
| 범위 SHA-256 | `ae0b1a30529adbace84ad4eae8f891e987f7261549dc81bce2baa74a20d9bc00` |
| 판본·권리 | WHO 2023 영문 전자판 ISBN 978-92-4-007664-8. WHO 출처 표시, 비상업, 동일조건변경허락, 번역 고지와 제3자 권리 예외 유지. |

W23-01은 즉시 승인 **요청 후보**다. 실제 이용은 담당자가 작업별 허용 여부를 확정한 뒤 진행한다. [기존 WHO 승인·권리 기록](WHO_SOURCE_REVIEW.md)

## ADA/EASD 구조화 메타데이터 후보

아래 초안은 `TextReview.medical_context`의 필드에 대응한다. 표시되지 않은 필드는 빈 튜플로 남기며 근거 등급을 임의 부여하지 않는다. 범위와 해시는 기존 검수기록을 사용한다. [ADA/EASD 범위·해시](FIRST_DOCUMENT_REVIEW.md)

| 후보 | 필요한 필드 및 값 |
| --- | --- |
| A26-운동 | `conditions` 제2형 당뇨병. `treatment` 인슐린 사용과 활동의 단계적 증가. `contraindications` 저혈당 병력·중증 합병증 등이 있는 경우 추가 평가. |
| A26-C | `conditions` 제2형 당뇨병. `treatment` CGM, 특히 인슐린 치료군. `limitations` 제한된 효과 크기와 소규모·단기 연구. |
| A26-D | `conditions` 제2형 당뇨병. `treatment` AID, 목표 범위 내 시간, 체중 변화와 병행 관리. `limitations` CGM 단독과 구분하고 저혈당 감소 근거에서 제외. |
| A26-E | `age` 연구별 고령 기준이 다름. `conditions` 노쇠. `comorbidities` 연구별 심부전 등 포함 조건. `limitations` 중증 노쇠 근거 제한. |
| A26-F | `conditions` 제2형 당뇨병. `comorbidities` MASLD/MASH 동반. `limitations` 개인차 및 일반 체중 관리로의 확대 적용 제한. |
| A26-I | `conditions` 제2형 당뇨병과 노쇠. `treatment` 저혈당 위험 약제에 대한 임상 검토. `limitations` 일반 예방 행동과 환자 자가 약제 조절에 적용하지 않음. |

## WHO 나머지 후보

| 후보 | 이번 확인 또는 보류 사유 |
| --- | --- |
| W20-01·02·06·07 | 42쪽 제목이 권고문 앞, 48·56쪽 권고문이 근거 설명 앞에 표시되는 것을 확인했다. 표시 해시와 매핑은 별도이며, 페이지 전체 읽기 순서 승인 및 정규화 표시본의 새 범위 해시 확정 전 보류한다. |
| W20-03·04·05 | 53쪽 제목 순서는 개선됐다. 유산소·근력 범위 일부와 다단 권고 상자의 전체 순서가 미확정이어서 같은 페이지의 균형 범위도 보류한다. |
| W20-08·09 | 62쪽 적용 조건이 권고 구간보다 앞에 있음을 확인했다. W20-09의 `required_evidence`는 W20-08의 문헌·판본·원본 해시·물리 62쪽 `[1529, 1712)`·범위 해시를 지정한다. 두 범위의 승인과 조건 기록이 필요하다. |
| W20-10 | 63쪽 선택 범위의 매핑을 보존했다. 페이지 미매핑 1행 및 금기·복약·기능 조건 검수 전 보류한다. |
| W23-02·03 | 20쪽은 표시와 원시 문자열의 순서 차이 및 인접 제3자 사례 상자, 24쪽은 9자 미매핑과 각주 경계가 남아 보류한다. |

위 범위는 신규 인덱싱하지 않았다. [기존 표시 해시·미매핑 수](STEP_07_F_REEVALUATION.md)

## 로컬 한영 검색 스모크 검증

기존 승인 문단 5개를 대상으로 확인했다. 무확장 한국어 질의는 아래 관련 질의 5개에서 모두 0건이었고, 확장 후 각 쌍의 영문 질의와 동일한 결과 순서를 얻었다. 이 결과는 소규모 동작 검증이다.

| 한국어 질의 | 대응 영어 | 결과 |
| --- | --- | --- |
| 지중해 식단 | Mediterranean | 기존 문단, G |
| 저탄수화물 식단 | low-carbohydrate | A, G, 기존 문단 |
| 행동 목표 | SMART | B |
| 금연 | smoking | H |
| 케톤 식단 | ketogenic | G |
| 우주선 | spaceship | 양쪽 0건 |

합성 테스트에서는 적용 조건과 필수 근거가 검색 결과에 보존되고, 미승인·철회된 연관 근거가 있으면 질의 확장 후에도 결과가 차단되는지 확인했다.

## STEP 07-B~G 커밋 후보

| 구분 | 파일 |
| --- | --- |
| 수집·검수 구현 6개 | `medical_rag/ingestion/`의 `chunker.py`, `medical_context.py`, `parser_profiles.py`, `pdf_layout.py`, `pdf_parser.py`, `review_gate.py` |
| 검색 구현 3개 | `medical_rag/retrieval/`의 `corpus.py`, `pipeline.py`, `query_expansion.py` |
| 테스트 4개 | `medical_rag/tests/`의 `test_layout_context.py`, `test_profile_pdf_parser.py`, `test_query_expansion.py`, `test_reviewed_corpus.py` |
| 검수·승인 문서 6개 | `medical_rag/evaluation/`의 `FIRST_DOCUMENT_PERMISSION.md`, `FIRST_DOCUMENT_REVIEW.md`, `STEP_07_D_REVIEW_BATCH.md`, `STEP_07_F_REEVALUATION.md`, `STEP_07_G_APPROVAL_PREP.md`, `WHO_SOURCE_REVIEW.md` |
| 문헌 관리 3개 | `medical_rag/README.md`, `medical_rag/sources/README.md`, `medical_rag/sources/catalog.json` |
| 개발 문서·초안 4개 | `docs/`의 `DEVELOPMENT_STATUS.md`, `DEV_LOG.md`, `NEXT_TASK.md`, `MEDICAL_SOURCE_PERMISSION_EMAIL_DRAFTS.md` |

합계 26개다. 기존 CGM 테스트, AI 인수인계·중간 경과 문서 및 원본 PDF는 제외한다.
