"""기존 PaddleOCR 파이프라인을 SSH 터널 안에서 호출하는 API."""

import os
import subprocess
import sys
from hmac import compare_digest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

from fastapi import FastAPI, HTTPException, Request, Response
from PIL import Image, ImageOps, UnidentifiedImageError
from starlette.concurrency import run_in_threadpool

from scripts.export_json import convert_ocr
from scripts.image_quality_v3 import analyze_bytes
from scripts.review_fields import add_review_fields

ROOT = Path(__file__).resolve().parent
IMAGE_TYPES = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 24_000_000
OCR_TIMEOUT = 120
gpu_lock = Lock()
app = FastAPI(title="FITIF OCR", docs_url=None, redoc_url=None, openapi_url=None)


def recognize(image: bytes, expected_format: str) -> dict:
    try:
        with Image.open(BytesIO(image)) as source:
            if source.format != expected_format:
                raise HTTPException(415, "파일 내용이 이미지 형식과 일치하지 않아요.")
            if source.width * source.height > MAX_PIXELS:
                raise HTTPException(413, "2400만 화소 이하의 이미지를 선택해 주세요.")
            normalized = ImageOps.exif_transpose(source).convert("RGB")
    except Image.DecompressionBombError as error:
        raise HTTPException(413, "이미지 해상도가 너무 높아요.") from error
    except (UnidentifiedImageError, OSError) as error:
        raise HTTPException(422, "이미지 파일을 읽을 수 없어요.") from error

    if not gpu_lock.acquire(blocking=False):
        raise HTTPException(429, "다른 문서를 인식 중이에요. 잠시 후 다시 시도해 주세요.")

    try:
        # 원본과 인식 산출물은 요청별 임시 디렉터리에만 둔다.
        with TemporaryDirectory(prefix="fitif-ocr-") as directory:
            work = Path(directory)
            image_path = work / "document.png"
            output = work / "raw"
            normalized.save(image_path)
            try:
                quality = analyze_bytes(image_path.read_bytes())
                quality = {"status": quality["status"], "reasons": quality["reasons"]}
            except (ValueError, RuntimeError):
                quality = {"status": "UNAVAILABLE", "reasons": []}

            result = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "ocr_runner.py"),
                    "--input", str(image_path),
                    "--output", str(output),
                    "--device", "gpu:0",
                    "--timeout", str(OCR_TIMEOUT),
                ],
                cwd=ROOT,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            if result.returncode == 124:
                raise HTTPException(504, "문서 인식 시간이 초과됐어요.")
            if result.returncode:
                raise HTTPException(502, "문서를 인식하지 못했어요.")

            # 인식 텍스트와 의료문서 검수 후보를 함께 반환한다.
            document = convert_ocr(output)
            blocks = [
                block["text"]
                for page in document["pages"]
                for block in page["blocks"]
                if block["text"]
            ]
            return add_review_fields({"quality": quality, "blocks": blocks}, document)
    finally:
        gpu_lock.release()


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/ocr")
async def run_ocr(request: Request, response: Response) -> dict:
    token = os.getenv("FITIF_OCR_SERVICE_TOKEN")
    actual = request.headers.get("authorization", "")
    if not token or not compare_digest(actual.encode(), f"Bearer {token}".encode()):
        raise HTTPException(401, "OCR 서비스 인증에 실패했어요.")

    image_format = IMAGE_TYPES.get(request.headers.get("content-type", ""))
    if not image_format:
        raise HTTPException(415, "JPG, PNG, WebP 이미지를 선택해 주세요.")

    image = bytearray()
    async for chunk in request.stream():
        if len(image) + len(chunk) > MAX_IMAGE_BYTES:
            raise HTTPException(413, "10MB 이하의 이미지를 선택해 주세요.")
        image.extend(chunk)
    if not image:
        raise HTTPException(422, "이미지 파일이 비어 있어요.")

    response.headers["Cache-Control"] = "no-store"
    return await run_in_threadpool(recognize, bytes(image), image_format)
