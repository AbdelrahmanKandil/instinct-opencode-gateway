from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

NEW = "new"
EDIT = "edit"
TYPING = "typing"


@dataclass
class Event:
    kind: str
    msg_id: int = 0
    text: str = ""
    has_media: bool = False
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
) -> Reply:
    """Collect the bot's reply after a message with id `start_after` was sent.

    Completion = no new message, edit, or typing update for `idle_ms`, or
    `max_wait_s` elapsed. Messages are ordered by Telegram id; edits replace
    the text of the message they belong to.
    """
    idle_s = idle_ms / 1000.0
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max_wait_s
    order: list[int] = []
    texts: dict[int, str] = {}
    last_activity = loop.time()
    last_typing = 0.0

    while True:
        now = loop.time()
        last_id = max(order) if order else 0
        if now >= deadline:
            return Reply(_join(order, texts), len(order), timed_out=True, last_message_id=last_id)
        # Done only after at least one message and a quiet period.
        quiet_since = max(last_activity, last_typing)
        if order and now - quiet_since >= idle_s:
            return Reply(_join(order, texts), len(order), last_message_id=last_id)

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

        text = event.text.strip()
        if event.has_media and not text:
            text = "[media]"
        if not text:
            continue

        if event.kind == NEW and event.msg_id not in texts:
            order.append(event.msg_id)
        texts[event.msg_id] = text
        last_activity = event.at


def _join(order: list[int], texts: dict[int, str]) -> str:
    return "\n\n".join(texts[i] for i in sorted(order) if texts.get(i))
