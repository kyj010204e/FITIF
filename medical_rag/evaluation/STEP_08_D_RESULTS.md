# STEP 08-D 검색 설정 선택 및 독립 검증

## 설정 고정

STEP 08-C에서 검증한 E5-small 리비전과 CPU 가상환경을 재사용했다. 기존 문서 24개·질의 56개에서 코사인 하한 0.80–0.85, BM25 대비 벡터 가중치 0.5·1·2, BM25 단독 후보 차단 또는 BM25 점수 4·6·8 이상 허용을 비교했다. 무관 질의 반환이 2/8 이하인 설정에서 Recall@5, nDCG@5, 낮은 오검색 순서로 선택했다. BM25 원점수는 코퍼스에 따라 달라지므로 후보 임계값의 전이를 가정하지 않는다.

| 기존 세트 설정 | Recall@5 | MRR | nDCG@5 | 무관 반환 |
| --- | ---: | ---: | ---: | ---: |
| E5 단독, 0.80 | 0.750 | 0.903 | 0.749 | 5/8 |
| E5 단독, 0.82 | 0.646 | 0.877 | 0.670 | 2/8 |
| E5 단독, 0.85 | 0.365 | 0.674 | 0.430 | 0/8 |
| 기본 RRF, 0.80, BM25 단독 허용 | 0.750 | 0.909 | 0.735 | 7/8 |
| 고정 RRF, 0.82, 1:1, BM25 단독 차단 | 0.646 | 0.901 | 0.679 | 2/8 |
| RRF, 0.85, 1:1, BM25 단독 점수 8 이상 허용 | 0.365 | 0.688 | 0.436 | 0/8 |

기존 세트에서 선택한 [정책](../retrieval/evidence_policy.py)을 독립 평가 전에 고정했다. SHA-256은 `1623683df25abc451a63ebf4357b661cb55947aab8e06c4a5b5acd784c50de22`다. RRF는 상수 60과 후보 깊이 20으로 평가했다. 벡터 하한을 통과한 후보만 반환 대상이며 BM25는 해당 후보의 순위에 기여한다.

## 독립 한영 결과

[독립 세트](independent_search_data.py)는 가상 안내문 16개, 한국어 16개·영어 16개 질의로 구성했다. 중노년층 일상 표현, 모사한 STT 오류, 사전 분리된 복합 질문, 표면적으로 유사하나 적용 범위가 다른 근거, 무관 질의를 포함한다. 문헌·질의 문구는 튜닝 세트와 다르다. 실제 의료 원문·환자 데이터·음성 기록을 사용하지 않았다.

| 검색 방식 | Recall@1 / 3 / 5 | MRR | nDCG@5 | 정답 없는 질의 반환 | 평균 / P95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| BM25 | 0.288 / 0.425 / 0.438 | 0.775 | 0.483 | 10/12 | 0.09 / 0.15 ms |
| E5 단독, 0.80 | 0.363 / 0.463 / 0.488 | 0.900 | 0.557 | 6/12 | 14.61 / 22.05 ms |
| 기본 RRF, 0.80 | 0.363 / 0.450 / 0.475 | 0.900 | 0.544 | 10/12 | 13.12 / 22.19 ms |
| 고정 RRF, 0.82 | 0.363 / 0.488 / 0.500 | 0.900 | 0.573 | 6/12 | 13.72 / 21.45 ms |

| 방식 | 한국어 Recall@5 / MRR / nDCG@5 | 영어 Recall@5 / MRR / nDCG@5 | 한국어·영어 오반환 |
| --- | ---: | ---: | ---: |
| BM25 | 0.400 / 0.650 / 0.425 | 0.475 / 0.900 / 0.540 | 4/6 · 6/6 |
| E5 단독 | 0.475 / 0.850 / 0.526 | 0.500 / 0.950 / 0.587 | 3/6 · 3/6 |
| 기본 RRF | 0.475 / 0.850 / 0.526 | 0.475 / 0.950 / 0.563 | 4/6 · 6/6 |
| 고정 RRF | 0.500 / 0.850 / 0.550 | 0.500 / 0.950 / 0.595 | 3/6 · 3/6 |

고정 RRF는 일반 무관 0/4, 한 절이 미지원인 복합 질의 0/2, 문맥이 맞지 않는 근거 6/6을 반환했다. 적용 대상과 부정 표현을 검색 점수만으로 판별하기에는 부족하다. 독립 결과를 보고 설정을 변경하지 않았다. 지연은 CPU 4스레드에서 토큰화와 질의 임베딩을 포함한 순차 측정이다. 평가는 절별 상위 5개를 연결하고 중복을 제거했으며, MRR은 연결된 결과 순위를 기준으로 한다. 아래의 별도 적용 조건 판정은 평가 점수에 포함하지 않았다.

## Gemma 전달 계약과 배포 보류

`HybridMedicalSearch.search_for_generation(clauses, policy=INITIAL_E5_POLICY, is_applicable=...)`에서 호출자가 질문의 절과 신뢰된 적용 가능성 판정을 제공한다. 모든 절에 정확히 `True`로 판정된 근거가 있어야 `evidence_found`를 반환한다. 근거가 없거나, 입력 토큰 한도를 초과하거나, 권한·필수 연관 근거 재확인에서 탈락하면 `insufficient_evidence`와 빈 `hits`를 반환한다. 반환된 근거에는 출처·페이지·문자 범위, 의료 적용 조건 및 필수 연관 근거가 포함된다. 기존 BM25 API는 그대로 유지된다.

운영 적용에는 실제 적용 조건 판정기, 복합 질문 분리와 평가, Gemma 쪽의 빈 근거 처리, 문헌 범위별 `EMBED` 승인이 필요하다. 모델이나 검색 결과의 서비스 연동은 보류했다. 기존 250개와 신규 7개를 합한 회귀 테스트 257개가 모두 통과했다. 기존 실제 E5 오프라인 통합 테스트도 실행했다.

## STEP 08 커밋 후보

HEAD `d15f98c` 기준이다. 다음 21개 파일을 하나의 변경 범위로 검토했다.

- 관리 문서 및 초안: `docs/DECISIONS.md`, `docs/DEVELOPMENT_STATUS.md`, `docs/DEV_LOG.md`, `docs/MEDICAL_SOURCE_PERMISSION_EMAIL_DRAFTS.md`, `docs/NEXT_TASK.md`, `docs/ROADMAP.md`, `medical_rag/README.md`.
- 검색·권한 연결: `medical_rag/retrieval/corpus.py`, `medical_rag/retrieval/pipeline.py`, `medical_rag/retrieval/e5_embedder.py`, `medical_rag/retrieval/embeddings.py`, `medical_rag/retrieval/evidence_policy.py`, `medical_rag/retrieval/hybrid_search.py`.
- 평가 및 테스트: `medical_rag/evaluation/STEP_08_C_RESULTS.md`, `medical_rag/evaluation/STEP_08_D_RESULTS.md`, `medical_rag/evaluation/search_benchmark.py`, `medical_rag/evaluation/evidence_benchmark.py`, `medical_rag/evaluation/synthetic_search_data.py`, `medical_rag/evaluation/independent_search_data.py`, `medical_rag/tests/test_e5_benchmark.py`, `medical_rag/tests/test_hybrid_search.py`.

기존 CGM 미추적 테스트, AI 인수인계·경과 보고서, 원본 PDF, 모델과 캐시는 별도 범위다.
