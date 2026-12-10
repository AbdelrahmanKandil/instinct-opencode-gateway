from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any

from telethon import TelegramClient, events
from telethon.errors import FloodWaitError
from telethon.tl.types import UpdateUserTyping

from .assembler import EDIT, FILE, NEW, TYPING, Event, Reply, collect_reply, decode_document, wants_document
from .config import Config
from .redact import redact

log = logging.getLogger("instnict.telegram")


class TelegramGateway:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.client: TelegramClient | None = None
        self.bot = None
        self.queue: asyncio.Queue[Event] = asyncio.Queue()
        self.lock = asyncio.Lock()
        self.ready = False
        self.started_at = time.time()
        self.last_error: str | None = None
        self.stats = {
            "requests": 0,
            "sent": 0,
            "dedupe_hits": 0,
            "errors": 0,
            "timeouts": 0,
        }
        self.history: deque[dict[str, Any]] = deque(maxlen=50)
        self._last_send = 0.0
        self._dedupe: dict[str, tuple[float, Reply]] = {}
        self._inflight: dict[str, dict[str, Any]] = {}

    async def start(self) -> None:
        self.client = TelegramClient(str(self.cfg.session), self.cfg.api_id, self.cfg.api_hash)
        await self.client.connect()
        if not await self.client.is_user_authorized():
            raise RuntimeError(f"session not authorized; run the login flow first ({self.cfg.session})")

        self.bot = await self.client.get_entity(self.cfg.bot)
        client = self.client
        bot_id = self.bot.id

        @client.on(events.NewMessage(from_users=bot_id))
        async def on_new(event) -> None:  # noqa: ANN001
            info = event.file if event.document else None
            wanted = bool(
                info
                and wants_document(
                    getattr(info, "name", "") or "",
                    getattr(info, "mime_type", "") or "",
                    int(getattr(info, "size", 0) or 0),
                    self.cfg.max_file_bytes,
                )
            )
            await self.queue.put(
                Event(
                    kind=NEW,
                    msg_id=event.id,
                    text=event.raw_text or "",
                    has_media=bool(event.photo or event.document),
                    pending_file=wanted,
                )
            )
            if not wanted:
                return
            name = getattr(info, "name", "") or ""
            text = ""
            try:
                data = await asyncio.wait_for(event.download_media(file=bytes), timeout=60)
                text = decode_document(data) if isinstance(data, (bytes, bytearray)) else ""
            except Exception as exc:  # noqa: BLE001 - the reply still goes out without the file
                log.warning("could not download reply document id=%s: %s", event.id, type(exc).__name__)
            else:
                log.info("downloaded reply document id=%s chars=%s", event.id, len(text))
            await self.queue.put(Event(kind=FILE, msg_id=event.id, file_name=name, file_text=text))

        @client.on(events.MessageEdited(from_users=bot_id))
        async def on_edit(event) -> None:  # noqa: ANN001
            await self.queue.put(
                Event(kind=EDIT, msg_id=event.id, text=event.raw_text or "")
            )

        @client.on(events.Raw(types=UpdateUserTyping))
        async def on_typing(update) -> None:  # noqa: ANN001
            if update.user_id == bot_id:
                await self.queue.put(Event(kind=TYPING))

        self.ready = True
        log.info("connected as bot target id=%s (%s)", bot_id, self.cfg.bot)

    async def stop(self) -> None:
        self.ready = False
        if self.client is not None:
            await self.client.disconnect()

    async def send_and_wait(self, text: str, parts: tuple[str, ...] | list[str] | None = None) -> Reply:
        """Send `text`, or `parts` one after another (the last one is the real question), and return the final reply."""
        if not self.ready:
            raise RuntimeError("gateway not ready")

        key = hashlib.sha256(("\x00".join(parts) if parts else text).encode("utf-8")).hexdigest()[:32]
        cached = self._dedupe.get(key)
        if cached and cached[0] > time.time():
            self.stats["dedupe_hits"] += 1
            log.info("dedupe hit chars=%s", len(text))
            return cached[1]

        waiter = self._inflight.get(key)
        if waiter is not None:
            self.stats["dedupe_hits"] += 1
            log.info("joined in-flight request chars=%s", len(text))
            await waiter["event"].wait()
            if "error" in waiter:
                raise waiter["error"]
            return waiter["reply"]

        slot: dict[str, Any] = {"event": asyncio.Event()}
        self._inflight[key] = slot
        self.stats["requests"] += 1
        try:
            reply = await (self._exchange_parts(list(parts)) if parts else self._exchange(text))
            self._dedupe[key] = (time.time() + self.cfg.dedupe_s, reply)
            slot["reply"] = reply
            return reply
        except Exception as exc:  # noqa: BLE001 - recorded then re-raised
            self.last_error = redact(str(exc))[:300]
            self.stats["errors"] += 1
            slot["error"] = exc
            raise
        finally:
            slot["event"].set()
            self._inflight.pop(key, None)

    async def _exchange(self, text: str) -> Reply:
        if self.client is None or self.bot is None:
            raise RuntimeError("gateway not ready")

        started = time.monotonic()
        async with self.lock:
            gap = self.cfg.min_send_gap_ms / 1000.0
            remaining = gap - (time.monotonic() - self._last_send)
            if remaining > 0:
                await asyncio.sleep(remaining)

            self._drain()
            try:
                sent = await self._send_with_flood_retry(text)
            finally:
                self._last_send = time.monotonic()

            self.stats["sent"] += 1
            log.info("sent id=%s chars=%s", sent.id, len(text))
            reply = await collect_reply(
                self.queue,
                start_after=sent.id,
                idle_ms=self.cfg.idle_ms,
                max_wait_s=self.cfg.max_wait_s,
                file_grace_s=self.cfg.file_grace_s,
            )
            if reply.timed_out:
                self.stats["timeouts"] += 1

        duration_ms = int((time.monotonic() - started) * 1000)
        self.history.append(
            {
                "at": datetime.now(timezone.utc).isoformat(),
                "telegram_message_id": sent.id,
                "prompt": redact(text)[:300],
                "reply": redact(reply.text)[:500],
                "reply_last_id": reply.last_message_id,
                "messages": reply.messages,
                "timed_out": reply.timed_out,
                "duration_ms": duration_ms,
            }
        )
        log.info(
            "reply messages=%s chars=%s timed_out=%s duration_ms=%s",
            reply.messages,
            len(reply.text),
            reply.timed_out,
            duration_ms,
        )
        return reply

    async def _exchange_parts(self, parts: list[str]) -> Reply:
        """Send a long prompt in parts. Replies to all parts but the last are read and thrown away."""
        if self.client is None or self.bot is None:
            raise RuntimeError("gateway not ready")

        started = time.monotonic()
        total = len(parts)
        gap = max(self.cfg.min_send_gap_ms, self.cfg.part_gap_ms) / 1000.0
        async with self.lock:
            for index, part in enumerate(parts, 1):
                remaining = gap - (time.monotonic() - self._last_send)
                if remaining > 0:
                    await asyncio.sleep(remaining)

                self._drain()
                try:
                    sent = await self._send_with_flood_retry(part)
                finally:
                    self._last_send = time.monotonic()
                self.stats["sent"] += 1
                log.info("sent part %s/%s id=%s chars=%s", index, total, sent.id, len(part))

                if index < total:
                    ack = await collect_reply(
                        self.queue,
                        start_after=sent.id,
                        idle_ms=self.cfg.idle_ms,
                        max_wait_s=self.cfg.part_ack_s,
                    )
                    if ack.timed_out:
                        log.warning("no acknowledgement for part %s/%s within %ss; continuing", index, total, self.cfg.part_ack_s)
                    else:
                        log.info("part %s/%s acknowledged (reply ignored, chars=%s)", index, total, len(ack.text))
                    continue

                reply = await collect_reply(
                    self.queue,
                    start_after=sent.id,
                    idle_ms=self.cfg.idle_ms,
                    max_wait_s=self.cfg.max_wait_s,
                    file_grace_s=self.cfg.file_grace_s,
                )
                if reply.timed_out:
                    self.stats["timeouts"] += 1

        duration_ms = int((time.monotonic() - started) * 1000)
        self.history.append(
            {
                "at": datetime.now(timezone.utc).isoformat(),
                "telegram_message_id": sent.id,
                "prompt": redact(parts[-1])[:300],
                "parts": total,
                "reply": redact(reply.text)[:500],
                "reply_last_id": reply.last_message_id,
                "messages": reply.messages,
                "timed_out": reply.timed_out,
                "duration_ms": duration_ms,
            }
        )
        log.info("reply to %s parts messages=%s chars=%s timed_out=%s duration_ms=%s", total, reply.messages, len(reply.text), reply.timed_out, duration_ms)
        return reply

    async def _send_with_flood_retry(self, text: str):  # noqa: ANN201
        assert self.client is not None and self.bot is not None
        try:
            return await self.client.send_message(self.bot, text)
        except FloodWaitError as exc:
            wait = int(getattr(exc, "seconds", 0) or 0)
            if wait > self.cfg.max_flood_wait_s:
                raise
            log.warning("telegram flood wait %ss; retrying once", wait)
            await asyncio.sleep(wait + 1)
            return await self.client.send_message(self.bot, text)

    async def reset(self) -> bool:
        """Send the configured reset command to the bot and clear the dedupe cache."""
        self._dedupe.clear()
        if not self.cfg.reset_command:
            return False
        async with self.lock:
            if self.client is None or self.bot is None:
                raise RuntimeError("gateway not ready")
            await self.client.send_message(self.bot, self.cfg.reset_command)
        log.info("sent reset command %r", self.cfg.reset_command)
        return True

    def stats_payload(self) -> dict[str, Any]:
        return {
            "uptime_s": int(time.time() - self.started_at),
            "busy": self.lock.locked(),
            "inflight": len(self._inflight),
            "history": len(self.history),
            "last_error": self.last_error,
            **self.stats,
        }

    def history_payload(self, limit: int = 10) -> list[dict[str, Any]]:
        return list(self.history)[-limit:][::-1]

    async def recent_messages(self, limit: int = 10) -> list[dict]:
        if self.client is None or self.bot is None:
            return []
        rows = []
        async for m in self.client.iter_messages(self.bot, limit=limit):
            rows.append(
                {
                    "id": m.id,
                    "out": bool(m.out),
                    "date": m.date.isoformat() if m.date else None,
                    "text": redact(m.message or "")[:4000],
                }
            )
        return rows

    def _drain(self) -> None:
        while not self.queue.empty():
            try:
                self.queue.get_nowait()
            except asyncio.QueueEmpty:
                return
