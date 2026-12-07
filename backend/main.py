
"""
FITIF Health Data API

담당: A파트 (Health Data & Backend)

현재 제공하는 API:
    GET /                  서버 기본 정보
    GET /health            서버 실행 상태 확인
    GET /api/cgm/readings  사용자별 CGM 기록 조회

데이터 출처:
    PostgreSQL public.cgm_reading_old

주의:
    현재는 과거 CGM 데이터를 사용하는 개발용 API다.
    현재 회원의 인증된 세션에서만 조회할 수 있다.
"""

import json
import logging
from datetime import datetime, timezone
from time import perf_counter
from uuid import uuid4

import psycopg2
from fastapi import Depends, FastAPI, HTTPException, Query, Request

# backend 패키지의 DB 연결 함수
from .database import cgm_relation, get_connection
from .routers.auth import get_current_member, owned_member_id, router as auth_router
from .routers.gemma_chat import router as gemma_chat_router
from .routers.measurements import router as measurement_router
from .rag_startup import rag_lifespan
from .routers.condition import router as condition_router
from .routers.stress import router as stress_router
from .routers.document_ocr import router as document_ocr_router
from .routers.document_review import router as document_review_router
from .routers.kidney_cdss import router as kidney_router
from .routers.profile_health import router as profile_health_router
from .routers.chat_multimodal import router as chat_multimodal_router
from ocr_loader.ocr_router import router as ocr_router


# ==============================================
# 1. FastAPI 애플리케이션 생성
# ==============================================

app = FastAPI(
    title="FITIF Health Data API",
    description="FITIF 건강정보 조회 및 분석 백엔드",
    version="0.1.0",
    lifespan=rag_lifespan,
)
audit_logger = logging.getLogger("uvicorn.error")
audit_operations = {
    ("POST", "/api/auth/login"): "auth.login",
    ("POST", "/api/auth/refresh"): "auth.refresh",
    ("POST", "/api/chat"): "chat.reply",
    ("POST", "/api/chat/multimodal/parse"): "chat.multimodal.parse",
    ("POST", "/api/chat/multimodal/prepare"): "chat.multimodal.prepare",
    ("PUT", "/api/stress/today"): "stress.save",
    ("PUT", "/api/condition/today"): "condition.save",
    ("GET", "/api/cgm/readings"): "glucose.readings",
    ("POST", "/api/documents/ocr"): "document.ocr",
    ("POST", "/api/documents/review/matches"): "document.review.matches",
    ("POST", "/api/documents/review"): "document.review.save",
}


@app.middleware("http")
async def audit_api_request(request: Request, call_next):
    if not request.url.path.startswith("/api/"):
        return await call_next(request)

    request_id = uuid4().hex
    started = perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        route = getattr(request.scope.get("route"), "path", None)
        key = (request.method, route or request.url.path)
        path = route or (request.url.path if key in audit_operations else "unmatched")
        error_code = f"HTTP_{status}" if status >= 400 else None
        if status == 404 and route is None:
            error_code = "ROUTE_NOT_FOUND"
        audit_logger.info(json.dumps({
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "request_id": request_id,
            "user_id": getattr(request.state, "audit_user_id", None),
            "operation": getattr(request.state, "audit_operation", None)
            or audit_operations.get(key, f"{request.method} {path}"),
            "path": path,
            "status": status,
            "error_code": error_code,
            "duration_ms": round((perf_counter() - started) * 1000),
        }, ensure_ascii=False))



app.include_router(auth_router)
app.include_router(gemma_chat_router)
app.include_router(measurement_router)
app.include_router(ocr_router)
app.include_router(condition_router)
app.include_router(stress_router)
app.include_router(document_ocr_router)
app.include_router(document_review_router)
app.include_router(kidney_router)
app.include_router(profile_health_router)
app.include_router(chat_multimodal_router)


# ==============================================
# 2. 기본 API
# ==============================================

@app.get("/")
def root():
    """
    API 서버의 이름과 실행 상태를 반환한다.

    사용 예:
        GET /
    """
    return {
        "service": "FITIF",
        "message": "FastAPI server is running"
    }


@app.get("/health")
def health_check():
    """
    FastAPI 프로세스가 요청에 응답하는지 확인한다.

    주의:
        이 API는 데이터베이스 연결까지
        확인하는 것은 아니다.
    """
    return {"status": "ok"}


# ==============================================
# 3. 사용자별 CGM 데이터 조회 API
# ==============================================

