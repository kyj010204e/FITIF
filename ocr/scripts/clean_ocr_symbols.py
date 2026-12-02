import re


def clean_ocr_symbols(text):
    if not isinstance(text, str):
        return text

    # OCR이 생성한 LaTeX 형태의 불필요한 장식 기호
    text = re.sub(r'\^\{\{\*\}\}', '', text)
    text = re.sub(r'\^\{\*\}', '', text)

    # 단독으로 등장하는 수식 구분용 $ 제거
    text = re.sub(r'^\s*\$\s*', '', text)
    text = re.sub(r'\s*\$\s*$', '', text)

    # 불필요한 공백 정리
    text = re.sub(r'[ \t]{2,}', ' ', text)

    return text.strip()
