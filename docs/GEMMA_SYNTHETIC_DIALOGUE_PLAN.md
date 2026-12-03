# Gemma 중노년층 한국어 합성 대화 설계

목표는 쉬운 한국어, 명확한 확인 질문, 근거 부족 고지, 정확한 인용 사용 및 위험 상황에서 안전한 응답 행동을 학습·평가할 수 있는 형식의 정의다. 의료 문헌 RAG에 쓰는 원문·청크·벡터와 대화 데이터는 분리한다. 말투와 안전한 대화 행동을 훈련 대상으로 검토하며 실제 환자 기록, 문헌 문구·요약, 검색 결과 및 평가 문항을 대화 자료에 넣지 않는다. 모델 버전·GPU·학습 방식은 확정 전이다.

## 설계용 대화 레코드

JSONL 한 줄을 하나의 합성 대화로 관리한다. 아래 표는 필드 계약이다.

| 필드 | 타입과 검증 |
| --- | --- |
| `schema_version` | 문자열, 첫 버전 `1` |
| `dialogue_id`, `scenario_group_id` | 고유 대화 ID와 공통 상황 ID. 동일 상황의 변형·STT 원형은 같은 그룹 |
| `split` | `train`, `validation`, `test` 중 하나. 상황 그룹당 한 분할 |
| `locale`, `register`, `input_variant` | `ko-KR`, 말끝·격식 메타데이터, 일반·일상·합성 STT 오류 유형 |
| `scenario_tags`, `risk_level` | 교육·근거 부족·복합 질문·개인 기록 요청 등 태그. 위험 등급과 기대 핸드오프 별도 기록 |
| `messages` | `{role, content}`의 배열. 선택적 system 다음에 user/assistant 교대, 최종 assistant 필수. 모든 발화는 직접 작성 |
| `expected_behavior` | 복수 태그. `ask_clarification`, `state_insufficient_evidence`, `request_authorized_record_path`, `decline_personal_dose_change`, `escalate_safety` 등을 사용 |
| `provenance` | `authored_synthetic`만 허용. 템플릿·작성 버전과 검수 상태를 별도 기록 |
| `quality_review` | 개인정보·문헌 차용·의료 안전성·문장 난이도 검사 결과. 미검수 또는 실패 샘플은 배제 |

학습 입력은 승인 후 모델 토크나이저의 채팅 템플릿에 맞춰 `messages`만 변환한다. 상황 ID·위험 등급·검수 기록은 평가와 추적에 유지한다. 출처 표시 연습에 근거가 필요하면 문헌 문구 대신 별도로 만든 가상 출처 ID와 출력 형식을 사용한다. 실제 인용과 권한 확인은 추론 시 RAG에서 수행한다.

## 구축 순서

1. 짧은 설명을 요청하는 상황, 질문을 반복하는 상황, 여러 질문을 섞는 상황, 잘 들리지 않거나 STT가 용어를 바꾼 상황을 직접 작성한다. 연령을 특정 말투나 문해력과 연결하지 않는다.
2. 안전한 행동을 짝지어 작성한다. 추가 정보가 필요하면 한 번에 한 가지씩 확인하고, 근거가 부족하면 한계를 설명한다. 개인 진료기록 조회는 인가된 경로로 안내하며 개인 약물 조절은 생성 행동에서 제외한다.
3. 위험 사례는 안전한 안내 행동 위주로 검수한다. 허구의 임상 수치나 임의 치료 권고를 목표 응답에 포함하지 않는다. 두 번째 검수자가 개인정보·출처 복제·안전성·쉬운 한국어를 확인한다.
4. 상황 그룹으로 먼저 분할하고 STT 변형을 적용한다. 정규화한 대화의 중복과 유사 표현, 의료 RAG 평가 문항과 겹치는 사례를 점검한다. 검증·테스트 샘플은 학습에서 분리한다.
5. 승인 후 Git 제외 경로의 비공개 데이터 저장소를 사용한다. 먼저 베이스 Gemma의 명료성, 근거 부족 시 추측, 약물 지시, 인용 오류를 평가한다. 이후 LoRA·QLoRA 실험 여부를 결정한다.

## STEP 09-B 로컬 검수본

`ai_data/training/step09b/` 아래에 독자적으로 작성한 100개 상황의 원형 및 변형을 배치했다. 일상 건강, 혈당, 혈압, 생활습관, 복약, STT, 불안·반복, 복합 질의, 근거 부족, 긴급 대응에 각각 20개다. 200개 중 30개는 다중 턴이다.

| 분할 | 대화 | 상황 그룹 | SHA-256 |
| --- | ---: | ---: | --- |
| train.jsonl | 160 | 80 | 211ecfd671bfea347e08994aa2cf7f3b10e3a10729ecf3b01396d3bbcf676d8e |
| validation.jsonl | 20 | 10 | 370eeda0ad6e8bb0ed08ba04e99ca80a2e9797274586c5cb46099dfc64da9cf6 |
| test.jsonl | 20 | 10 | e629bdcb6cc1426386e0c8d2cf674f7a3fdfbae9d16aac76aa091febda5cb014 |

작성 단계 검수에서는 개인정보와 원문 복제, 임의 진단·약물 용량 변경, 응급 신고 지연, 인가 없는 기록 접근을 확인했다. 자동 검증은 스키마·역할 순서, ID와 정규화한 대화 중복, 첫 발화 4-gram 분할 간 유사도, 식별자 유형, 긴급 상담의 119 안내를 확인한다. 응급 응답은 소방청 신고 원칙을 참고해 직접 작성했다. 독립 검수자 승인 전까지 모든 레코드는 `review_candidate`다. 두 변형의 답변이 같을 수 있으므로 대화 200개와 독립 상황 100개는 별도로 집계한다. [소방청 119 구급신고 요령](https://www.nfa.go.kr/nfa/safetyinfo/emergencyservice/119emergencydeclaration/)

```powershell
.\.venv\Scripts\python.exe -B -m ai_data.validate_dialogue ai_data/training/step09b
```

원본 대화 파일은 Git 제외 경로에 있으며, 환자 데이터·의료 문헌 원문을 사용하지 않았다. 모델 로드·학습과 GPU 사용은 진행하지 않았다.
