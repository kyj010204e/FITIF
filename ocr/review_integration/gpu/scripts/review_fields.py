"""PWA OCR 응답에 기존 의료문서 추출기의 검수 후보를 실어 보낸다."""
import logging
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from .document_renderer import parse_ocr_document, export_confirmed
from .extract_visit_date import extract_date_candidates
from . import extract_medical_fields as medical

logger = logging.getLogger("uvicorn.error")


def text(value, limit=200):
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        return str(value).strip()[:limit]
    return ""


def icd_code(row):
    if row.get("mapping_status") in {"rejected", "excluded", "not_available"} and not row.get("icd10_code"):
        return ""
    # 기존 추출기가 코드 후보로 분류한 필드만 사용한다.
    for field in ("icd10_code", "code_candidate", "icd10_candidate"):
        code = text(row.get(field)).upper()
        if re.fullmatch(r"[A-Z]\d{2}(?:\.[A-Z0-9]{1,4}|[A-Z0-9]{0,4})", code):
            return code
    return ""


def prescriptions(rows, fallback):
    result = []
    seen = set()
    for row in [*rows, *fallback]:
        if not isinstance(row, dict):
            continue
        name = text(row.get("drug_name_raw"))
        code = text(row.get("reviewed_product_code") or row.get("edi_code") or row.get("drug_code"))
        code = code if re.fullmatch(r"\d{9}", code) else ""
        if not (name or code):
            continue
        dose = text(row.get("dose"), 50)
        frequency = text(row.get("frequency"), 50)
        days = text(row.get("duration_days"))
        days = days if re.fullmatch(r"[1-9]\d{0,4}", days) and int(days) <= 32767 else ""
        key = (re.sub(r"\s+", "", name).casefold() or code, dose, frequency, days)
        if key not in seen:
            seen.add(key)
            result.append({"name": name, "code": code, "dose": dose, "frequency": frequency, "duration": days})
    return result


def optional_date(fields, editor):
    # 검수 필수일이므로 명확한 후보가 하나일 때만 미리 채운다.
    value = (fields.get("encounter") or {}).get("visit_date")
    candidates = extract_date_candidates(editor)
    unique = {
        item["date"] for item in candidates
        if isinstance(item, dict) and item.get("date")
        and re.search(r"진료|내원|교부|처방일|검사일|검진일", str(item.get("source_text", "")))
    }
    proposed = value or (next(iter(unique)) if len(unique) == 1 else None)
    if isinstance(proposed, str):
        try:
            parsed = date.fromisoformat(proposed)
            if parsed <= datetime.now(ZoneInfo("Asia/Seoul")).date():
                return parsed.isoformat()
        except ValueError:
            pass
    return ""


def editor_from_raw(raw):
    # 원래 OCR API가 표의 블록 유형을 텍스트로 반환한 경우에도 셀을 보존한다.
    for page in raw["pages"]:
        for block in page["blocks"]:
            html = block.get("content_raw") or ""
            if "<table" not in html.lower():
                continue
            table = BeautifulSoup(html, "html.parser")
            for cell in table.find_all(["td", "th"]):
                for name in ("rowspan", "colspan"):
                    if name in cell.attrs:
                        value = str(cell[name])
                        cell[name] = str(max(1, min(int(value), 1000))) if value.isdecimal() and len(value) <= 4 else "1"
            block["type"] = "table"
            block["content_raw"] = str(table)
    return parse_ocr_document(raw)


def add_review_fields(response, raw):
    try:
        editor = response.get("document") or editor_from_raw(raw)
        response["document"] = editor
        # 기존 Streamlit의 표·본문 입력 형식만 재사용한다. PWA의 저장 확인은 별도로 받는다.
        extracted_document = export_confirmed(editor)
        fields = medical.extract_medical_fields(extracted_document)
        if not isinstance(fields, dict):
            raise TypeError("invalid extraction result")
        diagnose = [
            {"code": code}
            for row in (fields.get("diagnoses") or [])
            if isinstance(row, dict) and (code := icd_code(row))
        ]
        # 구버전 추출기가 한 행만 찾은 경우에도 기존 전체 표 파서를 실행해 누락된 행을 합친다.
        table_fallback = getattr(medical, "_fitif_rx_table_fallback", None)
        table_rows = table_fallback(extracted_document) if table_fallback else []
        rx = prescriptions(fields.get("prescriptions") or [], table_rows)
        response["review_fields"] = {
            "diagnoses": diagnose, "prescriptions": rx, "visit_date": optional_date(fields, editor),
        }
    except Exception as error:
        logger.warning("ocr.review_extraction_failed type=%s", type(error).__name__)
        response["review_fields_unavailable"] = True
    return response
