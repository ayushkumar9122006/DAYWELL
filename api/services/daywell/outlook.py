"""Outlook mail and calendar through Microsoft Graph, signed in by device code.

Needs ``LIFEOS_MS_CLIENT_ID`` from an app registration that allows public client
flows. Tokens live in a file readable only by the owner and never reach the
browser or the logs.
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import httpx

from config.settings import settings

logger = logging.getLogger(__name__)

GRAPH = "https://graph.microsoft.com/v1.0"
SCOPES = "offline_access User.Read Mail.ReadWrite Mail.Send Calendars.ReadWrite"
ACCOUNT = "outlook"
_MESSAGE_FIELDS = ("id,conversationId,subject,from,body,bodyPreview,receivedDateTime,isRead,isDraft,"
                   "hasAttachments,webLink,inferenceClassification")
_pending: dict = {}  # the sign-in in progress; the device code stays server-side


class OutlookError(Exception):
    """A failure whose message is safe to show."""


def configured() -> bool:
    return bool(settings.ms_client_id)


def token_path() -> Path:
    return Path(settings.chroma_path).parent / "outlook_token.json"


def connected() -> bool:
    return configured() and token_path().exists()


def disconnect() -> None:
    token_path().unlink(missing_ok=True)


def _auth_url(leaf: str) -> str:
    return f"https://login.microsoftonline.com/{quote(settings.ms_tenant)}/oauth2/v2.0/{leaf}"


def _save(token: dict) -> None:
    path = token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"access_token": token["access_token"], "refresh_token": token.get("refresh_token"),
            "expires_at": time.time() + int(token.get("expires_in", 3600))}
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(data, handle)


def start_sign_in() -> dict:
    if not configured():
        raise OutlookError("Set LIFEOS_MS_CLIENT_ID first.")
    response = httpx.post(_auth_url("devicecode"),
                          data={"client_id": settings.ms_client_id, "scope": SCOPES}, timeout=20)
    data = response.json()
    if response.status_code != 200:
        raise OutlookError("Microsoft refused the sign-in request. Check the client ID and tenant.")
    _pending.update(device_code=data["device_code"])
    return {"user_code": data["user_code"], "verification_uri": data["verification_uri"]}


def finish_sign_in() -> bool:
    """True once connected, False while the user has not finished at Microsoft."""
    if not _pending:
        raise OutlookError("Start the sign-in first.")
    response = httpx.post(_auth_url("token"), timeout=20, data={
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        "client_id": settings.ms_client_id, "device_code": _pending["device_code"]})
    data = response.json()
    if response.status_code == 200:
        _save(data)
        _pending.clear()
        return True
    if data.get("error") in ("authorization_pending", "slow_down"):
        return False
    _pending.clear()
    raise OutlookError("The sign-in was declined or expired. Start again.")


def _access_token() -> str:
    if not connected():
        raise OutlookError("Outlook is not connected.")
    token = json.loads(token_path().read_text())
    if token["expires_at"] > time.time() + 60:
        return token["access_token"]
    response = httpx.post(_auth_url("token"), timeout=20, data={
        "grant_type": "refresh_token", "client_id": settings.ms_client_id,
        "refresh_token": token["refresh_token"], "scope": SCOPES})
    data = response.json()
    if response.status_code != 200:
        raise OutlookError("Outlook sign-in has expired. Connect it again.")
    data.setdefault("refresh_token", token["refresh_token"])
    _save(data)
    return data["access_token"]


def _call(method: str, path: str, **kwargs) -> dict:
    headers = {"Authorization": f"Bearer {_access_token()}",
               "Prefer": 'outlook.timezone="UTC"'}
    response = httpx.request(method, f"{GRAPH}{path}", headers=headers, timeout=30, **kwargs)
    if response.status_code >= 300:
        raise OutlookError(f"Outlook answered {response.status_code}.")
    return response.json() if response.content else {}


def _when(value: str, zone) -> str:
    moment = datetime.fromisoformat(value.replace("Z", "+00:00")[:26] if "." in value else
                                    value.replace("Z", "+00:00"))
    if not moment.tzinfo:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(zone).isoformat()


def _me() -> str:
    profile = _call("GET", "/me", params={"$select": "mail,userPrincipalName"})
    return (profile.get("mail") or profile.get("userPrincipalName") or "").lower()


def _message(raw: dict, me: str, zone) -> dict:
    address = (raw.get("from") or {}).get("emailAddress") or {}
    sender = (address.get("address") or "").lower()
    attachments = []
    if raw.get("hasAttachments"):
        found = _call("GET", f"/me/messages/{quote(raw['id'], safe='')}/attachments", params={"$select": "name"})
        attachments = [a["name"] for a in found.get("value", []) if a.get("name")]
    return {
        "id": raw["id"], "thread_id": raw.get("conversationId") or raw["id"],
        "sender_name": address.get("name") or sender, "sender": sender,
        "subject": raw.get("subject") or "(no subject)",
        "body": (raw.get("body") or {}).get("content") or "", "snippet": raw.get("bodyPreview") or "",
        "date": _when(raw["receivedDateTime"], zone), "unread": not raw.get("isRead", True),
        "from_me": bool(me) and sender == me, "bulk": raw.get("inferenceClassification") == "other",
        "attachments": attachments, "account": ACCOUNT, "provider": ACCOUNT,
        "link": raw.get("webLink"), "demo": False,
    }


def messages(zone, *, query: str = "", days: int = 14, limit: int = 40, sender: str = "") -> list[dict]:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    found = _call("GET", "/me/messages", params={
        "$select": _MESSAGE_FIELDS, "$orderby": "receivedDateTime desc", "$top": str(limit),
        "$filter": f"receivedDateTime ge {since}"}).get("value", [])
    me = _me()
    result = [_message(m, me, zone) for m in found if not m.get("isDraft")]
    needle, who = query.lower(), sender.lower()
    return [m for m in result
            if (not needle or needle in f"{m['subject']} {m['body']} {m['sender_name']}".lower())
            and (not who or who in f"{m['sender_name']} {m['sender']}".lower())]


def thread(zone, conversation_id: str) -> list[dict]:
    literal = conversation_id.replace("'", "''")
    found = _call("GET", "/me/messages", params={
        "$select": _MESSAGE_FIELDS, "$top": "50", "$filter": f"conversationId eq '{literal}'"}).get("value", [])
    me = _me()
    return sorted((_message(m, me, zone) for m in found if not m.get("isDraft")), key=lambda m: m["date"])


def events(zone, start: datetime, end: datetime) -> list[dict]:
    path, params = "/me/calendarView", {
        "startDateTime": start.astimezone(timezone.utc).isoformat(),
        "endDateTime": end.astimezone(timezone.utc).isoformat(), "$top": "200"}
    result = []
    while path:
        page = _call("GET", path, params=params)
        for ev in page.get("value", []):
            if ev.get("isCancelled"):
                continue
            all_day = bool(ev.get("isAllDay"))
            begin, finish = ev["start"]["dateTime"], ev["end"]["dateTime"]
            if all_day:  # a calendar date, not an instant
                begin = datetime.fromisoformat(begin[:10]).replace(tzinfo=zone).isoformat()
                finish = datetime.fromisoformat(finish[:10]).replace(tzinfo=zone).isoformat()
            else:
                begin, finish = _when(begin, zone), _when(finish, zone)
            result.append({
                "id": ev["id"], "title": ev.get("subject") or "(no title)", "start": begin, "end": finish,
                "all_day": all_day,
                "attendees": [a["emailAddress"]["address"] for a in ev.get("attendees", [])
                              if a.get("emailAddress", {}).get("address")],
                "description": ev.get("bodyPreview") or "",
                "location": (ev.get("location") or {}).get("displayName") or "",
                "account": ACCOUNT, "provider": "outlook_calendar", "link": ev.get("webLink"),
                "attachments": [], "demo": False,
            })
        next_link = page.get("@odata.nextLink") or ""
        path, params = (next_link[len(GRAPH):], None) if next_link.startswith(GRAPH) else (None, None)
    return result


def create_draft(to: str, subject: str, body: str) -> str:
    created = _call("POST", "/me/messages", json={
        "subject": subject, "body": {"contentType": "Text", "content": body},
        "toRecipients": [{"emailAddress": {"address": to}}]})
    return created["id"]


def send_draft(draft_id: str) -> None:
    _call("POST", f"/me/messages/{quote(draft_id, safe='')}/send")


def create_event(title: str, start: str, end: str) -> str:
    def point(value: str) -> dict:
        utc = datetime.fromisoformat(value).astimezone(timezone.utc)
        return {"dateTime": utc.strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": "UTC"}

    return _call("POST", "/me/events", json={"subject": title, "start": point(start), "end": point(end)})["subject"]
