import argparse
import json
import re
from pathlib import Path

from scripts.extract_diagnosis_codes import extract_document_codes


DRUG_HEADER = "처방 의약품의 명칭"

DRUG_END_KEYWORDS = (
    "조 제 시 참 고 사 항",
    "조제시참고사항",
    "주사제 처방내역",
    "사용기간",
    "의 약 품 조 제 내 역",
    "조제내역",
    "조제 약사",
    "조제년월일",
)


def clean(value):
    if isinstance(value, dict):
        value = value.get("text", value.get("content", ""))
    return re.sub(r"\s+", " ", str(value or "")).strip()


def compact(value):
    return re.sub(r"\s+", "", clean(value))


def extract_diagnoses(rows):
    diagnoses = []
    seen = set()

    # 질병분류기호가 표시된 표의 상단 영역만 검사
    for row in rows:
        cells = [clean(c) for c in row]
        joined = " ".join(cells)

        if DRUG_HEADER in joined:
            break

        # 예: ["질병분류기호", "J", "1", "0", "1", ...]
        # 또는 ["J", "2", "0", "9", ...]
        for i, cell in enumerate(cells):
            token = compact(cell).upper()

            if not re.fullmatch(r"[A-Z]", token):
                continue

            digits = []
            for next_cell in cells[i + 1:i + 5]:
                value = compact(next_cell)

                if re.fullmatch(r"\d", value):
                    digits.append(value)
                else:
                    break

                if len(digits) == 3:
                    break

            if len(digits) != 3:
                continue

            raw_code = token + "".join(digits)
            candidate = raw_code[:3] + "." + raw_code[3:]

            if raw_code not in seen:
                seen.add(raw_code)
                diagnoses.append({
                    "raw_code": raw_code,
                    "code_candidate": candidate,
                    "icd10_code": None,
                    "mapping_status": "pending_validation",
                })

        # 하나의 셀에 완성된 코드가 있는 경우
        for cell in cells:
            value = compact(cell).upper()

            match = re.fullmatch(
                r"([A-Z]\d{2})\.?(\d{1,4})",
                value,
            )

            if not match:
                continue

            candidate = match.group(1) + "." + match.group(2)
            raw_code = match.group(1) + match.group(2)

            if raw_code not in seen:
                seen.add(raw_code)
                diagnoses.append({
                    "raw_code": raw_code,
                    "code_candidate": candidate,
                    "icd10_code": None,
                    "mapping_status": "pending_validation",
                })

    return diagnoses


def extract_prescriptions(rows):
    prescriptions = []
    in_drug_section = False

    for row in rows:
        cells = [clean(c) for c in row]

        if not cells:
            continue

        joined = " ".join(cells)
        joined_compact = compact(joined)

        if DRUG_HEADER in joined:
            in_drug_section = True
            continue

        if not in_drug_section:
            continue

        if any(
            compact(keyword) in joined_compact
            for keyword in DRUG_END_KEYWORDS
        ):
            break

        # 약품명, 1회 투약량, 1일 횟수, 투약일수
        if len(cells) < 4:
            continue

        drug_name = cells[0]
        dose = cells[1]
        frequency = cells[2]
        duration = cells[3]

        if not drug_name:
            continue

        if not (
            re.fullmatch(r"\d+(?:\.\d+)?", dose)
            and re.fullmatch(r"\d+(?:\.\d+)?", frequency)
            and re.fullmatch(r"\d+", duration)
        ):
            continue

        prescriptions.append({
            "drug_name_raw": drug_name,
            "drug_code": None,
            "atc_code": None,
            "dose": dose,
            "frequency": frequency,
            "duration_days": int(duration),
            "mapping_status": "pending_master_match",
        })

    return prescriptions


