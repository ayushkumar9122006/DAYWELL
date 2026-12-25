"""Outlook (with Microsoft Graph faked) and document upload. Synthetic data only."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import daywell as routes
from api.services.daywell import actions, outlook, sources, uploads
from config.settings import settings

pytestmark = pytest.mark.unit
ZONE = ZoneInfo("America/New_York")


class FakeResponse:
    def __init__(self, status, data):
        self.status_code, self._data, self.content = status, data, b"{}"

    def json(self):
        return self._data


@pytest.fixture
def graph(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "ms_client_id", "synthetic-client")
    monkeypatch.setattr(settings, "chroma_path", tmp_path / "data" / "chromadb")
    calls = []

    def request(method, url, **kwargs):
        calls.append((method, url, kwargs.get("json")))
        if url.endswith("/me"):
            return FakeResponse(200, {"mail": "me@example.com"})
        if url.endswith("/me/messages") and method == "POST":
            return FakeResponse(201, {"id": "draft-1"})
        if url.endswith("/me/messages"):
            return FakeResponse(200, {"value": [{
                "id": "m1", "conversationId": "c1", "subject": "Synthetic question",
                "from": {"emailAddress": {"address": "Alex@example.com", "name": "Alex Chen"}},
                "body": {"content": "<p>Could you confirm?</p>"}, "isRead": False,
                "receivedDateTime": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}]})
        if url.endswith("/me/calendarView"):
            return FakeResponse(200, {"value": [{
                "id": "e1", "subject": "Synthetic sync",
                "start": {"dateTime": "2030-01-02T15:00:00.0000000"},
                "end": {"dateTime": "2030-01-02T16:00:00.0000000"}}]})
        return FakeResponse(202, {})

    def post(url, **kwargs):
        if url.endswith("devicecode"):
            return FakeResponse(200, {"device_code": "secret-device", "user_code": "ABC123",
                                      "verification_uri": "https://example.com/device"})
        return FakeResponse(200, {"access_token": "a", "refresh_token": "r", "expires_in": 3600})

    monkeypatch.setattr(outlook.httpx, "request", request)
    monkeypatch.setattr(outlook.httpx, "post", post)
    monkeypatch.setattr(sources, "connected_accounts", lambda: [])
    return calls


def _client():
    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app)


def test_sign_in_keeps_secrets_server_side(graph):
    client = _client()
    started = client.post("/api/daywell/outlook/connect")
    assert started.json()["user_code"] == "ABC123" and "secret-device" not in started.text
    assert client.post("/api/daywell/outlook/finish").json() == {"connected": True}
    assert outlook.token_path().stat().st_mode & 0o777 == 0o600
    assert sources.mode() == "live"
    client.delete("/api/daywell/outlook")
    assert not outlook.connected()


def test_mail_and_events_are_normalised(graph):
    outlook.start_sign_in(), outlook.finish_sign_in()
    messages, warnings = sources.fetch_messages()
    assert not warnings and messages[0]["account"] == "outlook"
    assert messages[0]["body"] == "Could you confirm?" and messages[0]["needs_reply"]
    events = outlook.events(ZONE, datetime(2030, 1, 1, tzinfo=ZONE), datetime(2030, 1, 3, tzinfo=ZONE))
    assert events[0]["start"] == "2030-01-02T10:00:00-05:00"


def test_approved_reply_goes_to_outlook_and_sending_waits(graph, tmp_path):
    outlook.start_sign_in(), outlook.finish_sign_in()
    store = actions.ActionStore(tmp_path / "daywell.db")
    store.propose(dedupe_key="k", kind="create_draft", title="t", reason="r", source={}, demo=False,
                  params={"to": "alex@example.com", "subject": "Re", "body": "Hi", "account": "outlook"})
    done = store.approve(store.list()[0]["id"])
    assert done["status"] == "succeeded" and "Outlook" in done["result"]
    assert [a["kind"] for a in store.list() if a["status"] == "pending"] == ["send_draft"]
    assert not any(url.endswith("/send") for _, url, _ in graph)


def test_upload_saves_without_overwriting_and_refuses_other_types(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "vault_path", tmp_path)
    indexed = []
    monkeypatch.setattr(uploads, "_index", indexed.append)
    client = _client()
    send = lambda name, data: client.post("/api/daywell/documents", files={"file": (name, data)})  # noqa: E731
    assert send("../../notes.txt", b"synthetic note").json() == {"name": "notes.md", "indexed": True}
    assert send("notes.txt", b"another").json()["name"] == "notes 2.md"
    assert (tmp_path / uploads.FOLDER / "notes.md").read_text() == "synthetic note"
    assert send("photo.pdf", b"%PDF").status_code == 422
    assert send("binary.txt", b"\xff\x00").status_code == 422
    assert len(indexed) == 2
