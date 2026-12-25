"""Deterministic mail and calendar analysis.

Every finding carries the text it came from, so the UI can show why. These are
heuristics: the UI labels them as inferred, never as facts from the source.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta

CATEGORY_RULES: list[tuple[str, str]] = [
    ("Job applications", r"\b(recruiter|recruiting|your (job )?application|applied|job offer|hiring|candidacy|interview (for|with|slot|invitation))\b"),
    ("Internship", r"\binternship|\bintern\b"),
    ("Bills", r"\b(invoice|bill|payment due|amount due|past due|subscription renew\w*)\b"),
    ("Finance", r"\b(bank|statement|transaction|refund|tax|salary|reimbursement|receipt)\b"),
    ("Travel", r"\b(flight|boarding|itinerary|hotel|reservation|check-?in)\b"),
    ("Education", r"\b(professor|course|assignment|semester|lecture|thesis|exam|university)\b"),
    ("Meetings", r"\b(meeting|invite|calendar|schedule a call|agenda|sync up)\b"),
    ("Work", r"\b(project|deliverable|sprint|client|review|roadmap|proposal)\b"),
    ("Personal", r"\b(dinner|family|birthday|weekend|catch up)\b"),
]

_URGENT = re.compile(r"(?i)\b(urgent|asap|immediately|by end of (the )?day|eod|final (notice|reminder)|expires? (today|tomorrow)|past due|(server|service|build|deploy\w*) (failure|failed|down|outage))\b")
# A question, a polite request, or a sentence that opens with an imperative verb.
_REQUEST = re.compile(
    r"(?i)(\?\s*$|\b(please|kindly|can you|could you|would you|let (me|us) know)\b|"
    r"^(confirm|send|submit|reply|rsvp|complete|sign|review|pay|upload|share)\b)"
)
# Mass mail that still concerns the reader: an update on their own application, or
# a dated session. Job-board adverts carry neither.
_OWN_APPLICATION = re.compile(r"(?i)\b(your (job )?application|applying (for|to)|your interest in the\b[^.]{0,40}\b(intern\w*|position|role))")
_SESSION = re.compile(r"(?i)\b(orientation|induction|interview|assessment)\b")
_CAREER = ("Job applications", "Internship")
_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
# A deadline, or a scheduled session announced as "Date: ..." or "today at ...".
_DEADLINE_CUE = re.compile(
    r"(?i)(\b(by|before|due|deadline|no later than|until|expires?( on)?)\b|\bdate\s*:|\b(?=(today|tomorrow) at\b))")
# Mailing-list footers: whatever such a message asks, replying to it is not the way.
_LIST_FOOTER = re.compile(r"(?i)\bunsubscribe\b|\b(email|notification) preferences\b")
_DATE = re.compile(
    r"(?i)\b(?:(?P<iso>\d{4}-\d{2}-\d{2})"
    r"|(?P<mon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?P<d1>\d{1,2})(?!\d)(?:st|nd|rd|th)?(?:,?\s+(?P<y1>\d{4}))?"
    r"|(?P<d2>\d{1,2})(?:[a-z]{2,3})?\s+(?P<mon2>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*(?:\s+(?P<y2>\d{4}))?"
    r"|(?P<rel>today|tonight|tomorrow|end of (?:the )?week)"
    r"|(?P<wd>monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b"
)


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text or "") if s.strip()]


def categorize(subject: str, text: str, sender: str = "") -> str:
    haystack = f"{subject}\n{text[:2000]}\n{sender}"
    for name, pattern in CATEGORY_RULES:
        if re.search(pattern, haystack, re.IGNORECASE):
            return name
    return "Other"


def _resolve_date(match: re.Match, ref: date) -> date | None:
    """Turn a date mention into a date, relative to when the message was sent."""
    try:
        if match["iso"]:
            return date.fromisoformat(match["iso"])
        if match["rel"]:
            word = match["rel"].lower()
            if word in ("today", "tonight"):
                return ref
            if word == "tomorrow":
                return ref + timedelta(days=1)
            return ref + timedelta(days=(4 - ref.weekday()) % 7)
        if match["wd"]:
            ahead = (_WEEKDAYS.index(match["wd"].lower()) - ref.weekday()) % 7
            return ref + timedelta(days=ahead or 7)
        mon = match["mon"] or match["mon2"]
        day = int(match["d1"] or match["d2"])
        year = match["y1"] or match["y2"]
        result = date(int(year) if year else ref.year, _MONTHS[mon.lower()], day)
        # A yearless date more than 60 days behind the message refers to next year.
        if not year and (ref - result).days > 60:
            result = result.replace(year=ref.year + 1)
        return result
    except ValueError:
        return None


def extract_deadlines(text: str, ref: date) -> list[dict]:
    """Dates that appear in a sentence with a deadline cue, after that cue."""
    found: dict[str, str] = {}
    for sentence in sentences(text):
        cue = _DEADLINE_CUE.search(sentence)
        if not cue:
            continue
        match = _DATE.search(sentence, cue.start())
        resolved = _resolve_date(match, ref) if match else None
        if resolved:
            found.setdefault(resolved.isoformat(), sentence[:240])
    return [{"date": d, "evidence": e} for d, e in sorted(found.items())]


def extract_action_items(text: str) -> list[str]:
    items = [s[:240] for s in sentences(text) if _REQUEST.search(s) and len(s) > 12]
    return items[:5]


def analyze_message(*, subject: str, text: str, sender: str, sent: date,
                    from_me: bool, bulk: bool, unread: bool = False) -> dict:
    """Analysis of one message. ``sent`` anchors relative dates such as "Friday"."""
    combined = f"{subject}. {text}"
    deadlines = extract_deadlines(combined, sent)
    topic = categorize(subject, text, sender)
    relevant = bulk and topic in _CAREER and bool(
        _OWN_APPLICATION.search(combined) or (deadlines and _SESSION.search(combined)))
    ignored = bulk and not relevant
    if ignored:
        deadlines = []
    actions = [] if bulk or from_me else extract_action_items(text)
    urgent = not ignored and bool(_URGENT.search(combined))
    no_reply = bool(re.search(r"(?i)\b(no-?reply|do-?not-?reply|notifications?)@", sender))
    needs_reply = bool(actions) and not from_me and not no_reply and not _LIST_FOOTER.search(text)
    reasons = []
    if urgent:
        reasons.append("urgent wording")
    if deadlines:
        reasons.append("has a deadline")
    if needs_reply:
        reasons.append("asks for a response")
    if relevant:
        reasons.append("mailing-list message about your application or a session")
    if unread and needs_reply:
        reasons.append("unread")
    return {
        "category": "Promotions" if ignored else topic,
        "urgent": urgent,
        "important": relevant or (not bulk and bool(urgent or deadlines or needs_reply)),
        "needs_reply": needs_reply,
        "deadlines": deadlines,
        "action_items": actions,
        "reasons": reasons,
    }


def summarize(text: str, limit: int = 3) -> str:
    """Extractive summary: the first sentence plus those with requests or deadlines."""
    parts = sentences(text)
    if not parts:
        return ""
    picked = [parts[0]] + [s for s in parts[1:] if _REQUEST.search(s) or _DEADLINE_CUE.search(s)]
    return " ".join(picked[:limit])[:500]


def _timed(events: list[dict]) -> list[tuple[datetime, datetime, dict]]:
    out = []
    for event in events:
        if event.get("all_day"):
            continue
        out.append((datetime.fromisoformat(event["start"]), datetime.fromisoformat(event["end"]), event))
    return sorted(out, key=lambda item: item[0])


def dedupe_events(events: list[dict]) -> list[dict]:
    """The same meeting seen on two accounts is one event."""
    seen: dict[tuple, dict] = {}
    for event in events:
        seen.setdefault((event["title"].strip().lower(), event["start"], event["end"]), event)
    return sorted(seen.values(), key=lambda e: datetime.fromisoformat(e["start"]))


def find_conflicts(events: list[dict]) -> list[dict]:
    timed = _timed(events)
    conflicts = []
    for i, (_, end, first) in enumerate(timed):
        for start, _, second in timed[i + 1:]:
            if start >= end:
                break
            conflicts.append({"first": first, "second": second})
    return conflicts


def free_slots(events: list[dict], day: date, tz, *, day_start: int = 9, day_end: int = 18,
               min_minutes: int = 30) -> list[dict]:
    cursor = datetime.combine(day, time(day_start), tz)
    close = datetime.combine(day, time(day_end), tz)
    slots = []
    for start, end, _ in _timed(events):
        if end <= cursor or start >= close:
            continue
        if (start - cursor) >= timedelta(minutes=min_minutes):
            slots.append((cursor, start))
        cursor = max(cursor, end)
    if (close - cursor) >= timedelta(minutes=min_minutes):
        slots.append((cursor, close))
    return [{"start": a.isoformat(), "end": b.isoformat(),
             "minutes": int((b - a).total_seconds() // 60)} for a, b in slots]
