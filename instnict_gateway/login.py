from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError

from .config import load_config


async def wait_for_secret(path: Path, timeout_s: int = 600) -> str:
    """Wait for a secret to be written to `path`, then consume and delete it."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while loop.time() < deadline:
        if path.exists():
            value = path.read_text().strip()
            path.unlink(missing_ok=True)
            if value:
                return value
        await asyncio.sleep(1)
    raise TimeoutError(f"timed out waiting for {path.name}")


async def read_secret(path: Path, prompt: str) -> str:
    """Interactive on a TTY (docker compose run), file-based otherwise."""
    if sys.stdin.isatty():
        return input(prompt).strip()
    print(f"awaiting {path.name} (write the value to {path})", flush=True)
    return await wait_for_secret(path)


async def main() -> None:
    cfg = load_config()
    otp_file = cfg.session.parent / "otp.txt"
    password_file = cfg.session.parent / "password.txt"
    client = TelegramClient(str(cfg.session), cfg.api_id, cfg.api_hash)
    await client.connect()

    if await client.is_user_authorized():
        me = await client.get_me()
        print(f"Already authorized as {me.id} (@{me.username}).", flush=True)
    else:
        print(f"Requesting login code for {cfg.phone} ...", flush=True)
        sent = await client.send_code_request(cfg.phone)
        print(f"code_sent phone_code_hash={sent.phone_code_hash}", flush=True)

        code = await read_secret(otp_file, "Enter the Telegram login code: ")
        try:
            await client.sign_in(phone=cfg.phone, code=code, phone_code_hash=sent.phone_code_hash)
        except SessionPasswordNeededError:
            print("2FA required", flush=True)
            password = await read_secret(password_file, "Enter your 2FA password: ")
            await client.sign_in(password=password)

        me = await client.get_me()
        print(f"LOGGED_IN id={me.id} username={me.username} name={me.first_name}", flush=True)

    try:
        entity = await client.get_entity(cfg.bot)
        print(
            f"TARGET id={entity.id} type={type(entity).__name__} "
            f"title={getattr(entity, 'title', None)!r} "
            f"username={getattr(entity, 'username', None)!r}",
            flush=True,
        )
    except Exception as exc:  # noqa: BLE001 - diagnostics
        print(f"TARGET_ERROR {type(exc).__name__}: {exc}", flush=True)

    await client.disconnect()
    print("DONE", flush=True)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:  # noqa: BLE001 - surface login failure
        print(f"LOGIN_FAILED {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        raise SystemExit(1)
