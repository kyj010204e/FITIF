"""Synthetic integration checks for the two source snapshots."""
from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import psycopg2
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]


def apply_combined_schema(cursor):
    cursor.execute((ROOT / "db/schema.sql").read_text(encoding="utf-8"))
    migrations = ROOT / "backend/migrations"
    for name in (
        "003_member_auth.sql", "001_auth_refresh_session.sql", "002_stress_checkin.sql",
        "003_condition_checkin.sql", "004_manual_measurements.sql", "005_measurement_tool_receipt.sql",
    ):
        cursor.execute((migrations / name).read_text(encoding="utf-8"))
    ocr = (migrations / "ocr_review_submission.sql").read_text(encoding="utf-8")
    try:
        cursor.execute(ocr)
    except psycopg2.errors.RaiseException as exc:
        assert "OCR review schema mismatch" in str(exc)
        cursor.execute("ROLLBACK")
    else:
        raise AssertionError("The published base must fail the OCR schema preflight")
    cursor.execute("SELECT to_regclass('public.ocr_review_submission'), to_regclass('public.cgm_reading_old')")
    assert cursor.fetchone() == (None, None)
    # Synthetic fixture shape. Production mapping and existing diagnosis constraints require review.
    cursor.execute("""
        CREATE TABLE public.disease(disease_id integer PRIMARY KEY, icd_code text, disease_name text, disease_name_ko text);
        ALTER TABLE public.diagnosis ALTER COLUMN icd10_code DROP NOT NULL,
            ADD COLUMN disease_id integer REFERENCES public.disease, ADD COLUMN diagnosed_date date;
        CREATE TABLE public.lab_result(member_id integer REFERENCES public.member,
            encounter_id integer REFERENCES public.encounter, test_code text, test_value numeric,
            unit text, collected_at timestamptz, available_at timestamptz, source text);
        INSERT INTO public.disease VALUES (1, 'SYN001', 'synthetic fixture', '합성 항목');
    """)
    cursor.execute(ocr)
    print("Migration order passed; original OCR schema rejected; synthetic prerequisites applied", flush=True)


def exercise_combined_api(app, connect, origin, password):
    from fastapi import Response
    from backend.routers import document_ocr

    with closing(connect()) as conn, conn, conn.cursor() as cursor:
        cursor.execute("""
            INSERT INTO public.cgm_reading (member_id, measured_at, glucose_mg_dl)
            VALUES (1, NOW(), 117), (2, NOW(), 146)
        """)
    headers = {"Origin": origin}
    with TestClient(app) as one, TestClient(app) as two:
        logged = one.post("/api/auth/login", headers=headers, json={"login_id":"fixture","password":password})
        other = two.post("/api/auth/login", headers=headers, json={"login_id":"otherfixture","password":password})
        assert logged.status_code == other.status_code == 200, logged.text
        cookie = one.cookies.get("fitif_refresh_token")
        assert cookie and "httponly" in logged.headers["set-cookie"].lower()
        assert one.post("/api/auth/refresh", headers={"Origin":"https://untrusted.invalid"}).status_code == 403
        refresh = one.post("/api/auth/refresh", headers=headers)
        assert refresh.status_code == 200 and one.cookies.get("fitif_refresh_token") != cookie, refresh.text
        owner = {"Authorization":"Bearer " + refresh.json()["access_token"]}
        second = {"Authorization":"Bearer " + other.json()["access_token"]}
        assert one.get("/api/cgm/readings?member_id=2", headers=owner).status_code == 403
        records = [
            one.get("/api/cgm/readings", headers=owner).json()["readings"],
            two.get("/api/cgm/readings", headers=second).json()["readings"],
        ]
        assert [rows[0]["glucose_mg_dl"] for rows in records if len(rows)==1] == [117, 146]
        from backend.health_records import list_records, Series
        assert list_records(Series.CGM, 1, 5)[0]["glucose_mg_dl"] == 117
        assert one.get("/api/patient/measurements/summary", headers=owner).status_code == 200
        with patch.dict("os.environ", {"FITIF_CGM_RELATION":"invalid_relation"}):
            assert one.get("/api/cgm/readings", headers=owner).status_code == 503
        for metric in ("stress", "condition"):
            saved = one.put(f"/api/{metric}/today", headers=owner, json={"score":3})
            assert saved.status_code == 200, saved.text
            today = datetime.now(ZoneInfo("Asia/Seoul")).date().isoformat()
            url = f"/api/{metric}/readings?start={today}&end={today}"
            assert one.get(url, headers=owner).json()[0]["score"] == 3
            assert two.get(url, headers=second).json() == []
        with patch.dict("os.environ", {"FITIF_OCR_SERVICE_TOKEN":"synthetic-token"}), patch.object(
            document_ocr, "request_ocr",
            return_value=Response('{"text":"synthetic"}', media_type="application/json"),
        ) as fake_ocr:
            image = b"synthetic-upload"
            upload = {"Content-Type":"image/png"}
            assert one.post("/api/documents/ocr", headers=upload, content=image).status_code == 401
            fake_ocr.assert_not_called()
            forwarded = one.post("/api/documents/ocr", headers=owner | upload, content=image)
            assert forwarded.status_code == 200 and forwarded.json()["text"] == "synthetic"
            fake_ocr.assert_called_once_with(image,"image/png","synthetic-token")
        review = {"review_id":str(uuid4()),"confirmed":True,"visit_date":"2025-01-01",
                  "diagnosis_ids":[1],"prescriptions":[],
                  "measurement":{"measured_at":"2025-01-01T00:00:00Z","systolic":123,"diastolic":78,"glucose":113}}
        matches = one.post("/api/documents/review/matches", headers=owner, json={"kind":"diagnosis","term":"SYN001"})
        assert matches.status_code == 200 and matches.json()[0]["id"] == 1, matches.text
        first = one.post("/api/documents/review",headers=owner,json=review)
        again = one.post("/api/documents/review",headers=owner,json=review)
        assert first.status_code == again.status_code == 201 and first.json() == again.json(), first.text
        assert one.post("/api/documents/review",headers=owner,json=review | {"diagnosis_ids":[999]}).status_code == 409
        failing_id = str(uuid4())
        invalid = review | {"review_id":failing_id, "diagnosis_ids":[999]}
        assert one.post("/api/documents/review",headers=owner,json=invalid).status_code == 422
        with closing(connect()) as conn, conn.cursor() as cursor:
            cursor.execute("SELECT 1 FROM public.ocr_review_submission WHERE review_id=%s", (failing_id,))
            assert cursor.fetchone() is None
        chat = one.post("/api/chat",headers=owner,json={"messages":[{"role":"user","content":"스트레스 기록해 주세요"}]})
        assert chat.status_code == 200 and chat.json()["action"]["metric"] == "stress"
        assert chat.json()["citations"] == [] and chat.json()["tool_results"] == []
        turn = one.post("/api/chat",headers=owner,json={"messages":[{"role":"user","content":"3점이에요"}],
                       "context":chat.json()["action"]})
        assert turn.status_code == 200 and turn.json()["action"]["value"] == 3
        assert one.post("/api/auth/logout", headers=headers).status_code == 204
        assert one.post("/api/auth/refresh", headers=headers).status_code == 401
        paths = app.openapi()["paths"]
        assert set(paths["/api/glucose/readings"]) == {"get","post"}
        assert set(paths["/api/glucose/readings/{reading_id}"]) == {"get","put","delete"}
    print("Integrated refresh/logout, CGM isolation, check-ins, OCR idempotency/rollback and chat action passed",flush=True)
