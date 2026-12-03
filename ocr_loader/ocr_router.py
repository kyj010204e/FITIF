from contextlib import closing

import psycopg2
from fastapi import APIRouter, Depends, Header, HTTPException

from backend.database import get_write_connection
from backend.routers.auth import get_current_member, owned_member_id
from .ocr_loader import load_ocr_result


router = APIRouter(tags=["OCR"])


@router.post("/api/documents/ocr/save")
@router.post("/ocr/save")
def save_ocr(data: dict, dry_run: bool = True, x_member_id: int | None = Header(default=None),
             member: dict = Depends(get_current_member)):
    owner = owned_member_id(member, x_member_id)
    owned_member_id(member, data.get("member_id"))
    try:
        with closing(get_write_connection()) as conn:
            return load_ocr_result(conn, owner, data, dry_run=dry_run)
    except (ValueError, KeyError, TypeError):
        raise HTTPException(400, "OCR 검수 상태와 입력 항목을 확인해 주세요.") from None
    except (psycopg2.Error, RuntimeError):
        raise HTTPException(503, "OCR 기록을 처리할 수 없습니다.") from None
