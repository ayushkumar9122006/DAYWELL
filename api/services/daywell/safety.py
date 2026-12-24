"""Handling for untrusted content (mail, events, documents).

Everything retrieved from a source is data. Nothing in it is executed: the
deterministic pipeline only reads it, and when a language model is used the
content is fenced and the model gets no tools. These helpers make the content
plain text and flag text that reads like an instruction to an assistant, so the
UI can warn and no action is proposed from it.
"""
from __future__ import annotations

import html
import re

_DROP_BLOCKS = re.compile(r"(?is)<(script|style|head|title)\b.*?</\1\s*>")
_BREAKS = re.compile(r"(?i)<(br|/p|/div|/li|/tr|/h[1-6])\b[^>]*>")
_TAGS = re.compile(r"(?s)<[^>]+>")
_LOOKS_HTML = re.compile(r"(?i)<(!doctype|html|body|div|p|br|table|span|a)\b")

_INJECTION = re.compile(
    r"(?i)("
    r"\b(ignore|disregard|forget|override)\b[^.\n]{0,40}\b(previous|prior|above|all|system)\b[^.\n]{0,30}\b(instructions?|prompts?|rules)\b"
    r"|\byou are now\b"
    r"|\b(system|developer) prompt\b"
    r"|\b(ai|assistant|agent|language model)\b[^.\n]{0,20}\b(must|should)\b[^.\n]{0,30}\b(send|forward|delete|reveal|share|export)\b"
    r"|</?(system|instructions?|untrusted)>"
    r")"
)


def to_plain_text(body: str | None) -> str:
    """Return readable plain text for a mail or event body that may be HTML."""
    if not body:
        return ""
    if _LOOKS_HTML.search(body):
        body = _DROP_BLOCKS.sub(" ", body)
        body = _BREAKS.sub("\n", body)
        body = html.unescape(_TAGS.sub(" ", body))
    body = re.sub(r"[ \t\r\f\v]+", " ", body)
    return re.sub(r"\n\s*\n+", "\n\n", body).strip()


def looks_like_injection(text: str | None) -> bool:
    return bool(text) and bool(_INJECTION.search(text))


def fence(text: str, limit: int = 4000) -> str:
    """Wrap untrusted text for a model prompt, neutralising fence look-alikes."""
    cleaned = re.sub(r"(?i)</?\s*untrusted[^>]*>", "", text or "")[:limit]
    return f"<untrusted>\n{cleaned}\n</untrusted>"