@app.get("/api/cgm/readings")
def get_cgm_readings(
    member: dict = Depends(get_current_member),
    member_id: int | None = Query(
        None,
        ge=1,
        description="혈당 기록을 조회할 사용자 ID"
    ),
    start_at: datetime | None = Query(
        default=None,
        description="조회 시작 시각 (시간대 포함)"
    ),
    end_at: datetime | None = Query(
        default=None,
        description="조회 종료 시각 (시간대 포함)"
    ),
    limit: int = Query(
        default=100,
        ge=1,
        le=500,
        description="최대 조회 건수 (1~500)"
    )
):
    """
    특정 사용자의 CGM 혈당 기록을 조회한다.

    매개변수:
        member_id:
            기존 호출과의 호환을 위한 선택값. 인증 회원과 일치해야 한다.

        start_at:
            조회 시작 시각. 해당 시각을 포함한다.

        end_at:
            조회 종료 시각. 해당 시각은 포함하지 않는다.

        limit:
            반환할 최대 기록 건수.

    반환값:
        member_id, 조회 기간, 조회 건수, 혈당 기록 목록.

    주의:
        count는 전체 기간의 데이터 수가 아니라
        이번 요청에서 반환된 레코드 수다.
    """
    member_id = owned_member_id(member, member_id)

    # ------------------------------------------
    # 3-1. 날짜 입력 검증
    # ------------------------------------------

    # 시간대가 없는 날짜를 허용하면 UTC와 한국시간이
    # 혼동될 수 있으므로 반드시 시간대를 요구한다.
    for name, value in [
        ("start_at", start_at),
        ("end_at", end_at)
    ]:
        if value is not None and value.utcoffset() is None:
            raise HTTPException(
                status_code=422,
                detail=f"{name} must include timezone"
            )

    # 시작 시간이 종료 시간보다 빠른지 확인한다.
    if (
        start_at is not None
        and end_at is not None
        and start_at >= end_at
    ):
        raise HTTPException(
            status_code=422,
            detail="start_at must be earlier than end_at"
        )

    # ------------------------------------------
    # 3-2. PostgreSQL에서 CGM 기록 조회
    # ------------------------------------------

    try:
        # 연결 종료 및 트랜잭션 관리를 명확히 하기 위해
        # DB 연결과 커서를 context manager로 관리한다.
        conn = get_connection()

        try:
            with conn:
                with conn.cursor() as cursor:

                    # %s는 SQL 파라미터 자리표시자이다.
                    # 사용자가 입력한 값을 SQL 문자열에
                    # 직접 연결하지 않아 SQL Injection을 방지한다.
                    cursor.execute(
                        f"""
                        SELECT
                            reading_id,
                            measured_at,
                            glucose_mg_dl,
                            device,
                            is_interpolated
                        FROM {cgm_relation()}
                        WHERE member_id = %s

                          -- 시작 시각이 없으면 조건 생략
                          AND (
                              %s::timestamptz IS NULL
                              OR measured_at >= %s::timestamptz
                          )

                          -- 종료 시각이 없으면 조건 생략
                          AND (
                              %s::timestamptz IS NULL
                              OR measured_at < %s::timestamptz
                          )

                        -- 최신 측정 기록부터 반환
                        ORDER BY measured_at DESC, reading_id DESC

                        -- 요청한 최대 건수만 조회
                        LIMIT %s
                        """,
                        (
                            member_id,
                            start_at,
                            start_at,
                            end_at,
                            end_at,
                            limit
                        )
                    )

                    # SQL 실행 결과를 Python 리스트로 가져온다.
                    rows = cursor.fetchall()
        finally:
            # 오류 발생 여부와 관계없이 연결을 닫는다.
            conn.close()

    except (psycopg2.Error, ValueError, RuntimeError) as exc:
        # DB 내부 오류나 접속정보를 사용자에게 노출하지 않는다.
        raise HTTPException(
            status_code=503,
            detail="Database temporarily unavailable"
        ) from exc

    # ------------------------------------------
    # 3-3. DB 조회 결과를 JSON 형식으로 변환
    # ------------------------------------------

    readings = []

    for row in rows:
        readings.append({
            "reading_id": row[0],
            "measured_at": row[1],
            "glucose_mg_dl": row[2],
            "device": row[3],
            "is_interpolated": row[4]
        })

    # FastAPI가 datetime을 ISO 8601 문자열로 변환한다.
    return {
        "member_id": member_id,
        "start_at": start_at,
        "end_at": end_at,
        "count": len(readings),
        "limit": limit,
        "readings": readings
    }
