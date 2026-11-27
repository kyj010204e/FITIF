# STEP 09-C 팀 코드 통합 및 학습 준비

[팀 코드 통합 검토](TEAM_CODE_INTEGRATION_REVIEW.md)를 기준으로 현재 코드와 인터페이스를 대조했다. 아래의 통합·배포 절차는 설계다. 기존 서비스와 RAG 구현을 재사용하며 이번 단계에는 코드 연결, 병합, 서버 실행, GPU 접속, 모델 로드·학습이 포함되지 않는다.

## 현재 채팅 경로

| 항목 | 원격 main의 기존 도구 서버 | 인증된 팀 채팅 프록시 |
| --- | --- | --- |
| 코드 | `llm_app/main.py` | `feature/member-auth`의 `backend/routers/gemma_chat.py` |
| 입력 | `POST /chat`, `{member_id, message}` | Bearer JWT가 필요한 `POST /api/chat`, `{messages: [{role, content}]}`. 1–11개, 각 1–2,500자, 마지막 역할은 user |
| 응답 | `answer`, `tool_calls`, `model`, `elapsed_ms` | `{answer}`. 프런트엔드 `ChatPage`가 사용하는 형식 |
| 환자 도구 | `get_glucose_readings`, `get_patient_record`. 모델이 제시한 ID는 사용하지 않지만 요청 본문의 회원 ID를 사용 | 환자 도구 미연결. JWT 의존성은 인증을 수행하되 현재 핸들러가 회원 정보를 인자로 받지 않음 |
| Ollama | `OLLAMA_URL` 기본 루프백 11435, `LLM_MODEL` 기본 `gemma4:12b`, `LLM_NUM_CTX` 기본 8,192, 선택 `LLM_THINK`. 최대 4단계, 요청 한도 120초 | `FITIF_OLLAMA_URL` 기본 루프백 11434, `FITIF_GEMMA_MODEL` 명시 설정 필요. `num_ctx=4096`, `num_predict=512`, 비스트리밍·생각 끔·`keep_alive=0`, 제한 120초 |

