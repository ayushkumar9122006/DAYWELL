"""Sign-in, meeting preparation, notices and memory expiry. Synthetic data only."""
import base64
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import daywell as routes
from api.services import access_control
from api.services.daywell import actions as actions_module
from api.services.daywell import sources
from api.services.memory_store import MemoryStore

pytestmark = pytest.mark.unit

BROWSER = {"user-agent": "Mozilla/5.0"}


def _basic(password):
    return {"authorization": "Basic " + base64.b64encode(f"me:{password}".encode()).decode(), **BROWSER}


def _app(password="synthetic-pass", peer="127.0.0.1"):
    app = FastAPI()
    app.add_middleware(access_control.AccessPasswordMiddleware, get_password=lambda: password)

    @app.get("/health")
    @app.get("/private")
    def ok():
        return {"ok": True}

    return TestClient(app, client=(peer, 50000))


def test_sign_in_is_off_without_a_password():
    assert _app(password="").get("/private", headers=BROWSER).status_code == 200


def test_browsers_and_remote_callers_need_the_password():
    local = _app()
    challenge = local.get("/private", headers=BROWSER)
    assert challenge.status_code == 401 and "Basic" in challenge.headers["www-authenticate"]
    assert local.get("/private", headers=_basic("wrong")).status_code == 401
    assert local.get("/private", headers=_basic("synthetic-pass")).status_code == 200
    assert _app(peer="192.0.2.10").get("/private").status_code == 401
    assert local.get("/health", headers=BROWSER).status_code == 200


def test_local_programs_pass_but_proxied_ones_do_not():
    local = _app()
    assert local.get("/private").status_code == 200
    assert local.get("/private", headers={"x-forwarded-for": "192.0.2.1"}).status_code == 401


def test_repeated_guesses_are_limited():
    client = _app()
    for _ in range(access_control.MAX_FAILURES):
        client.get("/private", headers=_basic("wrong"))
    assert client.get("/private", headers=_basic("synthetic-pass")).status_code == 429


def test_memory_expiry_and_duplicates(tmp_path):
    store = MemoryStore(str(tmp_path / "memories.json"))
    memory = store.create_memory("I prefer morning meetings.")
    assert store.find_duplicate("  i PREFER morning meetings ").id == memory.id

    store.set_expiry(memory.id, datetime.now() + timedelta(days=1))
    assert MemoryStore(str(tmp_path / "memories.json")).list_memories()[0].expires_at
    store.update_memory(memory.id, "I prefer early meetings.")
    assert store.get_memory(memory.id).expires_at

    store.set_expiry(memory.id, datetime.now() - timedelta(seconds=1))
    assert store.list_memories() == [] and store.get_memory(memory.id) is None


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(actions_module, "_store", actions_module.ActionStore(tmp_path / "daywell.db"))
    monkeypatch.setattr(sources, "connected_accounts", lambda: [])
    monkeypatch.delenv("LIFEOS_DAYWELL_DEMO", raising=False)
    monkeypatch.setattr(sources, "search_documents", lambda q, limit=8: ([], []))
    overdue = SimpleNamespace(id="t1", description="Synthetic report", status="todo",
                              due_date="2000-01-01", priority="", done_date=None)
    monkeypatch.setattr("api.services.task_manager.get_task_manager",
                        lambda: SimpleNamespace(list_tasks=lambda: [overdue]))
    store = MemoryStore(str(tmp_path / "memories.json"))
    monkeypatch.setattr(routes, "get_memory_store", lambda: store)
    monkeypatch.setattr("api.services.memory_store.get_memory_store", lambda: store)
    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app)


def test_meeting_preparation_separates_facts_from_guesses(client):
    result = client.get("/api/daywell/prepare", params={"event_id": "demo-e1"}).json()
    assert [m["sender_name"] for m in result["facts"]["emails"]] == ["Priya Raman"]
    assert result["inferred"]["purpose"].startswith("Likely interview")
    assert result["suggestions"]
    assert client.get("/api/daywell/prepare", params={"event_id": "nope"}).status_code == 404


def test_notices_cover_conflicts_overdue_tasks_and_follow_ups(client):
    pending = client.get("/api/daywell/overview").json()["pending_actions"]
    titles = [a["title"] for a in pending if a["kind"] == "notice"]
    for prefix in ("Two meetings overlap", "Overdue:", "Consider following up"):
        assert any(t.startswith(prefix) for t in titles), prefix


def test_memory_routes(client):
    body = {"content": "Synthetic preference", "expires_on": "2999-01-01"}
    created = client.post("/api/daywell/memories", json=body).json()
    assert client.post("/api/daywell/memories", json=body).status_code == 409
    assert client.get("/api/daywell/memories").json()["memories"][0]["expires_at"]
    cleared = client.put(f"/api/daywell/memories/{created['id']}/expiry", json={"expires_on": None}).json()
    assert "expires_at" not in cleared
    assert client.put(f"/api/daywell/memories/{created['id']}/expiry",
                      json={"expires_on": "2000-01-01"}).status_code == 422
