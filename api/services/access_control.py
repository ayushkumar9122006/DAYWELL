"""Optional password for the web workspace and every non-local caller.

Off unless ``LIFEOS_ACCESS_PASSWORD`` is set. When set, a request needs HTTP
Basic credentials (any user name) unless it comes straight from this host and
is neither a browser nor proxied: the agent worker, sync jobs and hooks keep
working without configuration. Routes with their own bearer token are exempt.
Basic credentials are only private over HTTPS or a private network.
"""
from __future__ import annotations

import base64
import binascii
import hmac
import time

from api.services.external_approval import (
    BROWSER_HEADER_PREFIXES,
    BROWSER_HEADERS,
    LOOPBACK_PEERS,
    PROXY_HEADERS,
)

# Liveness, and routes that authenticate with their own token.
EXEMPT_PATHS = frozenset({
    "/health",
    "/api/fitness/health/ingest",
    "/api/journal/ingest",
    "/api/agents/cli-sessions/events",
})
MAX_FAILURES = 10
WINDOW_SECONDS = 300


def is_local_program(peer: str | None, headers: dict[str, str]) -> bool:
    if peer not in LOOPBACK_PEERS:
        return False
    for name in headers:
        if name in PROXY_HEADERS or name in BROWSER_HEADERS or name.startswith(BROWSER_HEADER_PREFIXES):
            return False
    return "mozilla/" not in headers.get("user-agent", "").lower()


def password_matches(authorization: str, password: str) -> bool:
    scheme, _, encoded = authorization.partition(" ")
    if scheme.lower() != "basic":
        return False
    try:
        _, _, given = base64.b64decode(encoded, validate=True).decode("utf-8").partition(":")
    except (binascii.Error, UnicodeDecodeError):
        return False
    return hmac.compare_digest(given.encode(), password.encode())


class AccessPasswordMiddleware:
    def __init__(self, app, get_password) -> None:
        self.app = app
        self.get_password = get_password
        self._failures: dict[str, list[float]] = {}

    async def __call__(self, scope, receive, send):
        password = self.get_password()
        if (not password or scope["type"] not in ("http", "websocket")
                or scope.get("path") in EXEMPT_PATHS or scope.get("method") == "OPTIONS"):
            return await self.app(scope, receive, send)

        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
        peer = scope["client"][0] if scope.get("client") else None
        if is_local_program(peer, headers):
            return await self.app(scope, receive, send)

        now = time.monotonic()
        recent = [t for t in self._failures.get(peer or "", []) if now - t < WINDOW_SECONDS]
        limited = len(recent) >= MAX_FAILURES
        authorization = headers.get("authorization", "")
        if not limited and password_matches(authorization, password):
            self._failures.pop(peer or "", None)
            return await self.app(scope, receive, send)
        # A first visit without credentials is the browser asking, not a guess.
        if authorization and not limited:
            recent.append(now)
        self._failures[peer or ""] = recent

        if scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 1008})
        status, extra = (429, [(b"retry-after", str(WINDOW_SECONDS).encode())]) if limited else (
            401, [(b"www-authenticate", b'Basic realm="DAYWELL", charset="UTF-8"')])
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"text/plain"), *extra]})
        await send({"type": "http.response.body",
                    "body": b"Too many attempts" if limited else b"Sign in required"})
