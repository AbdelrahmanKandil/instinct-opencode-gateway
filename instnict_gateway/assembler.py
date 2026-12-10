from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field

NEW = "new"
EDIT = "edit"
TYPING = "typing"
FILE = "file"

TEXT_EXTENSIONS = (".json", ".txt", ".md")
TEXT_MIMES = ("application/json", "text/plain", "text/markdown", "text/x-markdown")
# A short reply that talks about a file it attached ("saved as x.json", "مرفق") is followed by a document message a moment later.
_FILE_HINT = re.compile(r"\.(?:json|txt|md)\b|attach(?:ed|ment)|مرفق|الملف المرفق", re.IGNORECASE)


def wants_document(name: str, mime: str, size: int, max_bytes: int) -> bool:
    """True for a small, text-like document (json/txt/md by extension or mime) that is worth downloading."""
    if max_bytes <= 0 or size <= 0 or size > max_bytes:
        return False
    return (name or "").lower().endswith(TEXT_EXTENSIONS) or (mime or "").lower().split(";")[0].strip() in TEXT_MIMES


def decode_document(data: bytes) -> str:
    """UTF-8 text of a downloaded document (a BOM is dropped, bad bytes are replaced)."""
    return data.decode("utf-8-sig", errors="replace").strip()


def format_document(name: str, content: str) -> str:
    return f"--- attached file: {name or 'file'} ---\n{content}\n--- end of file ---"


@dataclass
class Event:
    kind: str
    msg_id: int = 0
    text: str = ""
    has_media: bool = False
    # a document that is being downloaded: the reply is not complete until a FILE event for this message arrives
    pending_file: bool = False
    file_name: str = ""
    file_text: str = ""
    at: float = field(default_factory=time.monotonic)


@dataclass
class Reply:
    text: str
    messages: int
    timed_out: bool = False
    last_message_id: int = 0


async def collect_reply(
    queue: asyncio.Queue[Event],
    *,
    start_after: int,
    idle_ms: int,
    max_wait_s: int,
    file_grace_s: float = 0.0,
) -> Reply:
    """Collect the bot's reply after a message with id `start_after` was sent.

    Completion = no new message, edit, or typing update for `idle_ms`, or
    `max_wait_s` elapsed. Messages are ordered by Telegram id; edits replace
    the text of the message they belong to.

    A text-like document the bot sends is downloaded by the Telegram layer: its message carries `pending_file`
    and the reply waits for the FILE event that follows (or `max_wait_s`). When a message only talks about an attached file
    (see _FILE_HINT) and none has arrived yet, the quiet period is `file_grace_s` instead of `idle_ms`.
    The file text is appended after the message's text.
    """
    idle_s = idle_ms / 1000.0
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max_wait_s
    order: list[int] = []
    texts: dict[int, str] = {}
    files: dict[int, tuple[str, str]] = {}
    pending: set[int] = set()
    hinted = False
    media_seen = False
    last_activity = loop.time()
    last_typing = 0.0

    while True:
        now = loop.time()
        last_id = max(order) if order else 0
        if now >= deadline:
            return Reply(_join(order, texts, files), len(order), timed_out=True, last_message_id=last_id)
        # Done only after at least one message, no document still downloading, and a quiet period.
        quiet_since = max(last_activity, last_typing)
        wait_s = idle_s
        if hinted and not media_seen and not files:
            wait_s = max(idle_s, file_grace_s)
        if order and not pending and now - quiet_since >= wait_s:
            return Reply(_join(order, texts, files), len(order), last_message_id=last_id)

        timeout = min(0.25, max(0.01, deadline - now))
        try:
            event = await asyncio.wait_for(queue.get(), timeout=timeout)
        except (asyncio.TimeoutError, TimeoutError):
            continue

        if event.kind == TYPING:
            last_typing = event.at
            last_activity = event.at
            continue

        if event.msg_id <= start_after:
            continue

        if event.kind == FILE:
            pending.discard(event.msg_id)
            content = event.file_text.strip()
            if content:
                files[event.msg_id] = (event.file_name, content)
            elif not texts.get(event.msg_id):
                texts[event.msg_id] = "[media]"
            last_activity = event.at
            continue

        text = event.text.strip()
        if event.has_media:
            media_seen = True
        if event.pending_file:
            pending.add(event.msg_id)
        elif event.has_media and not text:
            text = "[media]"
        if not text and not event.pending_file:
            continue
        if text and _FILE_HINT.search(text):
            hinted = True

        if event.kind == NEW and event.msg_id not in order:
            order.append(event.msg_id)
        if event.kind == NEW or text:
            texts[event.msg_id] = text
        last_activity = event.at


def _join(order: list[int], texts: dict[int, str], files: dict[int, tuple[str, str]] | None = None) -> str:
    files = files or {}
    parts = []
    for i in sorted(order):
        block = [texts.get(i, "")]
        if i in files:
            block.append(format_document(*files[i]))
        joined = "\n\n".join(b for b in block if b)
        if joined:
            parts.append(joined)
    return "\n\n".join(parts)
