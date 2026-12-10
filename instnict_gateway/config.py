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
    )
