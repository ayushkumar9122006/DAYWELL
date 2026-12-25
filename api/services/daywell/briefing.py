"""The daily briefing, the weekly review and the suggestions they raise."""
from __future__ import annotations

import logging
import re
from datetime import datetime, time, timedelta

from api.services.daywell import intelligence, sources
from api.services.daywell.actions import get_action_store

logger = logging.getLogger(__name__)

_DONE = {"done", "cancelled"}


def load_tasks() -> tuple[list, list[str]]:
    try:
        from api.services.task_manager import get_task_manager

        return get_task_manager().list_tasks(), []
    except Exception as e:  # noqa: BLE001
        logger.warning("Task list unavailable: %s", type(e).__name__)
        return [], ["Tasks could not be read."]


def task_view(task) -> dict:
    return {"id": task.id, "description": task.description, "status": task.status,
            "due_date": task.due_date, "priority": task.priority, "done_date": task.done_date}


def reply_template(message: dict) -> str:
    first = (message["sender_name"] or "there").split()[0]
    return (f"Hi {first},\n\nThank you for your message about \"{message['subject']}\". "
            f"[Add your answer here.]\n\nBest regards")


FOLLOW_UP_AFTER_DAYS = 4


def awaiting_their_reply(messages: list[dict]) -> list[dict]:
    """Threads where our message is the newest, asks something, and is days old."""
    latest: dict[tuple, dict] = {}
    for message in messages:  # newest first
        latest.setdefault((message["account"], message["thread_id"]), message)
    cutoff = sources.now() - timedelta(days=FOLLOW_UP_AFTER_DAYS)
    return [m for m in latest.values() if m["from_me"] and "?" in m["body"]
            and datetime.fromisoformat(m["date"]) <= cutoff]


def propose_notices(messages: list[dict], events: list[dict], tasks: list, demo: bool) -> int:
    """Conflicts, overdue tasks and quiet conversations: things to look at."""
    store = get_action_store()
    today = sources.now().date().isoformat()
    found = []
    for c in intelligence.find_conflicts(events):
        first, second = c["first"], c["second"]
        found.append((f"conflict:{first['id']}:{second['id']}", f"Two meetings overlap: {first['title']}",
                      f"{second['title']} starts before {first['title']} ends.",
                      {"type": "calendar", "title": second["title"], "date": second["start"],
                       "link": second["link"]}, demo))
    for t in tasks:  # tasks are the user's own, never demonstration data
        if t.status not in _DONE and t.due_date and t.due_date < today:
            found.append((f"overdue:{t.id}:{t.due_date}", f"Overdue: {t.description}",
                          f"This task was due {t.due_date}.",
                          {"type": "task", "title": t.description, "date": t.due_date}, demo))
    for m in awaiting_their_reply(messages):
        found.append((f"followup:{m['account']}:{m['id']}", f"Consider following up: {m['subject']}",
                      "You asked something and no reply has arrived.",
                      {"type": "email", "title": m["subject"], "date": m["date"], "link": m["link"],
                       "thread_id": m["thread_id"], "account": m["account"]}, m["demo"]))
    return sum(store.propose(dedupe_key=key, kind="notice", title=title, reason=reason,
                             source=source, params={}, demo=is_demo)
               for key, title, reason, source, is_demo in found)


def propose_from(messages: list[dict], events: list[dict]) -> int:
    """Turn findings into pending suggestions. Returns how many were new."""
    store = get_action_store()
    today = sources.now().date().isoformat()
    added = 0
    for m in sources.unanswered(messages) + [x for x in messages if x["deadlines"]]:
        if m["suspicious"] or m["from_me"]:
            continue
        key = f"{m['account']}:{m['id']}"
        source = {"type": "email", "title": m["subject"], "from": m["sender"], "date": m["date"],
                  "link": m["link"], "thread_id": m["thread_id"], "account": m["account"]}
        for deadline in m["deadlines"]:
            if deadline["date"] < today:
                continue
            added += store.propose(
                dedupe_key=f"task:{key}:{deadline['date']}", kind="create_task",
                title=f"Track date {deadline['date']}: {m['subject']}",
                reason=f"The message says: \"{deadline['evidence']}\"", source=source, demo=m["demo"],
                params={"description": f"{m['subject']} ({m['sender_name']})", "due_date": deadline["date"]})
        if m["needs_reply"]:
            added += store.propose(
                dedupe_key=f"reply:{m['account']}:{m['thread_id']}:{m['id']}", kind="create_draft",
                title=f"Draft a reply to {m['sender_name']}",
                reason=f"This conversation appears to be waiting for you: \"{m['action_items'][0]}\"",
                source=source, demo=m["demo"],
                params={"to": m["sender"], "subject": "Re: " + re.sub(r"(?i)^re:\s*", "", m["subject"]),
                        "body": reply_template(m), "account": m["account"]})

    # A preparation block before the next meeting with other people.
    upcoming = [e for e in events if e["attendees"] and not e["all_day"]
                and datetime.fromisoformat(e["start"]) > sources.now() + timedelta(hours=1)]
    if upcoming:
        meeting = upcoming[0]
        start = datetime.fromisoformat(meeting["start"])
        block_start, block_end = start - timedelta(minutes=30), start
        clash = any(not e["all_day"] and datetime.fromisoformat(e["start"]) < block_end
                    and datetime.fromisoformat(e["end"]) > block_start for e in events if e is not meeting)
        if not clash:
            added += store.propose(
                dedupe_key=f"prep:{meeting['account']}:{meeting['id']}", kind="create_event",
                title=f"Block 30 minutes to prepare: {meeting['title']}",
                reason="You have an upcoming meeting and the half hour before it is free.",
                source={"type": "calendar", "title": meeting["title"], "date": meeting["start"],
                        "link": meeting["link"]},
                demo=meeting["demo"],
                params={"title": f"Prepare: {meeting['title']}", "start": block_start.isoformat(),
                        "end": block_end.isoformat(), "account": meeting["account"]})
    return added


