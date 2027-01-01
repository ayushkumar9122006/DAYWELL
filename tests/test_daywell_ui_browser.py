"""The DAYWELL workspace rendered in a browser against stubbed API answers."""
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")

pytestmark = pytest.mark.browser

WEB = Path(__file__).resolve().parent.parent / "web"
EVENT = {"id": "e1", "title": "Roadmap review", "start": "2030-01-07T15:00:00+00:00", "location": None,
         "description": "", "attendees": [], "demo": True}
PREP = {
    "event": EVENT, "warnings": [],
    "facts": {
        "participants": ["sam.lee@example.com"],
        "emails": [{"subject": "Roadmap notes", "sender_name": "Sam Lee", "date": EVENT["start"],
                    "summary": "Notes attached.", "attachments": [], "demo": True}],
        "documents": [{"title": "Roadmap.md", "date": "2030-01-01", "excerpt": "Plan.", "demo": True}],
        "memories": [], "dates_in_mail": [],
    },
    "inferred": {"purpose": "Likely a review."},
    "suggestions": ["What changed since last time?"],
}


def _serve(route):
    path = route.request.url.split("daywell.test", 1)[1].split("?")[0]
    if path == "/api/daywell/prepare":
        return route.fulfill(json=PREP)
    if path == "/api/daywell/calendar":
        return route.fulfill(json={"events": [EVENT], "conflicts": [], "free_today": [], "warnings": [],
                                   "mode": "demo", "timezone": "UTC", "start": "2030-01-07", "days": 7})
    if path.startswith("/api/"):
        return route.fulfill(json={"actions": []})
    name = "daywell.html" if path == "/" else path.removeprefix("/static/")
    target = WEB / name
    return route.fulfill(path=target) if target.is_file() else route.fulfill(status=404, body="")


def test_meeting_preparation_lists_render_as_content(page):
    page.route("http://daywell.test/**", _serve)
    page.goto("http://daywell.test/#calendar")
    page.get_by_role("button", name="Prepare me").click()
    dialog = page.locator("#dialog")
    dialog.get_by_text("Roadmap notes").wait_for()
    text = dialog.inner_text()
    assert "Roadmap.md" in text and "What changed since last time?" in text
    assert "[object" not in text and "null" not in text