def extract_medical_fields(document):
    all_rows = []

    for page in document.get("pages", []):
        for content in page.get("contents", []):
            if content.get("type") != "table":
                continue

            for row in content.get("rows", []):
                if isinstance(row, list):
                    all_rows.append(row)

    # 표 기반 추출 결과 유지
    diagnoses = extract_diagnoses(all_rows)
    seen = {d["raw_code"] for d in diagnoses}

    # 진단서 텍스트 및 여러 줄 코드 추가 탐색
    for item in extract_document_codes(document):
        raw = item["raw_code"]

        if raw not in seen:
            diagnoses.append(item)
            seen.add(raw)

    return {
        "schema_version": "2.0",
        "review_status": document.get("review_status"),
        "diagnoses": diagnoses,
        "prescriptions": extract_prescriptions(all_rows),
        "metadata": {
            "diagnosis_mapping_status": "pending",
            "drug_mapping_status": "pending",
            "extraction_method": "rule_based_table_and_text_parser",
        },
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output")
    args = parser.parse_args()

    path = Path(args.input)
    document = json.loads(path.read_text(encoding="utf-8"))

    result = extract_medical_fields(document)

    if result["review_status"] != "user_confirmed":
        raise SystemExit("사용자 확정 문서만 처리할 수 있습니다.")

    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(result, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    print("의료정보 추출 완료")
    print("질병코드 후보:", len(result["diagnoses"]))
    print("처방약:", len(result["prescriptions"]))
    print("코드 매핑: 미수행")


if __name__ == "__main__":
    main()


# FITIF_RX_TABLE_FALLBACK_V1
# 기존 파서가 처방 의약품을 하나도 찾지 못했을 때만 엄격한 표 헤더 기반으로 보완합니다.
_fitif_original_extract_medical_fields = extract_medical_fields


def _fitif_rx_table_fallback(document):
    import re

    def normalized(value):
        return re.sub(r'[\s()\[\]·_\-/:]', '', str(value or '')).casefold()

    def cell_text(value):
        if isinstance(value, dict):
            value = value.get('text', '')
        return str(value or '').strip()

    def header_is(value, names):
        return normalized(value) in names

    columns = {
        'name': {'의약품명', '약품명', '약품', '처방약품명'},
        'dose': {'1회량', '1회투약량', '1회복용량', '1회용량'},
        'frequency': {'1일횟수', '1일투약횟수', '1일복용횟수', '1일투여횟수'},
        'duration': {'투약일수', '복용일수', '투여일수', '처방일수'},
    }
    extracted = []
    for page in document.get('pages', []):
        for item in page.get('contents', []):
            if item.get('type') != 'table':
                continue
            rows = item.get('rows') or []
            if not isinstance(rows, list):
                continue
            for header_index, row in enumerate(rows):
                if not isinstance(row, list):
                    continue
                labels = [normalized(cell_text(c)) for c in row]
                locations = {}
                for field, aliases in columns.items():
                    found = [i for i, label in enumerate(labels) if label in aliases]
                    if len(found) == 1:
                        locations[field] = found[0]
                # 4개 필드가 모두 확인되는 처방 표에만 적용. 다른 표는 무시.
                if len(locations) != 4 or len(set(locations.values())) != 4:
                    continue
                for drug_row in rows[header_index + 1:]:
                    if not isinstance(drug_row, list):
                        break
                    values = [cell_text(c) for c in drug_row]
                    if len(values) <= max(locations.values()):
                        break
                    name = values[locations['name']]
                    dose = values[locations['dose']]
                    frequency = values[locations['frequency']]
                    days = values[locations['duration']]
                    if not name or not any((dose, frequency, days)):
                        break
                    # 단위가 일/日인 경우 정수 일수로 보존. 해석 불가능하면 수동 검수를 위해 NULL.
                    day_match = re.fullmatch(r'\s*(\d+)\s*(?:일|日|days?)?\s*', days, re.I)
                    duration_days = int(day_match.group(1)) if day_match else None
                    extracted.append({
                        'drug_name_raw': name,
                        'dose': dose or None,
                        'frequency': frequency or None,
                        'duration_days': duration_days,
                        'drug_code': None,
                        'atc_code': None,
                        'reviewed_product_code': None,
                        'reviewed_atc_code': None,
                        'mapping_status': 'review_pending',
                    })
                # 하나의 표에서 명확한 처방 구간을 찾은 후 다음 표로 이동.
                break
    return extracted


def extract_medical_fields(document):
    output = _fitif_original_extract_medical_fields(document)
    if not isinstance(output, dict):
        return output
    # 기존 파서가 값을 이미 얻은 경우 기존 로직을 우선합니다.
    if output.get('prescriptions'):
        return output
    fallback = _fitif_rx_table_fallback(document)
    if fallback:
        output['prescriptions'] = fallback
        metadata = output.setdefault('metadata', {})
        metadata['drug_mapping_status'] = 'pending'
        metadata['prescription_table_fallback'] = 'header_matched_needs_drug_review'
    return output
