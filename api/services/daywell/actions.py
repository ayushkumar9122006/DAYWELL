"""Proposed actions, their approval state and audit trail, and agent run records.

Nothing here runs without ``approve``. An action is claimed with one conditional
UPDATE, so a double click or two tabs cannot execute it twice. It is marked
``succeeded`` only after the underlying service returns a result. Actions built
from demonstration data end as ``simulated`` and touch nothing.
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from api.services.daywell import outlook
from api.services.sqlite_connect import connect_closing
from config.settings import settings

logger = logging.getLogger(__name__)

# kind -> parameters the user may change before approving
EDITABLE = {
    "create_task": {"description", "due_date"},
    "create_draft": {"to", "subject", "body"},
    "send_draft": set(),  # what is sent is exactly the draft that was reviewed
    "create_event": {"title", "start", "end"},
    "remember": {"content"},
    "notice": set(),  # something to look at; approving only acknowledges it
}
OPEN_STATES = ("pending", "snoozed", "failed")
_EMAIL = re.compile(r"^[^@\s,<>]+@[^@\s,<>]+\.[^@\s,<>]+$")


class ActionError(Exception):
    """A request that cannot be honoured; the message is safe to show."""

    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


class ActionStore:
    def __init__(self, path: str | None = None):
        self.path = str(path or Path(settings.chroma_path).parent / "daywell.db")
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with connect_closing(self.path) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS actions (
                    id TEXT PRIMARY KEY, dedupe_key TEXT UNIQUE NOT NULL, kind TEXT NOT NULL,
                    title TEXT NOT NULL, reason TEXT NOT NULL, source TEXT NOT NULL, params TEXT NOT NULL,
                    demo INTEGER NOT NULL, status TEXT NOT NULL, result TEXT, snooze_until TEXT,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS actions_status ON actions(status, created_at);
                CREATE TABLE IF NOT EXISTS audit (
                    id INTEGER PRIMARY KEY, action_id TEXT NOT NULL, event TEXT NOT NULL,
                    detail TEXT, at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, request TEXT NOT NULL, trace TEXT NOT NULL,
                    status TEXT NOT NULL, duration_ms INTEGER NOT NULL, tokens INTEGER NOT NULL,
                    at TEXT NOT NULL);
            """)

    def _rows(self, sql: str, args: tuple = ()) -> list[dict]:
        with connect_closing(self.path, timeout=10) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(r) for r in conn.execute(sql, args)]

    def _write(self, sql: str, args: tuple) -> int:
        with connect_closing(self.path, timeout=10) as conn:
            return conn.execute(sql, args).rowcount

    def _audit(self, action_id: str, event: str, detail: str = "") -> None:
        self._write("INSERT INTO audit(action_id, event, detail, at) VALUES (?,?,?,?)",
                    (action_id, event, detail, _utc()))

    def propose(self, *, dedupe_key: str, kind: str, title: str, reason: str,
                source: dict, params: dict, demo: bool) -> bool:
        """Add a suggestion once. A dismissed or finished one never comes back."""
        if kind not in EDITABLE:
            raise ActionError(f"unknown action kind {kind!r}", 422)
        action_id = uuid.uuid4().hex[:12]
        now = _utc()
        added = self._write(
            "INSERT OR IGNORE INTO actions VALUES (?,?,?,?,?,?,?,?,'pending',NULL,NULL,?,?)",
            (action_id, dedupe_key, kind, title[:200], reason[:400], json.dumps(source),
             json.dumps(params), int(demo), now, now))
        if added:
            self._audit(action_id, "proposed")
        return bool(added)

    @staticmethod
    def _decode(row: dict) -> dict:
        row["source"] = json.loads(row["source"])
        row["params"] = json.loads(row["params"])
        row["demo"] = bool(row["demo"])
        row["editable"] = sorted(EDITABLE[row["kind"]])
        row.pop("dedupe_key", None)
        return row

    def get(self, action_id: str) -> dict:
        rows = self._rows("SELECT * FROM actions WHERE id=?", (action_id,))
        if not rows:
            raise ActionError("Action not found", 404)
        return self._decode(rows[0])

    def list(self, limit: int = 100, demo: bool | None = None) -> list[dict]:
        # A snooze that has passed is pending again.
        self._write("UPDATE actions SET status='pending', snooze_until=NULL "
                    "WHERE status='snoozed' AND snooze_until<=?", (_utc(),))
        where, args = "", ()
        if demo is not None:
            where, args = "WHERE demo=? ", (int(demo),)
        rows = self._rows(f"SELECT * FROM actions {where}ORDER BY created_at DESC LIMIT ?", (*args, limit))
        return [self._decode(r) for r in rows]

    def audit_log(self, action_id: str) -> list[dict]:
        return self._rows("SELECT event, detail, at FROM audit WHERE action_id=? ORDER BY id", (action_id,))

    def _transition(self, action_id: str, sets: str, args: tuple) -> None:
        marks = ",".join("?" * len(OPEN_STATES))
        changed = self._write(f"UPDATE actions SET {sets}, updated_at=? WHERE id=? AND status IN ({marks})",
                              (*args, _utc(), action_id, *OPEN_STATES))
        if not changed:
            status = self.get(action_id)["status"]
            raise ActionError(f"Action is already {status}")

    def reject(self, action_id: str) -> dict:
        self._transition(action_id, "status='rejected'", ())
        self._audit(action_id, "rejected")
        return self.get(action_id)

    def snooze(self, action_id: str, until: datetime) -> dict:
        until = until.astimezone(timezone.utc)
        if until <= datetime.now(timezone.utc):
            raise ActionError("Snooze time must be in the future", 422)
        self._transition(action_id, "status='snoozed', snooze_until=?", (until.isoformat(),))
        self._audit(action_id, "snoozed", until.isoformat())
        return self.get(action_id)

    def approve(self, action_id: str, edits: dict | None = None) -> dict:
        action = self.get(action_id)
        edits = edits or {}
        extra = set(edits) - EDITABLE[action["kind"]]
        if extra:
            raise ActionError(f"These fields cannot be edited: {', '.join(sorted(extra))}", 422)
        params = {**action["params"], **edits}
        _validate(action["kind"], params)
        self._transition(action_id, "status='executing', params=?", (json.dumps(params),))
        self._audit(action_id, "approved", "edited: " + ", ".join(sorted(edits)) if edits else "")

        if action["demo"]:
            return self._finish(action_id, "simulated",
                                "Demonstration data: nothing was created, sent or changed.")
        try:
            result = _execute(action["kind"], params)
        except Exception as e:  # noqa: BLE001
            logger.warning("Action %s (%s) failed: %s", action_id, action["kind"], type(e).__name__)
            message = str(e) if isinstance(e, ActionError) else f"The operation failed ({type(e).__name__})."
            return self._finish(action_id, "failed", message)
        done = self._finish(action_id, "succeeded", result["message"])
        if result.get("follow_up"):
            self.propose(demo=False, source=action["source"], **result["follow_up"])
        return done

    def _finish(self, action_id: str, status: str, message: str) -> dict:
        self._write("UPDATE actions SET status=?, result=?, updated_at=? WHERE id=?",
                    (status, message, _utc(), action_id))
        self._audit(action_id, status, message)
        return self.get(action_id)

    def record_run(self, request: str, trace: list[dict], status: str, duration_ms: int, tokens: int) -> str:
        run_id = uuid.uuid4().hex[:12]
        self._write("INSERT INTO runs VALUES (?,?,?,?,?,?,?)",
                    (run_id, request[:500], json.dumps(trace), status, duration_ms, tokens, _utc()))
        return run_id

    def runs(self, limit: int = 30) -> list[dict]:
        rows = self._rows("SELECT * FROM runs ORDER BY at DESC LIMIT ?", (limit,))
        for row in rows:
            row["trace"] = json.loads(row["trace"])
        return rows


