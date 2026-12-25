"""Where workspace data comes from: connected Google and Outlook accounts, or demo data.

Demo data is used only when no account is connected, and is labelled on
every item. A failing live account is reported in ``warnings`` rather than shown
as an empty inbox.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from api.services.daywell import demo, intelligence, outlook
from api.services.daywell.safety import looks_like_injection, to_plain_text
from api.services.google_auth import get_configured_accounts, get_google_auth
from config.settings import settings

logger = logging.getLogger(__name__)


def tz() -> ZoneInfo:
    return ZoneInfo(settings.timezone)


def now() -> datetime:
    return datetime.now(tz())


def connected_accounts() -> list:
    accounts = []
    for account in get_configured_accounts():
        try:
            auth = get_google_auth(account)
            if auth.credentials_path.exists() and auth.is_authenticated:
                accounts.append(account)
        except Exception as e:  # noqa: BLE001
            logger.warning("Google account check failed: %s", type(e).__name__)
    return accounts


def mode() -> str:
    """``live``, ``demo`` or ``disconnected``."""
    if connected_accounts() or outlook.connected():
        return "live"
    if os.environ.get("LIFEOS_DAYWELL_DEMO", "auto").strip().lower() in ("off", "0", "false"):
        return "disconnected"
    return "demo"


def _analyzed(message: dict) -> dict:
    text = to_plain_text(message.get("body") or message.get("snippet"))
    sent = datetime.fromisoformat(message["date"])
    suspicious = looks_like_injection(f"{message['subject']}\n{text}")
    analysis = intelligence.analyze_message(
        subject=message["subject"], text=text, sender=message["sender"], sent=sent.date(),
        from_me=message["from_me"], bulk=message["bulk"], unread=message["unread"])
    if suspicious:
        analysis.update(important=False, needs_reply=False, deadlines=[], action_items=[],
                        reasons=["contains text that reads like instructions to an assistant"])
    return {**message, "body": text, "suspicious": suspicious,
            "summary": intelligence.summarize(text), **analysis}


def _email_dict(m, account) -> dict:
    sent = m.date
    if sent.tzinfo is None:
        sent = sent.replace(tzinfo=tz())
    return {
        "id": m.message_id, "thread_id": m.thread_id, "sender_name": m.sender_name, "sender": m.sender,
        "subject": m.subject, "body": m.body, "snippet": m.snippet, "date": sent.astimezone(tz()).isoformat(),
        "unread": "UNREAD" in m.labels, "from_me": "SENT" in m.labels, "bulk": m.bulk,
        "attachments": list(m.attachments), "account": account.value, "provider": "gmail",
        "link": f"https://mail.google.com/mail/u/0/#all/{m.thread_id}", "demo": False,
    }


def fetch_messages(query: str = "", days: int = 14, limit: int = 40, sender: str = "") -> tuple[list[dict], list[str]]:
    """Recent messages, newest first, with analysis attached."""
    current = mode()
    warnings: list[str] = []
    messages: list[dict] = []
    if current == "demo":
        cutoff = now() - timedelta(days=days)
        needle = query.lower()
        messages = [
            m for m in demo.demo_messages(now())
            if datetime.fromisoformat(m["date"]) >= cutoff
            and (not needle or needle in f"{m['subject']} {m['body']} {m['sender_name']}".lower())
            and (not sender or sender.lower() in f"{m['sender_name']} {m['sender']}".lower())
        ]
    elif current == "live":
        from api.services.gmail import build_gmail_query, get_gmail_service

        q = build_gmail_query(keywords=query or None, from_email=sender or None,
                              after=now() - timedelta(days=days))
        for account in connected_accounts():
            try:
                gmail = get_gmail_service(account)
                listed = gmail.service.users().messages().list(userId="me", q=q, maxResults=limit).execute()
                ids = [item["id"] for item in listed.get("messages", [])]
                found = gmail.get_messages_batch(ids, include_body=True) if ids else {}
                messages += [_email_dict(m, account) for m in found.values()]
            except Exception as e:  # noqa: BLE001
                logger.warning("Gmail fetch failed for %s: %s", account.value, type(e).__name__)
                warnings.append(f"Gmail ({account.value}) could not be reached. Results are incomplete.")
        if outlook.connected():
            try:
                messages += outlook.messages(tz(), query=query, days=days, limit=limit, sender=sender)
            except Exception as e:  # noqa: BLE001
                logger.warning("Outlook mail fetch failed: %s", type(e).__name__)
                warnings.append("Outlook mail could not be reached. Results are incomplete.")
    messages.sort(key=lambda m: datetime.fromisoformat(m["date"]), reverse=True)
    return [_analyzed(m) for m in messages[:limit]], warnings


def unanswered(messages: list[dict]) -> list[dict]:
    """Threads whose newest fetched message asks for a response and is not ours."""
    latest: dict[tuple, dict] = {}
    for message in messages:  # newest first
        latest.setdefault((message["account"], message["thread_id"]), message)
    return [m for m in latest.values() if m["needs_reply"]]


def fetch_thread(thread_id: str, account: str) -> list[dict]:
    """A whole conversation, oldest first."""
    if mode() == "demo":
        found = [m for m in demo.demo_messages(now()) if m["thread_id"] == thread_id]
        return [_analyzed(m) for m in found]
    if account == outlook.ACCOUNT:
        return [_analyzed(m) for m in outlook.thread(tz(), thread_id)] if outlook.connected() else []
    for candidate in connected_accounts():
        if candidate.value != account:
            continue
        from api.services.gmail import get_gmail_service

        gmail = get_gmail_service(candidate)
        thread = gmail.service.users().threads().get(userId="me", id=thread_id, format="full").execute()
        parsed = [gmail._parse_message(raw, include_body=True) for raw in thread.get("messages", [])]
        return [_analyzed(_email_dict(m, candidate)) for m in parsed if m]
    return []


def fetch_events(start: datetime, end: datetime) -> tuple[list[dict], list[str]]:
    current = mode()
    warnings: list[str] = []
    events: list[dict] = []
    if current == "demo":
        events = [e for e in demo.demo_events(now())
                  if datetime.fromisoformat(e["end"]) > start and datetime.fromisoformat(e["start"]) < end]
    elif current == "live":
        from api.services.calendar import CalendarService

        for account in connected_accounts():
            try:
                service = CalendarService(account, raise_on_api_error=True)
                for ev in service.get_events_in_range(start, end, max_results=None):
                    begin, finish = ev.start_time, ev.end_time
                    if not ev.is_all_day:
                        begin, finish = begin.astimezone(tz()), finish.astimezone(tz())
                    else:  # an all-day event is a calendar date, not an instant
                        begin, finish = begin.replace(tzinfo=tz()), finish.replace(tzinfo=tz())
                    events.append({
                        "id": ev.event_id, "title": ev.title, "start": begin.isoformat(),
                        "end": finish.isoformat(), "all_day": ev.is_all_day, "attendees": ev.attendees,
                        "description": to_plain_text(ev.description), "location": ev.location,
                        "account": account.value, "provider": "google_calendar", "link": ev.html_link,
                        "attachments": [{"title": a.title, "url": a.file_url} for a in ev.attachments],
                        "demo": False,
                    })
            except Exception as e:  # noqa: BLE001
                logger.warning("Calendar fetch failed for %s: %s", account.value, type(e).__name__)
                warnings.append(f"Calendar ({account.value}) could not be reached. Results are incomplete.")
        if outlook.connected():
            try:
                events += outlook.events(tz(), start, end)
            except Exception as e:  # noqa: BLE001
                logger.warning("Outlook calendar fetch failed: %s", type(e).__name__)
                warnings.append("Outlook calendar could not be reached. Results are incomplete.")
    return intelligence.dedupe_events(events), warnings


def search_documents(query: str, limit: int = 8) -> tuple[list[dict], list[str]]:
    """Vault documents through the existing hybrid (vector + keyword) search."""
    hits: list[dict] = []
    warnings: list[str] = []
    try:
        from api.services.hybrid_search import get_hybrid_search

        for r in get_hybrid_search().search(query=query, top_k=limit, use_reranker=False):
            hits.append({
                "title": r.get("file_name") or "Untitled", "type": r.get("note_type") or "note",
                "date": r.get("modified_date"), "excerpt": (r.get("content") or "")[:300],
                "link": r.get("file_path"), "demo": False,
            })
    except Exception as e:  # noqa: BLE001
        logger.warning("Document search unavailable: %s", type(e).__name__)
        warnings.append("Document search is unavailable (is ChromaDB running?).")
    if not hits and mode() == "demo":
        words = [w for w in query.lower().split() if len(w) > 3]
        hits = [d for d in demo.demo_documents(now())
                if any(w in f"{d['title']} {d['excerpt']}".lower() for w in words)]
    return hits, warnings
