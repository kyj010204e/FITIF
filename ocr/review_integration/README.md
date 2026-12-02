# GPU OCR 검수 후보 연동

기존 5090 OCR 프로젝트에 `api.py`, `scripts/ocr_runner.py`, `scripts/export_json.py`, `scripts/image_quality_v3.py`와 의료문서 추출기인 `scripts/document_renderer.py`, `scripts/extract_medical_fields.py`, `scripts/extract_visit_date.py`가 필요하다. 의료문서 추출기는 현재 운영 중인 OCR 프로젝트의 파일을 사용한다.

이 저장소의 `ocr/api.py`에는 기존 OCR 러너 호출, 이미지 방향·RGB 정규화, 요청별 임시 파일 처리, 서비스 토큰 검증 코드가 들어 있다. 설치 스크립트는 기존 GPU 프로젝트의 API 응답에 추출 후보를 추가한다.

```bash
"$HOME/paddle-ocr/.venv/bin/python" ocr/review_integration/install_ocr_gpu.py "$HOME/fitif-ocr"
```

5090에서 OCR 서비스 토큰을 설정한 뒤 해당 OCR 프로젝트의 기존 Uvicorn 서비스를 재시작한다. GPU 서버와 3060 백엔드 양쪽에서 `curl -fsS http://127.0.0.1:18501/health`가 성공하는지 확인한다.
