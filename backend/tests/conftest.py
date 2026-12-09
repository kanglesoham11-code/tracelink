import os
import tempfile
from pathlib import Path

import pytest

TMP = Path(tempfile.mkdtemp(prefix="sentinel-pytest-"))
os.environ.setdefault("SENTINEL_DB", str(TMP / "sentinel.db"))
os.environ.setdefault("SENTINEL_SEED_SHIPMENTS", "180")
os.environ.setdefault("SENTINEL_LLM_BACKEND", "offline")
os.environ.setdefault("SENTINEL_EVAL_REPORT", str(TMP / "report.md"))


@pytest.fixture(scope="session")
def seeded():
    from app.db import db, init_db, reset_db
    from app.rules import detect_all, load_bundles
    from app.simulator import seed

    init_db()
    with db() as conn:
        reset_db()
        seed(conn, shipments=320, seed_value=7)
        detect_all(conn, load_bundles(conn))
    yield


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
