# STEP 10-E QLoRA 파일럿 결과

2026-11-30 KST, 작업자 제공 서버 실행 기록. STEP 10의 비의료 환경 파일럿을 완료했다. 이번 로컬 반영에서 서버에 다시 접속하거나 서버 산출물을 복사하지 않았다.

## 성공 환경

| 항목 | 실측 |
| --- | --- |
| 서버 | `server301`, Ubuntu 24.04.4 LTS, NVIDIA Driver 595.99.02 |
| 실행 자원 | RTX 5090 물리 GPU 1번 |
| 작업 경로 | `/home/fitif/FITIF_GEMMA_TRAIN` |
| Python과 환경 | uv 0.13.10, uv 관리형 Python 3.12.3, `.venv-managed` |
| CUDA 패키지 | PyTorch 2.10.0+cu128, torchvision 0.25.0+cu128, Triton 3.6.0, bitsandbytes 0.50.2 |
| 학습 패키지 | Transformers 5.10.0, PEFT 0.22.0, TRL 1.19.0 |
| Pillow | 설치 확인. 정확한 버전은 서버 패키지 기록에서 확인 필요 |

| 실패 원인 | 해결 |
| --- | --- |
| 시스템 Python의 ensurepip 누락 | uv로 가상환경과 패키지를 관리 |
| Pillow 누락 | Pillow 설치 및 `PIL.Image` import 확인 추가 |
| torchvision 누락 | PyTorch와 호환되는 `torchvision==0.25.0+cu128` 추가 |
| Triton NVIDIA 드라이버 컴파일에서 Python.h 누락 | uv 관리형 Python으로 환경 재구축. 헤더와 첫 드라이버 초기화를 사전 점검 |
| HF CLI include 옵션으로 가중치 누락 | `model.safetensors`를 파일명으로 지정하고 체크섬 검증 |

재현 절차의 `env-check`는 `sysconfig`로 해당 Python의 헤더를 찾고, 주요 패키지와 `Gemma4UnifiedProcessor`를 import한다. 예약 GPU에서 빈 Triton 캐시로 시작하는 `gpu-check`는 NVIDIA 드라이버 유틸리티의 초기 컴파일 및 장치 조회를 실행한 뒤 BF16·NF4 역전파를 확인한다. 이번 로컬 변경의 사전 검사 테스트에는 모의 모듈과 모의 컴파일 오류를 사용했다. [갱신 실행서](STEP_10_D_GPU_SERVER_SETUP.md) · [uv CLI](https://docs.astral.sh/uv/reference/cli/#uv-venv) · [Triton 3.6 NVIDIA 드라이버](https://github.com/triton-lang/triton/blob/v3.6.0/third_party/nvidia/backend/driver.py)

## 체크포인트와 실측

| 항목 | 값 |
| --- | --- |
| 체크포인트 | `google/gemma-4-12B-it`, Apache-2.0, Gated=False |
| 리비전 | `43c9d014b231474fa7212dbb48a762566c2b255d` |
| `model.safetensors` SHA-256 | `5a84cb313260ac447237b890387116dfa8682e49a6b44bc585ae8353abbff18d`, 서버에서 검사 통과 |
| 실행 경로 | `runs/qlora-20261130T022500Z` |
| 입력 | 고정 비의료 대화 20개. 최대 48토큰, P95 46토큰, 제한 초과 0 |
| 설정 | NF4, BF16, 최대 길이 설정 768, batch 1, accumulation 4, LoRA rank 8 |
| 학습 | 10/10스텝, 2 epochs |
| 학습 시간 | 22.5827초 |
| 모델 로드 시작부터 학습 종료까지 | 28.358959663193673초 |
| 평균 학습 손실 | 5.943707036972046 |
| 첫·마지막 기록 손실 | 6.329470634460449 → 5.150700569152832 |
| 최대 할당 VRAM | 11,715,180,032바이트 (10.91 GiB) |
| 최대 예약 VRAM | 11,930,697,728바이트 (11.11 GiB) |
| 어댑터 | `adapter_reloaded: true`, `adapter_model.safetensors` 10,413,488바이트 |
| 결과 기록 | `metrics.json` 2,994바이트 |
| 종료 확인 | GPU 사용량 2 MiB, 실행 프로세스 없음 |

학습 손실은 20개 비의료 입력의 최적화 기록이다. 의료 답변 품질과 임상 안전성은 후속 평가 대상이다. 최대 할당·예약 VRAM은 최장 48토큰 실행의 결과다. 768토큰 설정에서 실입력 길이, 양자화·활성값, 배치에 따른 최대 VRAM을 별도로 측정한다. [공식 Gemma 모델 카드](https://huggingface.co/google/gemma-4-12B-it)

## 종료 및 다음 단계

- **STEP 10 완료.** 비의료 데이터로 설치, 학습, 어댑터 재로딩 및 GPU 자원 반환을 확인했다.
- **STEP 11 데이터 검수.** 기존 500행·우선 96행의 언어·임상 독립 검수를 마치고, 심각한 오류나 불일치를 정리한 뒤 최종 학습 승인과 승인 데이터 해시를 기록한다. 검증·테스트 분할과 평가 100개의 정답은 학습에서 분리한다.
- **STEP 12 본학습 진입.** 승인된 데이터의 토큰 길이 분포, 예약 자원, 버전·데이터 해시와 조건을 고정한다. 동일한 100개 세트로 베이스 모델을 먼저 평가한다. 목표 길이 인근의 별도 부하 검사로 VRAM 여유와 OOM 대응을 확인하고, 학습 승인과 안전성 평가 기준을 확정한 뒤 본학습에 진입한다. 본학습 전후 비교는 같은 설정과 가상 도구·환자 문맥을 사용한다.
