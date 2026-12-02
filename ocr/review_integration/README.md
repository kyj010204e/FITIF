# GPU OCR 검수 후보 연동

이 저장소의 `ocr/`에 OCR 실행기, 이미지 품질 검사, 진단·처방 추출기가 포함되어 있다. 5090에서 PaddleOCR-VL GPU 환경과 OCR 서비스 토큰을 설정한 상태로 `ocr/`에서 API를 실행한다. GPU 환경에는 PaddleOCR, Pillow, NumPy, OpenCV, Beautiful Soup이 필요하고, FastAPI와 Uvicorn 버전은 `ocr/requirements-api.txt`에 있다.

```bash
cd ocr
"$HOME/paddle-ocr/.venv/bin/python" -m uvicorn api:app --host 127.0.0.1 --port 18501
```

별도 GPU 프로젝트에서 기존 API에 검수 후보를 연결할 때는 저장소 루트에서 설치 스크립트를 실행한다.

```bash
"$HOME/paddle-ocr/.venv/bin/python" ocr/review_integration/install_ocr_gpu.py "$HOME/fitif-ocr"
```

5090에서 OCR 서비스 토큰을 설정한 뒤 해당 OCR 프로젝트의 기존 Uvicorn 서비스를 재시작한다. GPU 서버와 3060 백엔드 양쪽에서 `curl -fsS http://127.0.0.1:18501/health`가 성공하는지 확인한다.
