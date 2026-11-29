"""API and review pages against a real database (SQLite here, PostgreSQL in
CI when CHANGEFLOW_TEST_POSTGRES_URL is set)."""
import os
import time

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    url = os.environ.get("CHANGEFLOW_TEST_POSTGRES_URL") or f"sqlite:///{tmp_path / 'api.db'}"
    monkeypatch.setenv("CHANGEFLOW_DATABASE_URL", url)
    from changeflow import service, store
    from changeflow.config import get_settings
    for f in (get_settings, service.app, store.engine, store.checkpointer):
        f.cache_clear()
    if url.startswith("postgres"):
        store.Base.metadata.drop_all(store.engine(url))
        store.Base.metadata.create_all(store.engine(url))
    from changeflow.api.app import app
    yield TestClient(app)
    for f in (get_settings, service.app, store.engine):
        f.cache_clear()


def wait(client, run_id, timeout=60):
    t = time.time()
    while time.time() - t < timeout:
        r = client.get(f"/api/runs/{run_id}").json()
        if r["status"] != "running":
            return r
        time.sleep(0.2)
    raise TimeoutError


def test_submit_review_flow(client, ecrs):
    e = ecrs["ECR-06"]
    run_id = client.post("/api/change-requests", json={"title": e["title"], "description": e["description"],
                                                       "id": e["id"]}).json()["run_id"]
    r = wait(client, run_id)
    assert r["status"] == "awaiting_review" and r["change_class"] == "A"
    assert any(p["id"] == run_id for p in client.get("/api/reviews/pending").json())
    page = client.get(f"/runs/{run_id}")
    assert page.status_code == 200 and "Your review is needed" in page.text
    assert client.post(f"/api/runs/{run_id}/review", json={"decision": "approve", "reviewer": "souad"}).json()[
        "status"] == "approved"
    assert client.post(f"/api/runs/{run_id}/review", json={"decision": "approve", "reviewer": "x"}).status_code == 409
    tr = client.get(f"/api/runs/{run_id}/trace").json()
    assert tr["summary"]["total"]["tool_calls"] > 0
    assert {"requirements", "research", "risk", "planning", "reporting"} <= set(tr["summary"]["by_node"])


def test_validation_and_token(client, monkeypatch):
    assert client.post("/api/change-requests", json={"title": "x", "description": "short"}).status_code == 422
    from changeflow.config import get_settings
    monkeypatch.setenv("CHANGEFLOW_API_TOKEN", "s3cret")
    get_settings.cache_clear()
    body = {"title": "Some change", "description": "A description that is long enough."}
    assert client.post("/api/change-requests", json=body).status_code == 401
    assert client.post("/api/change-requests", json=body, headers={"Authorization": "Bearer s3cret"}).status_code == 202


def test_pages_and_metrics(client):
    assert client.get("/").status_code == 200
    assert client.get("/health").json()["status"] == "ok"
    assert "runs" in client.get("/api/metrics").json()