def _validate(kind: str, params: dict) -> None:
    def need(name: str) -> str:
        value = params.get(name)
        if not isinstance(value, str) or not value.strip():
            raise ActionError(f"'{name}' is required", 422)
        return value

    if kind == "create_task":
        need("description")
        if params.get("due_date"):
            try:
                datetime.strptime(params["due_date"], "%Y-%m-%d")
            except (TypeError, ValueError):
                raise ActionError("'due_date' must be YYYY-MM-DD", 422) from None
    elif kind == "create_draft":
        if not _EMAIL.match(need("to")):
            raise ActionError("'to' must be a single email address", 422)
        need("body")
        if "\n" in need("subject") or "\r" in params["subject"]:
            raise ActionError("'subject' must be a single line", 422)
    elif kind == "send_draft":
        need("draft_id"), need("account")
    elif kind == "create_event":
        need("title")
        try:
            start, end = datetime.fromisoformat(need("start")), datetime.fromisoformat(need("end"))
        except ValueError:
            raise ActionError("'start' and 'end' must be ISO date-times", 422) from None
        if not start.tzinfo or not end.tzinfo or end <= start:
            raise ActionError("Times need a time zone and the end must be after the start", 422)
    elif kind == "remember":
        need("content")


def _account(params: dict):
    from api.services.google_auth import resolve_account

    return resolve_account(params.get("account", "personal"))


