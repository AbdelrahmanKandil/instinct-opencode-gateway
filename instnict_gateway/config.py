from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


@dataclass(frozen=True)
class Config:
    api_id: int
    api_hash: str
    phone: str
    bot: str
    session: Path
    port: int
    idle_ms: int
    max_wait_s: int
    reset_command: str
    preamble: bool
    token: str
    min_send_gap_ms: int
    dedupe_s: int
    max_flood_wait_s: int
    tools_mode: str
    tools_allowlist: tuple[str, ...]
    host: str = "127.0.0.1"
    # the longest prompt sent to the bot (Telegram allows 4096 characters; "\n[...truncated]" is added after it)
    max_prompt_chars: int = 3800
    # a text-like document (json/txt/md) the bot sends back is downloaded when it is at most this many bytes; 0 turns it off
    max_file_bytes: int = 1_000_000
    # how long to keep waiting for a document the reply talks about, after the text stopped
    file_grace_s: float = 12.0
    # a prompt longer than max_prompt_chars is sent in up to this many parts (1 = never split, truncate instead)
    max_prompt_parts: int = 4
    # minimum gap between two parts of one prompt, in ms (never below min_send_gap_ms)
    part_gap_ms: int = 3000
    # how long to wait for the bot's short acknowledgement of each part but the last
    part_ack_s: int = 20


def _int_env(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(os.getenv(name, "").strip() or default)
    except ValueError:
        return default
    return min(max(value, low), high)


def load_config() -> Config:
    api_id = os.getenv("TG_API_ID", "").strip()
    api_hash = os.getenv("TG_API_HASH", "").strip()
    if not api_id or not api_hash:
        raise SystemExit("TG_API_ID / TG_API_HASH missing in .env")

    return Config(
        api_id=int(api_id),
        api_hash=api_hash,
        phone=os.getenv("TG_PHONE", "").strip(),
        bot=os.getenv("TG_BOT", "@instnict").strip(),
        session=Path(os.getenv("TG_SESSION", str(BASE_DIR / "instnict.session"))).expanduser(),
        port=int(os.getenv("PORT", "8788")),
        idle_ms=int(os.getenv("IDLE_MS", "900")),
        max_wait_s=int(os.getenv("MAX_WAIT_S", "180")),
        reset_command=os.getenv("RESET_COMMAND", "").strip(),
        preamble=os.getenv("PREAMBLE", "0").strip() == "1",
        token=os.getenv("GATEWAY_TOKEN", "").strip(),
        min_send_gap_ms=int(os.getenv("MIN_SEND_GAP_MS", "1200")),
        dedupe_s=int(os.getenv("DEDUPE_S", "60")),
        max_flood_wait_s=int(os.getenv("MAX_FLOOD_WAIT_S", "90")),
        tools_mode=os.getenv("TOOLS_MODE", "off").strip().lower() or "off",
        tools_allowlist=tuple(
            name.strip()
            for name in os.getenv(
                "TOOLS_ALLOWLIST", "bash,shell,read,write,edit,glob,grep,list"
            ).split(",")
            if name.strip()
        ),
        host=os.getenv("HOST", "127.0.0.1").strip() or "127.0.0.1",
        max_prompt_chars=_int_env("MAX_PROMPT_CHARS", 3800, 200, 4080),
        max_file_bytes=_int_env("MAX_FILE_BYTES", 1_000_000, 0, 1_000_000),
        file_grace_s=float(_int_env("FILE_GRACE_S", 12, 0, 60)),
        max_prompt_parts=_int_env("MAX_PROMPT_PARTS", 4, 1, 8),
        part_gap_ms=_int_env("PART_GAP_MS", 3000, 0, 30000),
        part_ack_s=_int_env("PART_ACK_S", 20, 1, 120),
    )