두 경로의 모델 태그와 포트는 코드 기본값이다. 운영에 설치된 모델과 배포 자원은 확인되지 않았다. [기존 도구 서버](https://github.com/kyj010204e/FITIF/blob/d5d7bd14a51af916fe17accc8c999e14a6c820b9/llm_app/main.py) · [인증 채팅 프록시](https://github.com/kyj010204e/FITIF/blob/2ae986ead33d61daaa3afb0cc7e4b3e19efe3257/backend/routers/gemma_chat.py) · [팀 채팅 UI](https://github.com/kyj010204e/FITIF/blob/0b81ed7bc3518197711e0bf7c6c4ec249e11f1e1/frontend/src/pages/ChatPage.tsx)

## 인증된 채팅에 RAG를 연결하는 계약

브라우저는 팀의 기존 `/api/chat`을 그대로 사용한다. 서버에서 인증 회원을 해석한 뒤 현재 질문을 분류한다. 위험 징후 응답은 모델·검색 결과에 앞서 별도 안전 경로에서 처리한다. 일반 의료근거, 환자 기록 조회, 두 가지가 섞인 요청은 경로를 분리한다.

| 경계 | 연결 계약 |
| --- | --- |
| 프런트 → FastAPI | 현재 Bearer와 `messages` 유지. 회원 ID, 환자 조건, 시스템 프롬프트, 근거 또는 모델 주소를 브라우저가 설정하지 못하게 한다. 호환되는 `answer`를 유지하고 `evidence_status`, `citations`, `missing_fields`를 선택 필드로 합의한다. |
| FastAPI → 환자 문맥 | 기존 `get_current_member` 반환값을 핸들러에 주입한다. 인가된 조회가 필요한 경우에만 회원을 키로 최소 필드와 출처·시각을 취득한다. 식별자·원문 의무기록은 RAG에 넘기지 않는다. 당뇨병 유형, 연령·복약 등이 누락되거나 상충하면 미확인으로 전달한다. 질의 의도와 절 분류도 서버가 검증한다. |
| FastAPI → 의료 RAG | 승인된 코퍼스로 `HybridMedicalSearch.search_for_patient(questions, patient, policy=INITIAL_E5_POLICY)`를 호출한다. `EvidenceQuestion`마다 검증된 목적을 사용한다. 승인, 적용 조건과 필수 연관 근거가 모두 유효한 경우에만 증거 묶음을 구성한다. 검수 범위별 `EMBED` 및 지속 저장 승인은 별도 선행 조건이다. |
| RAG → Ollama | 한 절이라도 불충분하면 `insufficient_evidence`와 빈 인용 목록을 반환하고 확인 질문 또는 근거 부족 응답을 사용한다. 검증된 근거는 승인 범위·출처·적용 한계를 유지해 서버가 붙인다. 모델에 전달할 원문·인용은 해당 작업 권한과 목적을 별도 확인한다. JWT·DB 자격증명·내부 회원 ID와 의료 문서 전문은 보내지 않는다. |
| FastAPI → UI | 인용은 서버가 생성한 문헌·판본·DOI/ISBN·물리 페이지·문자 범위·라이선스 링크를 사용한다. `CITE_WITH_ATTRIBUTION`과 필수 연관 근거 권한을 확인한다. 모델이 새로 만든 출처, 허용되지 않은 원문, 판정 로그의 민감 정보를 노출하지 않는다. |

아직 브라우저 기록 저장 정책과 별도의 환자 정보 조회 권한이 확정되지 않았다. 실제 환자 사용 전 공유 기기의 `localStorage`, 서비스 로그, 보존 기간을 팀과 검토한다. 합성 두 회원으로 교차 접근, 인증 만료, 잘못된 audience, 빈 근거, 미승인 인용, 복합 질문의 한 절 미지원, 필수 근거 철회를 통합 검증한다.

### 수정 범위와 코드 재사용

- 인증 진입점은 팀의 `backend/routers/gemma_chat.py`를 유지한다. `backend/routers/auth.py`는 팀의 JWT/리프레시 세션과 로컬 인증 오류 응답 정제를 함께 보존한다. 오래된 `/chat`은 직접 사용자 진입 경로에서 제외하고, 환자 도구의 쿼리와 구조 변환 코드만 인증된 경계 안에서 재사용한다.
- CGM은 `member-auth`의 JWT 보호 `/api/cgm/readings`를 기준으로, `llm_app/glucose_api.py`의 요청자 `member_id` 쿼리와 기존 인증 없는 HTTP 호출을 수정한다. 같은 서비스 안에서는 인가된 회원 문맥을 인자로 전달하는 조회 함수가 우선이다. 별도 서비스가 필요하면 신뢰된 내부 발급자의 짧은 수명·대상 서비스 전용 토큰과 회원·조회 범위 스코프를 사용한다. 브라우저 Bearer는 신뢰·대상 설정을 검증한 경우에만 허용된 백엔드에 전달하며 Ollama에는 전달하지 않는다.
- `llm_app/patient_tools.py`의 처방·진단·CGM 변환은 재사용할 수 있다. 환자 ID를 임의로 받는 엔드포인트의 직접 DB 조회는 인증된 조회 계층으로 옮긴다. 회원과 encounter를 함께 제한하는 테스트, 읽기 전용 DB 권한, 혈당 단위 및 시각·기간 계약을 먼저 검증한다. 문헌 근거와 환자 기록 조회 결과를 같은 인덱스에 넣지 않는다.

## 커밋 기준선과 통합 순서

| 기준 | 확인 |
| --- | --- |
| 로컬 HEAD | `154998f`, 공통 조상 이후 13커밋·114파일 변경. STEP 09 자료는 작업 트리 |
| 원격 main | `d5d7bd1`, 공통 조상 이후 `ab90aa3`, `d5d7bd1` 2커밋·5파일 |
| 공통 조상 | `63a2214` |
| 원격 변경 5개 | `backend/database.py`, `backend/main.py`, `backend/routers/__init__.py`, `backend/routers/glucose.py`, `db/01_extend_team_project_schema.sql` |
| 같은 경로에서 변경 | `backend/database.py` 및 `backend/main.py`. 양쪽 새 `routers/__init__.py`는 동일 내용. 실제 병합 충돌은 실행하지 않아 미확정 |

1. 데이터베이스 담당자와 실제 배포 스키마 및 적용 순서를 확인한다. `cgm_reading_old`, `glucose_reading_manual`, `disease`를 기준 DDL과 대조한다. 연구용 확장 DDL은 API 호환성 확인과 분리한다.
2. 별도 승인된 통합 브랜치에서 main과 로컬 기반을 맞춘 후 인증·혈당 경로를 검토한다. 양쪽 DB 연결과 FastAPI 라우터 조합을 선별한다. 팀 `member-auth`의 보호된 데이터 경로와 `auth-persistence`의 세션 정책을 맞추고, `glucose-visualization`의 프런트와 계약 테스트를 한다. 브랜치별 수동 혈당 패치를 중복 적용하지 않는다.
3. 채팅 프록시 계약을 유지하면서 검수·인가된 RAG 증거를 연결한다. 이후 소규모 합성 통합 검사에서 음성·OCR과 구조화 환자 정보 경계를 확인한다. 기존 미추적 테스트·검수 문서·합성 데이터는 유지한다. [전체 브랜치·중복 경로 비교](TEAM_CODE_INTEGRATION_REVIEW.md)

## Gemma 데이터 형식

| 형식 | 한 레코드 기준 |
| --- | --- |
| 로컬 검수 원본 | 기존 JSONL의 `dialogue_id`, `scenario_group_id`, `split`, `messages`, 기대 안전 행동과 검수 이력을 보존한다. |
| SFT 내보내기 | 승인된 로컬 레코드만 변환한다. 한 줄의 `messages`에 user/assistant 대화를 담고 정확한 체크포인트 토크나이저로 채팅 템플릿을 적용한다. assistant 토큰만 손실에 포함하는 모드는 해당 템플릿의 마스크·종료 토큰을 검증한 뒤 사용한다. 추적 ID·분할·위험 메타데이터는 별도 매니페스트로 보존하고 입력 토큰에 넣지 않는다. |
| 서비스 요청 | `{messages: [... 이전 대화, 마지막 user]}`와 인증 헤더다. 목표 답변·학습 태그·정답 출처·분할·환자 ID는 제거한다. 서버가 시스템 메시지와 허용된 자료를 더한다. |

다중 턴 테스트는 마지막 assistant를 목표 답변으로 분리하고 이전 대화만 서비스 요청으로 사용한다. 11개 메시지·2,500자 제한과 모델별 토큰 길이는 각각 검증한다. 잘림으로 필수 안전 문구가 손실되면 해당 레코드를 보류한다. 평가 그룹과 의료 RAG 질의는 학습에 넣지 않는다. [로컬 200개 스키마와 검수본](GEMMA_SYNTHETIC_DIALOGUE_PLAN.md)

검수본 200개를 메모리에서 투영해 역할·마지막 user·메시지 수·글자 수 조건을 모두 충족함을 확인했다. 팀 서버 호출과 모델별 토큰 길이 검증은 수행하지 않았다.

## RTX 5090 가정의 학습 및 Ollama 배포

RTX 5090 데스크톱 사양의 32 GB GDDR7·Blackwell compute capability 12.0을 참고했다. 팀 STT 기록의 RTX 5090은 학습 서버 자원 확정을 뜻하지 않는다. 실제 OS, GPU 종류·VRAM·드라이버, 예약 가능량, CPU RAM·저장공간, Python과 Ollama 버전, 학습 체크포인트 ID·리비전·라이선스는 미확정이다. [NVIDIA 사양](https://www.nvidia.com/en-us/geforce/graphics-cards/50-series/rtx-5090/)

- 승인 후 학습용 격리 환경에 SM 12.0을 지원하는 PyTorch CUDA 휠과 일치하는 드라이버를 선택한다. CUDA 12.8은 Blackwell 호환을 확인할 수 있는 후보이며, 실제 버전 조합은 해당 시점의 지원표로 확정한다. Transformers·TRL·PEFT·Accelerate·Datasets와 QLoRA용 bitsandbytes의 체크포인트 및 CUDA 호환성을 확인해 버전을 고정한다. 로컬 RAG CPU 가상환경은 유지한다. [PyTorch Blackwell 지원](https://pytorch.org/blog/pytorch-2-7/) · [bitsandbytes 지원표](https://huggingface.co/docs/bitsandbytes/en/installation)
- 소규모 승인 데이터에서 베이스를 먼저 평가한다. BF16 LoRA는 동결 가중치가 들어간 이후에도 활성화·어댑터·옵티마이저 여유가 필요하다. 12B를 가정한 가중치만의 이론값은 BF16 약 24 GB, 4비트 약 6 GB이며 실제 피크가 아니다. VRAM 제약이 크면 NF4 QLoRA, 짧은 컨텍스트, 작은 마이크로 배치와 그래디언트 체크포인팅을 초기 후보로 둔다. 학습 단계에서 GPU 사용량과 안전성을 실측한 뒤 선택한다. [Gemma LoRA·QLoRA 가이드](https://gemma.ai/tuning/qlora/)
- 체크포인트·토크나이저·어댑터 해시와 격리 평가 결과를 보관한다. 목표 Ollama 버전이 해당 Gemma 아키텍처·어댑터를 지원하면 정확히 같은 베이스와 호환되는 `FROM`·`ADAPTER`로 새 로컬 태그를 만든다. 직접 어댑터 방식이 지원되지 않으면 승인된 별도 환경에서 정확한 베이스에 병합한 뒤 호환 변환 도구로 GGUF를 생성하고 양자화 전후를 각각 평가한다.
- 런타임에서는 별도 검증 태그로 `ollama create` 후 루프백에서만 채팅을 확인한다. 학습 환경과 서비스 설정을 분리하고 기존 태그를 롤백용으로 유지한다. 한영 인코딩, 채팅 템플릿, 토큰 경계, 빈 근거·약물 안전과 기존 API를 검증한 후에만 `FITIF_GEMMA_MODEL`을 바꾼다. 이번 단계에서는 이 명령을 실행하지 않았다. [Ollama 가져오기](https://docs.ollama.com/import) · [Modelfile 문서](https://docs.ollama.com/modelfile)

## 의료 문헌 및 합성 대화 품질 점검

- 기존 추출 승인과 원본 해시를 사용해 STEP 09-B의 신규 섹션 9개를 로컬 메모리에서 다시 추출했다. **페이지와 선택 범위 해시 9/9 일치**. 기존 승인 6개와 요청 후보 18개의 상태를 유지했다. [기존 범위](../medical_rag/evaluation/STEP_09_B_REVIEW.md)
- W20-S09-03은 고혈압 환자군 연구 문맥이며 일반 혈압 측정법의 정답 후보에서 제외한다. W23-S09-02는 파트너십 문단의 단 전환 매핑을 확인할 때까지 조건부다. 나머지 7개도 검수 후보 상태를 유지한다. 평가 질의 17개의 기존 앵커와 적용 제한을 유지했고, 실제 골드·권한을 승격하지 않았다.
- 합성 대화 200개와 독립 상황 100개를 검증했다. 분할은 160/20/20이고, 스키마·정규화 대화 중복·분할 간 첫 발화 유사도·PII 형태 검사와 의료 평가 문구의 정확 일치 검사에 통과했다. 긴급 20건에 119 안내, 복약 20건에 처방 기관·의료진·약국·약사 확인 안내가 확인됐다. 자동 검사와 검수 기록은 독립 임상 검수를 대체할 수 없다.
- 정규화한 동일 assistant 후속 답변 3종이 분할에 걸쳐 나타났다. 전체 대화나 상황 그룹의 중복은 검출되지 않았으나, 안전 문구의 암기에 의해 평가가 낙관적일 수 있다. 독립 검수 때 후속 응답을 상황별로 다양화하거나 해당 응답을 별도 집계할지를 결정하기 전까지 학습용 승격을 보류한다. 기존 JSONL은 변경하지 않았다.