def daily() -> dict:
    now = sources.now()
    today = now.date()
    midnight = datetime.combine(today, time(), sources.tz())
    messages, mail_warnings = sources.fetch_messages(days=14)
    events, cal_warnings = sources.fetch_events(midnight, midnight + timedelta(days=7))
    tasks, task_warnings = load_tasks()
    propose_from(messages, events)
    propose_notices(messages, events, tasks, demo=sources.mode() == "demo")

    open_tasks = [t for t in tasks if t.status not in _DONE]
    overdue = [task_view(t) for t in open_tasks if t.due_date and t.due_date < today.isoformat()]
    soon = (today + timedelta(days=7)).isoformat()
    due_soon = [task_view(t) for t in open_tasks if t.due_date and today.isoformat() <= t.due_date <= soon]
    todays = [e for e in events if e["start"][:10] == today.isoformat()]
    conflicts = intelligence.find_conflicts(events)
    deadlines = sorted(
        ({"date": d["date"], "evidence": d["evidence"], "subject": m["subject"],
          "thread_id": m["thread_id"], "account": m["account"]}
         for m in messages for d in m["deadlines"] if d["date"] >= today.isoformat()),
        key=lambda d: d["date"])
    waiting = sources.unanswered(messages)

    priorities = [f"Overdue task: {t['description']}" for t in overdue[:2]]
    priorities += [f"Due {d['date']}: {d['subject']}" for d in deadlines[:2]]
    priorities += [f"Overlap: {c['first']['title']} and {c['second']['title']}" for c in conflicts[:1]]
    priorities += [f"Reply to {m['sender_name']}: {m['subject']}" for m in waiting[:2]]

    return {
        "generated_at": now.isoformat(), "timezone": str(sources.tz()), "mode": sources.mode(),
        "important_emails": [m for m in messages if m["important"]][:6],
        "todays_meetings": todays,
        "upcoming_events": [e for e in events if datetime.fromisoformat(e["end"]) >= now][:8],
        "conflicts": conflicts, "deadlines": deadlines[:8], "overdue_tasks": overdue,
        "due_soon_tasks": due_soon, "open_task_count": len(open_tasks),
        "unanswered": waiting[:8],
        "attachments": [{"name": a, "subject": m["subject"], "thread_id": m["thread_id"], "account": m["account"]}
                        for m in messages if m["important"] for a in m["attachments"]][:8],
        "priorities": priorities[:5],
        "warnings": mail_warnings + cal_warnings + task_warnings,
    }


def weekly() -> dict:
    now = sources.now()
    week_ago = now - timedelta(days=7)
    messages, mail_warnings = sources.fetch_messages(days=7, limit=60)
    past, w1 = sources.fetch_events(week_ago, now)
    ahead, w2 = sources.fetch_events(now, now + timedelta(days=7))
    tasks, w3 = load_tasks()
    since = week_ago.date().isoformat()
    return {
        "from": since, "to": now.date().isoformat(), "mode": sources.mode(),
        "completed_tasks": [task_view(t) for t in tasks if t.status == "done" and (t.done_date or "") >= since],
        "pending_tasks": [task_view(t) for t in tasks if t.status not in _DONE][:20],
        "past_meetings": past, "upcoming_commitments": ahead,
        "unresolved_conversations": sources.unanswered(messages),
        "important_developments": [m for m in messages if m["important"]][:10],
        "note": "Built from the last 7 days of fetched mail, calendar events and tasks. "
                "Decisions are not detected automatically.",
        "warnings": mail_warnings + w1 + w2 + w3,
    }
