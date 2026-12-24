"""DAYWELL workspace API.

These routes are not MCP tools: approving an action is something only the person
at the workspace does, never an agent. Cross-site browser requests are refused
by ``RequestOriginMiddleware`` like every other state-changing route.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field

from api.services.daywell import briefing, coordinator, intelligence, sources
from api.services.daywell.actions import ActionError, get_action_store
from api.routes.memories import CONNECTED_APP_HEADER

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/daywell", tags=["daywell"])


class AskRequest(BaseModel):
    request: str = Field(min_length=2, max_length=500)
    use_llm: bool = False


class ApproveRequest(BaseModel):
    edits: dict[str, str] = Field(default_factory=dict)


class SnoozeRequest(BaseModel):
    minutes: int = Field(ge=5, le=60 * 24 * 30)


def _refuse_apps(connected_app: Optional[str]) -> None:
    if connected_app is not None:
        raise HTTPException(status_code=403, detail="Actions are approved in the DAYWELL workspace only.")


def _action(call):
    try:
        return call()
    except ActionError as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from None


# The fetch routes are plain `def` so FastAPI runs their blocking I/O off the event loop.
@router.get("/overview")
def overview():
    store = get_action_store()
    data = briefing.daily()
    demo = data["mode"] == "demo"
    actions = store.list(demo=demo)
    data["pending_actions"] = [a for a in actions if a["status"] == "pending"]
    data["recent_activity"] = [a for a in actions if a["status"] not in ("pending", "snoozed")][:6]
    data["recent_runs"] = store.runs(limit=4)
    return data


@router.get("/weekly")
def weekly():
    return briefing.weekly()


@router.get("/inbox")
def inbox(
    q: str = Query("", max_length=200),
    sender: str = Query("", max_length=200),
    days: int = Query(14, ge=1, le=180),
    category: str = Query("", max_length=40),
    show: str = Query("all", pattern="^(all|important|urgent|unanswered|deadlines)$"),
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    messages, warnings = sources.fetch_messages(query=q, sender=sender, days=days, limit=100)
    selected = sources.unanswered(messages) if show == "unanswered" else messages
    if show in ("important", "urgent"):
        selected = [m for m in selected if m[show]]
    elif show == "deadlines":
        selected = [m for m in selected if m["deadlines"]]
    if category:
        selected = [m for m in selected if m["category"] == category]
    page = [{k: v for k, v in m.items() if k != "body"} for m in selected[offset:offset + limit]]
    return {"mode": sources.mode(), "total": len(selected), "messages": page, "warnings": warnings,
            "categories": sorted({m["category"] for m in messages})}


@router.get("/threads/{thread_id}")
def thread(thread_id: str, account: str = "personal"):
    try:
        messages = sources.fetch_thread(thread_id, account)
    except Exception as e:  # noqa: BLE001
        logger.warning("Thread fetch failed: %s", type(e).__name__)
        raise HTTPException(status_code=502, detail="Gmail could not be reached.") from None
    if not messages:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"messages": messages}


@router.get("/calendar")
def calendar(start: Optional[str] = None, days: int = Query(7, ge=1, le=42)):
    try:
        day = datetime.fromisoformat(start).date() if start else sources.now().date()
    except ValueError:
        raise HTTPException(status_code=422, detail="start must be YYYY-MM-DD") from None
    begin = datetime.combine(day, datetime.min.time(), sources.tz())
    events, warnings = sources.fetch_events(begin, begin + timedelta(days=days))
    return {
        "mode": sources.mode(), "timezone": str(sources.tz()), "start": day.isoformat(), "days": days,
        "events": events, "conflicts": intelligence.find_conflicts(events),
        "free_today": intelligence.free_slots(events, day, sources.tz()), "warnings": warnings,
    }


@router.get("/knowledge")
def knowledge(q: str = Query(min_length=2, max_length=200)):
    """Search mail, calendar, tasks, memory and documents together, with sources."""
    terms = coordinator.keywords(q) or [q.lower()]
    results, warnings = [], []
    for name, agent in coordinator.AGENTS.items():
        try:
            items, agent_warnings = agent(q, terms)
        except Exception as e:  # noqa: BLE001
            logger.warning("Knowledge search %s failed: %s", name, type(e).__name__)
            items, agent_warnings = [], [f"{name} search is unavailable."]
        # Agents fall back to recent items; a search result must actually match.
        results += [i for i in items if name == "documents"
                    or coordinator._matches(f"{i['title']} {i.get('who', '')} {i.get('excerpt', '')}", terms)]
        warnings += agent_warnings
    return {"mode": sources.mode(), "results": results, "warnings": warnings}


@router.post("/ask")
def ask(body: AskRequest):
    return coordinator.run(body.request.strip(), use_llm=body.use_llm)


@router.get("/runs")
def runs(limit: int = Query(30, ge=1, le=100)):
    return {"runs": get_action_store().runs(limit)}


@router.get("/actions")
def actions():
    return {"actions": get_action_store().list(demo=sources.mode() == "demo")}


@router.get("/actions/{action_id}/audit")
def audit(action_id: str):
    store = get_action_store()
    _action(lambda: store.get(action_id))
    return {"events": store.audit_log(action_id)}


@router.post("/actions/{action_id}/approve")
def approve(action_id: str, body: ApproveRequest,
            connected_app: Optional[str] = Header(None, alias=CONNECTED_APP_HEADER)):
    _refuse_apps(connected_app)
    return _action(lambda: get_action_store().approve(action_id, body.edits))


@router.post("/actions/{action_id}/reject")
def reject(action_id: str, connected_app: Optional[str] = Header(None, alias=CONNECTED_APP_HEADER)):
    _refuse_apps(connected_app)
    return _action(lambda: get_action_store().reject(action_id))


@router.post("/actions/{action_id}/snooze")
def snooze(action_id: str, body: SnoozeRequest,
           connected_app: Optional[str] = Header(None, alias=CONNECTED_APP_HEADER)):
    _refuse_apps(connected_app)
    until = sources.now() + timedelta(minutes=body.minutes)
    return _action(lambda: get_action_store().snooze(action_id, until))


@router.get("/integrations")
def integrations():
    from config.settings import settings

    connected = [a.value for a in sources.connected_accounts()]
    state = f"Connected: {', '.join(connected)}" if connected else "Not connected"
    setup = ("Add config/credentials-personal.json from Google Cloud Console, then run "
             "scripts/authenticate_google.py.")
    return {"mode": sources.mode(), "integrations": [
        {"name": "Gmail", "connected": bool(connected), "status": state, "setup": setup},
        {"name": "Google Calendar", "connected": bool(connected), "status": state, "setup": setup},
        {"name": "Google Drive", "connected": bool(connected), "status": state, "setup": setup},
        {"name": "Notes and documents (vault)", "connected": settings.vault_path.exists(),
         "status": "Folder found" if settings.vault_path.exists() else "Vault folder not found",
         "setup": "Set LIFEOS_VAULT_PATH to your notes folder."},
        {"name": "Outlook mail and calendar", "connected": False, "status": "Not supported",
         "setup": "No Microsoft integration exists yet."},
    ]}