def _execute(kind: str, params: dict) -> dict:
    """Perform an approved action through the existing services."""
    if kind == "create_task":
        from api.services.task_manager import get_task_manager

        task = get_task_manager().create(description=" ".join(params["description"].split()),
                                         due_date=params.get("due_date") or None, tags=["daywell"])
        return {"message": f"Task created ({task.id})."}
    if kind == "notice":
        return {"message": "Acknowledged."}
    if kind == "remember":
        from api.services.memory_store import get_memory_store

        store = get_memory_store()
        if store.find_duplicate(params["content"]):
            return {"message": "Already in memory."}
        store.create_memory(params["content"])
        return {"message": "Saved to memory."}
    if params.get("account") == outlook.ACCOUNT and kind in ("create_draft", "send_draft", "create_event"):
        return _execute_outlook(kind, params)
    if kind == "create_draft":
        from api.services.gmail import get_gmail_service

        draft = get_gmail_service(_account(params)).create_draft(
            to=params["to"], subject=params["subject"], body=params["body"])
        if not draft:
            raise ActionError("Gmail did not accept the draft.")
        return _drafted("Gmail", params.get("account", "personal"), draft.draft_id, params)
    if kind == "send_draft":
        from api.services.gmail import get_gmail_service

        if not get_gmail_service(_account(params)).send_draft(params["draft_id"]):
            raise ActionError("Gmail did not send the draft. Check Gmail before retrying.")
        return {"message": "Email sent."}
    if kind == "create_event":
        from api.services.calendar import get_calendar_service

        event = get_calendar_service(_account(params)).create_event(
            title=params["title"], start_time=params["start"], end_time=params["end"])
        return {"message": f"Calendar event created: {event.title}."}
    raise ActionError(f"unknown action kind {kind!r}", 422)


def _drafted(where: str, account: str, draft_id: str, params: dict) -> dict:
    return {
        "message": f"Draft saved in {where}. It has not been sent.",
        "follow_up": {
            "dedupe_key": f"send:{account}:{draft_id}", "kind": "send_draft",
            "title": f"Send the draft to {params['to']}",
            "reason": "The draft is saved. Sending needs a separate approval.",
            "params": {"draft_id": draft_id, "account": account, "to": params["to"],
                       "subject": params["subject"], "body": params["body"]},
        },
    }


def _execute_outlook(kind: str, params: dict) -> dict:
    try:
        if kind == "create_draft":
            draft_id = outlook.create_draft(params["to"], params["subject"], params["body"])
            return _drafted("Outlook", outlook.ACCOUNT, draft_id, params)
        if kind == "send_draft":
            outlook.send_draft(params["draft_id"])
            return {"message": "Email sent."}
        title = outlook.create_event(params["title"], params["start"], params["end"])
        return {"message": f"Calendar event created: {title}."}
    except outlook.OutlookError as e:
        raise ActionError(str(e)) from None


_store: ActionStore | None = None
_lock = threading.Lock()


def get_action_store() -> ActionStore:
    global _store
    with _lock:
        if _store is None:
            _store = ActionStore()
        return _store
