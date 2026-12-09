from __future__ import annotations

import asyncio
import time

from telethon import TelegramClient, events
from telethon.tl.types import UpdateUserTyping

from .config import load_config

START = time.monotonic()


def stamp() -> str:
    return f"{time.monotonic() - START:6.2f}s"


async def main() -> None:
    cfg = load_config()
    client = TelegramClient(str(cfg.session), cfg.api_id, cfg.api_hash)
    await client.connect()
    bot = await client.get_entity(cfg.bot)

    @client.on(events.NewMessage(from_users=bot.id))
    async def on_new(event):  # noqa: ANN001
        text = event.raw_text or ""
        print(f"{stamp()} NEW   id={event.id} len={len(text)} {text[:300]!r}", flush=True)

    @client.on(events.MessageEdited(from_users=bot.id))
    async def on_edit(event):  # noqa: ANN001
        text = event.raw_text or ""
        print(f"{stamp()} EDIT  id={event.id} len={len(text)} {text[:300]!r}", flush=True)

    @client.on(events.Raw(types=UpdateUserTyping))
    async def on_typing(update):  # noqa: ANN001
        print(f"{stamp()} TYPING user={update.user_id} action={type(update.action).__name__}", flush=True)

    print(f"{stamp()} sending hello to {cfg.bot}", flush=True)
    sent = await client.send_message(bot, "hello")
    print(f"{stamp()} sent id={sent.id}", flush=True)

    await asyncio.sleep(45)
    print(f"{stamp()} probe done", flush=True)
    await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
