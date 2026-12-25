"""Meeting preparation: what was retrieved, what is inferred, what is suggested."""
from __future__ import annotations

import re
from datetime import timedelta

from api.services.daywell import coordinator, sources

PURPOSES = [
    (r"\binterview", "Interview",
     ["What does success look like in the first months?", "What are the next steps and timeline?"]),
    (r"\b(review|roadmap|retro)", "Review",
     ["What changed since the last review?", "Which decision needs to be made today?"]),
    (r"\b(study|thesis|course|lecture|check-?in)", "Study or supervision",
     ["What is the most important open question?", "What should be done before next time?"]),
    (r"\b(orientation|induction|onboarding)", "Orientation",
     ["What is expected of me, and by when?", "Is there any cost or condition to take part?"]),
]
DEFAULT_QUESTIONS = ["What outcome is expected from this meeting?", "What should I bring or prepare?"]


def prepare(event_id: str) -> dict | None:
    now = sources.now()
    events, warnings = sources.fetch_events(now - timedelta(days=1), now + timedelta(days=42))
    event = next((e for e in events if e["id"] == event_id), None)
    if not event:
        return None
    terms = coordinator.keywords(f"{event['title']} {event.get('description') or ''}")
    people = [a.lower() for a in event["attendees"]]
    messages, mail_warnings = sources.fetch_messages(days=90, limit=80)

    def related(m: dict) -> bool:
        if m["suspicious"] or (m["bulk"] and not m["important"]):
            return False
        sender = f"{m['sender']} {m['sender_name']}".lower()
        return any(p in sender for p in people) or coordinator._matches(m["subject"], terms) >= 2

    mail = [m for m in messages if related(m)][:6]
    documents, doc_warnings = sources.search_documents(" ".join(terms) or event["title"], limit=5)
    memories, _ = coordinator._memory_agent(event["title"], terms)

    text = f"{event['title']} {event.get('description') or ''}"
    label, questions = next(((name, q) for pattern, name, q in PURPOSES if re.search(pattern, text, re.I)),
                            (None, DEFAULT_QUESTIONS))
    highlights = [f"{d['date']}: {d['evidence']}" for m in mail for d in m["deadlines"]][:4]
    return {
        "event": event,
        "facts": {
            "participants": event["attendees"],
            "emails": [{k: m[k] for k in ("subject", "sender_name", "date", "summary", "thread_id",
                                          "account", "attachments", "demo")} for m in mail],
            "documents": documents,
            "memories": memories,
            "dates_in_mail": highlights,
        },
        "inferred": {
            "purpose": f"Likely {label.lower()}, judging by the event's wording." if label else
                       "The purpose is not clear from the event.",
        },
        "suggestions": questions,
        "warnings": warnings + mail_warnings + doc_warnings,
    }
