"""5090에서 기존 OCR API의 응답에 검수 후보를 추가한다."""
import argparse
import ast
from datetime import datetime
from pathlib import Path
import shutil

IMPORT = "from scripts.review_fields import add_review_fields"
REQUIRED = (
    "scripts/document_renderer.py",
    "scripts/extract_medical_fields.py",
    "scripts/extract_visit_date.py",
)


def patch_api(source):
    tree = ast.parse(source)
    if IMPORT in source:
        if not any(isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                   and node.func.id == "add_review_fields" for node in ast.walk(tree)):
            raise ValueError("기존 OCR 검수 응답 연결을 확인해 주세요.")
        return source
    function = next((node for node in tree.body if isinstance(node, ast.FunctionDef)
                     and node.name == "recognize"), None)
    returns = [
        node.value for node in ast.walk(function or ast.Module(body=[], type_ignores=[]))
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Dict)
        and {"quality", "blocks"} <= {key.value for key in node.value.keys if isinstance(key, ast.Constant)}
    ]
    document_assigned = any(
        isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "document" for target in node.targets)
        for node in ast.walk(function or ast.Module(body=[], type_ignores=[]))
    )
    if len(returns) != 1 or not document_assigned:
        raise ValueError("api.py에서 기존 OCR 반환 구조를 찾지 못했어요.")
    node, = returns
    # 파이썬 AST 열 위치는 UTF-8 바이트 단위다.
    data = source.encode()
    lines = data.splitlines(keepends=True)
    start = sum(map(len, lines[:node.lineno - 1])) + node.col_offset
    end = sum(map(len, lines[:node.end_lineno - 1])) + node.end_col_offset
    updated = (data[:start] + b"add_review_fields(" + data[start:end] + b", document)" + data[end:]).decode()
    export_import = "from scripts.export_json import convert_ocr"
    if updated.count(export_import) != 1:
        raise ValueError("api.py에서 OCR 변환기 import를 찾지 못했어요.")
    updated = updated.replace(export_import, f"{export_import}\n{IMPORT}", 1)
    ast.parse(updated)
    return updated


def install(root):
    api = root / "api.py"
    missing = [name for name in ("api.py", *REQUIRED) if not (root / name).is_file()]
    if missing:
        raise SystemExit("기존 OCR 코드에서 찾지 못한 파일: " + ", ".join(missing))
    source = api.read_text(encoding="utf-8")
    updated = patch_api(source)
    helper = Path(__file__).resolve().parents[1] / "scripts/review_fields.py"
    ast.parse(helper.read_text(encoding="utf-8"))
    if source != updated:
        saved = api.with_name(f"api.py.before_review_fields.{datetime.now():%Y%m%d_%H%M%S_%f}")
        shutil.copy2(api, saved)
    target = root / "scripts/review_fields.py"
    if helper != target.resolve():
        shutil.copyfile(helper, target)
    if source != updated:
        api.write_text(updated, encoding="utf-8")
    print("OCR API에 기존 처방·진단 추출기 연결 완료. 기존 OCR 프로세스를 재시작해 주세요.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("project_root", type=Path)
    install(parser.parse_args().project_root)
