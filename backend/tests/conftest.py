import os
import tempfile
from pathlib import Path

import pytest

TMP = Path(tempfile.mkdtemp(prefix="sentinel-pytest-"))
os.environ.setdefault("SENTINEL_SEED_SHIPMENTS", "180")
os.environ.setdefault("SENTINEL_LLM_BACKEND", "offline")
os.environ.setdefault("SENTINEL_EVAL_REPORT", str(TMP / "report.md"))


@pytest.fixture(scope="session")
def seeded():
    import psycopg
    from urllib.parse import quote, urlparse, urlunparse
    from app import config
    from app.db import close_pool, db, init_db, reset_db
    from app.rules import detect_all, load_bundles
    from app.simulator import seed

    base_url = config.database_url()
    test_schema = "pytest_sentinel"
    if base_url:
        with psycopg.connect(base_url, autocommit=True) as admin_conn:
            admin_conn.execute(f"DROP SCHEMA IF EXISTS {test_schema} CASCADE")
            admin_conn.execute(f"CREATE SCHEMA {test_schema}")
        parsed = urlparse(base_url)
        opt = quote(f"-csearch_path={test_schema}", safe="")
        sep = "&" if parsed.query else ""
        os.environ["DATABASE_URL"] = urlunparse(parsed._replace(query=f"{parsed.query}{sep}options={opt}"))
        close_pool()

    init_db()
    with db() as conn:
        reset_db()
        seed(conn, shipments=320, seed_value=7)
        detect_all(conn, load_bundles(conn))
    try:
        yield
    finally:
        close_pool()
        if base_url:
            os.environ["DATABASE_URL"] = base_url
            with psycopg.connect(base_url, autocommit=True) as admin_conn:
                admin_conn.execute(f"DROP SCHEMA IF EXISTS {test_schema} CASCADE")


@pytest.fixture(scope="session")
def client(seeded):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def analyst_token(client):
    response = client.post("/api/auth/login", json={"tenant_id": "tn-meridian"})
    assert response.status_code == 200
    return response.json()["access_token"]
