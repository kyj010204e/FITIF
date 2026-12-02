"""진단서/처방전의 질병코드 보조 추출기"""

import re

CODE_PATTERN = re.compile(
    r"(?<![A-Z0-9])([A-Z]\d{2})\.?(\d{1,4})(?![A-Z0-9])",
    re.IGNORECASE,
)


def text_fragments(obj):
    """OCR 문서 구조의 텍스트 필드만 탐색"""
    if isinstance(obj, list):
        for item in obj:
            yield from text_fragments(item)

    elif isinstance(obj, dict):
        for key, value in obj.items():
            if isinstance(value, (dict, list)):
                yield from text_fragments(value)
            elif (
                key in ("text", "content", "value")
                and isinstance(value, str)
            ):
                yield value

    elif isinstance(obj, str):
        yield obj


def extract_document_codes(document):
    diagnoses = []
    seen = set()

    def add(raw):
        raw = re.sub(r"[\s.]", "", raw.upper())

        if not re.fullmatch(r"[A-Z]\d{3,6}", raw):
            return

        if raw in seen:
            return

        seen.add(raw)

        diagnoses.append({
            "raw_code": raw,
            "code_candidate": raw[:3] + "." + raw[3:],
            "icd10_code": None,
            "mapping_status": "pending_validation",
        })

    for page in document.get("pages", []):
        for content in page.get("contents", []):
            # 셀 하나에 여러 질병코드가 들어간 경우
            for fragment in text_fragments(content):
                text = fragment.upper()

                for match in CODE_PATTERN.finditer(text):
                    add(match.group(1) + match.group(2))

                # "M 5 0 1"처럼 공백이 들어간 짧은 코드
                if re.fullmatch(
                    r"[A-Z0-9.\s]+", text
                ) and len(text) <= 20:
                    add(re.sub(r"\s+", "", text))

            # 코드 한 글자씩 표 셀에 분리된 경우
            if content.get("type") != "table":
                continue

            for row in content.get("rows", []):
                if not isinstance(row, list):
                    continue

                run = ""

                for cell in [*row, None]:
                    if isinstance(cell, dict):
                        value = cell.get(
                            "text",
                            cell.get("content", ""),
                        )
                    else:
                        value = cell or ""

                    token = re.sub(
                        r"\s+", "", str(value)
                    ).upper()

                    if re.fullmatch(r"[A-Z0-9]", token):
                        run += token
                    else:
                        for code in re.findall(
                            r"[A-Z]\d{3,6}", run
                        ):
                            add(code)
                        run = ""

    return diagnoses
