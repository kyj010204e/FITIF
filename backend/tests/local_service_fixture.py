"""Exercise the built browser UI and real PostgreSQL against loopback FastAPI.

Run explicitly with --pg-bin and --browser. Never reads a database DSN from the caller.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

import jwt
import psycopg2
from fastapi import HTTPException
from fastapi.testclient import TestClient
import uvicorn


ROOT = Path(__file__).resolve().parents[2]
PASSWORD = "Synthetic!Fixture-2030"


def fixture_knowledge():
    from backend.chat_knowledge import ChatKnowledge, SourceAttribution
    from medical_rag.ingestion.medical_context import ApplicabilityRules, MedicalContext
    from medical_rag.ingestion.review_gate import UsageOperation
    from medical_rag.retrieval.hybrid_search import EvidenceQuestion
    from medical_rag.tests.test_hybrid_search import SyntheticEmbedder, _with_embed
    from medical_rag.tests.test_reviewed_corpus import _fixture

    document = _with_embed(_fixture("synthetic", terms="Sync settings"))
    review, = document.reviews
    grant, = document.permission.ranges
    grant = replace(grant, allowed_operations=grant.allowed_operations | {UsageOperation.CITE_WITH_ATTRIBUTION})
    context = MedicalContext(applicability=ApplicabilityRules(frozenset({"settings"}), True, min_age=65))
    document = replace(document, reviews=(replace(review, medical_context=context),),
                       permission=replace(document.permission, ranges=(grant,)))
    key = (document.parsed.document_id, document.version, document.source_file_sha256)
    attribution = SourceAttribution("합성 근거", "합성 발행처", "합성 저자", "https://example.invalid/source",
                                    "https://example.invalid/license", "합성 테스트")
    return ChatKnowledge((document,), SyntheticEmbedder(),
                         lambda _: (EvidenceQuestion("설정 동기화", "settings"),), {key: attribution})


def mock_model(request, **_):
    messages = json.loads(request.data)["messages"]
    last = messages[-1]["content"]
    if "Return exactly one JSON" in messages[0]["content"]:
        last = json.loads(last)["request"]
        content = json.dumps({"name": "read_blood_pressure", "arguments": {"days": 7}} if last == "기록과 의료 근거"
                             else {"name": "record_blood_pressure", "arguments": {
                                 "systolic": 126, "diastolic": 79, "unit": "mmHg",
                                 "measured_at": "2025-01-01T09:00:00+09:00",
                             }})
    else:
        content = "합성 답변"
    return io.StringIO(json.dumps({"message": {"content": content}}))


def exercise_api(app, connect, key):
    from backend.health_records import Series, confirm_record
    from backend.routers.auth import JWT_ALGORITHM, JWT_AUDIENCE, JWT_ISSUER
    from backend.routers.auth import password_hasher
    from backend.measurement_tools import ToolCall, execute_tool

    with closing(connect()) as conn, conn, conn.cursor() as cursor:
        for login in ("fixture", "otherfixture"):
            cursor.execute("INSERT INTO public.member (login_id, password_hash, name, birth_year) "
                           "VALUES (%s, %s, %s, %s)", (login, password_hasher.hash(PASSWORD), login, 1940))
    with TestClient(app) as client:
        tokens = {}
        for login in ("fixture", "otherfixture"):
            response = client.post("/api/auth/login", json={"login_id": login, "password": PASSWORD})
            assert response.status_code == 200, response.text
            tokens[login] = {"Authorization": "Bearer " + response.json()["access_token"]}
        owner, other = tokens["fixture"], tokens["otherfixture"]
        base = "/api/glucose/readings"
        value = {"glucose_mg_dl": 112, "measured_at": "2025-01-01T00:00:00Z"}
        result = client.post(base, headers=other, json=value)
        assert result.status_code == 201, result.text
        path = base + "/" + str(result.json()["reading_id"])
        for method in ("GET", "PUT", "DELETE"):
            args = {"json": value} if method == "PUT" else {}
            assert client.request(method, path, headers=owner, **args).status_code == 404
        assert client.put(path, headers=other, json=value | {"glucose_mg_dl": 113}).status_code == 200
        assert client.get(path, headers=other).json()["glucose_mg_dl"] == 113
        assert client.delete(path, headers=other).status_code == 204
        expired = jwt.encode({"sub": "1", "iss": JWT_ISSUER, "aud": JWT_AUDIENCE,
                              "exp": datetime.now(timezone.utc) - timedelta(seconds=1)}, key, algorithm=JWT_ALGORITHM)
        assert client.get(base, headers={"Authorization": "Bearer " + expired}).status_code == 401
        result = client.post("/api/chat", headers=other, json={"use_health_tools": True,
                             "messages": [{"role": "user", "content":
                                 "혈압 126/79 mmHg를 2025-01-01T09:00:00+09:00 측정 기록으로 저장해 주세요."}]})
        tool = result.json()["tool_results"][0]
        body = {"proposal": tool["proposal"], "token": tool["token"], "confirmed": True}
        endpoint = "/api/chat/measurements/confirm"
        assert client.post(endpoint, headers=owner, json=body).status_code == 403
        expired_proposal = execute_tool(2, ToolCall.model_validate(tool["proposal"]),
                                        now=datetime.now(timezone.utc) - timedelta(minutes=6))
        assert client.post(endpoint, headers=other, json=body | {"token": expired_proposal["token"]}).status_code == 403
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: client.post(endpoint, headers=other, json=body), range(2)))
        assert all(response.status_code == 200 for response in results)
        values = [response.json() for response in results]
        assert values[0]["reading_id"] == values[1]["reading_id"]
        assert sorted(result["replayed"] for result in values) == [False, True]
        assert client.get("/api/blood-pressure/readings", headers=other).json()["count"] == 1
        assert client.get("/api/blood-pressure/readings", headers=owner).json()["count"] == 0

    key_to_rollback = str(uuid4())
    try:
        confirm_record(Series.PRESSURE, 2, {"systolic_mm_hg": 70, "diastolic_mm_hg": 80,
                       "measured_at": datetime.now(timezone.utc), "note": None}, key_to_rollback)
    except HTTPException as error:
        assert error.status_code == 503
    else:
        raise AssertionError("Expected a real PostgreSQL constraint failure")
    with closing(connect()) as conn, conn, conn.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM public.measurement_tool_receipt WHERE confirmation_id=%s", (key_to_rollback,))
        assert cursor.fetchone()[0] == 0
    print("Real PostgreSQL migrations, two members, CRUD, concurrent confirmation and rollback passed", flush=True)


def run(pg_bin, browser):
    suffix = ".exe" if os.name == "nt" else ""
    initdb, pg_ctl = (pg_bin / (name + suffix) for name in ("initdb", "pg_ctl"))
    if not initdb.is_file() or not pg_ctl.is_file():
        raise ValueError("initdb and pg_ctl are required")
    with TemporaryDirectory(prefix="fitif-isolated-db-") as folder:
        root = Path(folder)
        data = root / "cluster"
        password = secrets.token_urlsafe(30)
        password_file = root / "bootstrap-password"
        password_file.write_text(password + "\n", encoding="ascii")
        with socket.socket() as port_probe:
            port_probe.bind(("127.0.0.1", 0))
            port = port_probe.getsockname()[1]
        pg_env = {name: value for name, value in os.environ.items() if not name.upper().startswith("PG")}
        subprocess.run([initdb, "-D", data, "-U", "fitif_fixture", "-A", "scram-sha-256",
                        "--pwfile", password_file, "--no-locale", "-E", "UTF8"], env=pg_env,
                       capture_output=True, check=True)
        password_file.unlink()
        def connect():
            return psycopg2.connect(host="127.0.0.1", port=port, dbname="postgres",
                                    user="fitif_fixture", password=password, connect_timeout=3)

        try:
            subprocess.run([pg_ctl, "-D", data, "-l", root / "postgres.log", "-w", "start",
                            "-o", f"-h 127.0.0.1 -p {port}"], env=pg_env, check=True)
            with closing(connect()) as conn:
                conn.autocommit = True
                with conn.cursor() as cursor:
                    cursor.execute("SELECT current_setting('data_directory'), current_setting('server_version')")
                    data_dir, version = cursor.fetchone()
                    assert Path(data_dir).resolve() == data.resolve()
                    print("Isolated PostgreSQL", version, flush=True)
                    from .step15c2_checks import apply_combined_schema
                    apply_combined_schema(cursor)
            with socket.socket() as frontend_probe:
                frontend_probe.bind(("127.0.0.1", 0))
                frontend_port = frontend_probe.getsockname()[1]
            origin = f"http://127.0.0.1:{frontend_port}"
            key = secrets.token_urlsafe(48)
            env = {"DB_HOST": "127.0.0.1", "DB_PORT": str(port), "DB_NAME": "postgres", "DB_USER": "fitif_fixture",
                   "DB_PASSWORD": password, "JWT_SECRET_KEY": key, "FITIF_GEMMA_MODEL": "synthetic-local",
                   "FITIF_OLLAMA_URL": "http://127.0.0.1:11434", "FITIF_ALLOW_MODEL_MEASUREMENTS": "0",
                   "FITIF_CGM_RELATION": "cgm_reading", "FITIF_ENV": "development", "AUTH_ALLOWED_ORIGINS": origin}
            with patch.dict(os.environ, env):
                from backend.main import app
                app.state.chat_knowledge = fixture_knowledge()
                with patch("backend.routers.gemma_chat.ensure_model_ready"), patch(
                    "backend.routers.gemma_chat.local_opener.open", side_effect=mock_model
                ):
                    exercise_api(app, connect, key)
                    from .step15c2_checks import exercise_combined_api
                    exercise_combined_api(app, connect, origin, PASSWORD)
                    with socket.socket() as web_socket:
                        web_socket.bind(("127.0.0.1", 0))
                        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
                        worker = Thread(target=server.run, kwargs={"sockets": [web_socket]}, daemon=True)
                        worker.start()
                        try:
                            deadline = monotonic() + 10
                            while not server.started and worker.is_alive() and monotonic() < deadline:
                                sleep(.05)
                            assert server.started, "Local FastAPI server did not start"
                            # The browser harness receives just a localhost HTTP port, not DB credentials.
                            child_env = {name: value for name, value in pg_env.items()
                                         if not name.upper().startswith(("DB_", "JWT_", "FITIF_"))}
                            child_env["FITIF_TEST_BACKEND_PORT"] = str(web_socket.getsockname()[1])
                            child_env["FITIF_TEST_FRONTEND_PORT"] = str(frontend_port)
                            subprocess.run(["node", "tests/measurement-flow.mjs", browser],
                                           cwd=ROOT / "frontend", env=child_env, check=True, timeout=90)
                        finally:
                            server.should_exit = True
                            worker.join(10)
        finally:
            if (data / "postmaster.pid").exists():
                subprocess.run([pg_ctl, "-D", data, "-m", "fast", "-w", "stop"], env=pg_env, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pg-bin", type=Path, required=True)
    parser.add_argument("--browser", type=Path, required=True)
    args = parser.parse_args()
    run(args.pg_bin.resolve(), args.browser.resolve())
