from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route
from telethon.errors import FloodWaitError

from .assembler import Reply
from .chunking import split_prompt
from .config import Config, load_config
from .redact import redact
from .telegram import TelegramGateway
from .tools import (
    PromptPlan,
    build_tool_prompt,
    compact_catalog,
    new_call_id,
    parse_reply,
    recent_tool_results,
    translate_command,
)

log = logging.getLogger("instnict.server")

MODEL_ID = "instnict"
MAX_PROMPT_CHARS = 3800

_INJECTION_BLOCKS = (
    re.compile(r"<EXTREMELY_IMPORTANT>.*?</EXTREMELY_IMPORTANT>", re.DOTALL),
    re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL),
    re.compile(r"<available_skills>.*?</available_skills>", re.DOTALL),
)


def strip_injections(text: str) -> str:
    """Remove agent-injected preamble blocks that OpenCode prepends to the prompt."""
    cleaned = text
    for pattern in _INJECTION_BLOCKS:
        cleaned = pattern.sub("", cleaned)
    cleaned = cleaned.strip()
    return cleaned or text.strip()


def _auth_error(request: Request, cfg: Config) -> JSONResponse | None:
    if not cfg.token:
        return None
    header = request.headers.get("authorization", "")
    if header != f"Bearer {cfg.token}":
        return JSONResponse(
            {"error": {"message": "invalid api key", "type": "invalid_request_error"}}, status_code=401
        )
    return None


def _extract_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and part.get("type") in (None, "text"):
                parts.append(str(part.get("text", "")))
        return "\n".join(p for p in parts if p)
    return ""


def build_prompt(messages: list[dict[str, Any]], preamble: bool, max_chars: int = MAX_PROMPT_CHARS) -> str:
    return _truncate(full_prompt(messages, preamble), max_chars)


def _truncate(text: str, max_chars: int) -> str:
    if len(text) > max_chars:
        return text[:max_chars] + "\n[...truncated]"
    return text


def full_prompt(messages: list[dict[str, Any]], preamble: bool) -> str:
    """The text to send for the last user message, not yet shortened."""
    last_user = ""
    for message in reversed(messages):
        if message.get("role") == "user":
            candidate = strip_injections(_extract_text(message.get("content")))
            if candidate:
                last_user = candidate.strip()
                break
    if not last_user:
        raise ValueError("no user message found")

    if preamble:
        system = "\n".join(
            _extract_text(m.get("content")).strip()
            for m in messages
            if m.get("role") == "system" and _extract_text(m.get("content")).strip()
        )
        if system:
            last_user = f"[system: {system[:1200]}]\n\n{last_user}"

    return last_user


def plan_prompt(messages: list[dict[str, Any]], cfg: Config, body: dict[str, Any]) -> PromptPlan:
    full = full_prompt(messages, cfg.preamble)
    tools = body.get("tools") or []
    catalog, names = ("", set())
    if cfg.tools_mode == "auto" and tools and body.get("tool_choice") != "none":
        catalog, names = compact_catalog(tools, set(cfg.tools_allowlist))

    if not names:
        # plain chat: a long prompt is sent in parts when it fits in the allowed number, else truncated
        if len(full) > cfg.max_prompt_chars and cfg.max_prompt_parts > 1:
            parts = split_prompt(full, cfg.max_prompt_chars, cfg.max_prompt_parts)
            if parts is not None and len(parts) > 1:
                log.info("long prompt chars=%s sent in %s parts", len(full), len(parts))
                return PromptPlan(parts[-1], set(), False, tuple(parts))
            log.warning(
                "prompt chars=%s needs more than %s parts; truncating to %s chars",
                len(full), cfg.max_prompt_parts, cfg.max_prompt_chars,
            )
        return PromptPlan(_truncate(full, cfg.max_prompt_chars), set(), False)

    user_text = _truncate(full, cfg.max_prompt_chars)

    shell_ok = bool(names & {"bash", "read", "glob", "grep"})
    results = recent_tool_results(messages)
    return PromptPlan(
        build_tool_prompt(user_text, results, catalog, bash_ok=shell_ok),
        names,
        True,
    )


def _usage(prompt: str, completion: str) -> dict[str, int]:
    prompt_tokens = max(1, len(prompt) // 4)
    completion_tokens = max(1, len(completion) // 4)
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
    }


def _chunks(text: str, size: int = 80) -> list[str]:
    return [text[i : i + size] for i in range(0, len(text), size)] or [""]


def create_app(cfg: Config | None = None, gateway: TelegramGateway | None = None) -> Starlette:
    cfg = cfg or load_config()
    gateway = gateway or TelegramGateway(cfg)

    @asynccontextmanager
    async def lifespan(app: Starlette):  # noqa: ANN201
        await gateway.start()
        yield
        await gateway.stop()

    async def models(request: Request) -> JSONResponse:
        denied = _auth_error(request, cfg)
        if denied:
            return denied
        return JSONResponse(
            {
                "object": "list",
                "data": [
                    {
                        "id": MODEL_ID,
                        "object": "model",
                        "created": int(time.time()),
                        "owned_by": "telegram",
                    }
                ],
            }
        )

    async def debug_chat(request: Request) -> JSONResponse:
        limit = int(request.query_params.get("limit", "10"))
        try:
            rows = await gateway.recent_messages(limit)
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"error": str(exc)}, status_code=502)
        return JSONResponse({"messages": rows})

    async def debug_send(request: Request) -> JSONResponse:
        body = await request.json()
        text = str(body.get("text", "")).strip()
        if not text:
            return JSONResponse({"error": "text required"}, status_code=400)
        if gateway.client is None or gateway.bot is None:
            return JSONResponse({"error": "not connected"}, status_code=503)
        sent = await gateway.client.send_message(gateway.bot, text)
        return JSONResponse({"id": sent.id})

    async def debug_history(request: Request) -> JSONResponse:
        limit = int(request.query_params.get("limit", "10"))
        return JSONResponse({"exchanges": gateway.history_payload(limit)})

    async def admin_reset(request: Request) -> JSONResponse:
        denied = _auth_error(request, cfg)
        if denied:
            return denied
        try:
            sent = await gateway.reset()
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"error": redact(str(exc))}, status_code=502)
        return JSONResponse({"reset": sent, "command": cfg.reset_command})

    async def health(request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "ok": gateway.ready,
                "bot": cfg.bot,
                "model": MODEL_ID,
                "session": str(cfg.session),
                **gateway.stats_payload(),
            }
        )

    async def chat_completions(request: Request) -> JSONResponse | StreamingResponse:
        denied = _auth_error(request, cfg)
        if denied:
            return denied
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            return JSONResponse(
                {"error": {"message": "invalid JSON body", "type": "invalid_request_error"}},
                status_code=400,
            )

        messages = body.get("messages") or []
        if not isinstance(messages, list) or not messages:
            return JSONResponse(
                {"error": {"message": "messages must be a non-empty array", "type": "invalid_request_error"}},
                status_code=400,
            )
        try:
            if os.getenv("CAPTURE_REQUESTS") == "1":
                (cfg.session.parent / "last_request.json").write_text(
                    json.dumps(body, ensure_ascii=False)[:200000]
                )
        except Exception:  # noqa: BLE001
            pass
        try:
            plan = plan_prompt(messages, cfg, body)
        except ValueError as exc:
            return JSONResponse(
                {"error": {"message": str(exc), "type": "invalid_request_error"}}, status_code=400
            )
        prompt = plan.text

        model = body.get("model") or MODEL_ID
        completion_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"
        created = int(time.time())

        try:
            if plan.parts:
                reply: Reply = await gateway.send_and_wait(prompt, parts=plan.parts)
            else:
                reply = await gateway.send_and_wait(prompt)
        except FloodWaitError as exc:
            wait = int(getattr(exc, "seconds", 0) or 0)
            log.warning("telegram flood wait %ss", wait)
            return JSONResponse(
                {
                    "error": {
                        "message": f"telegram rate limit: retry in {wait}s",
                        "type": "rate_limit_error",
                    }
                },
                status_code=429,
                headers={"Retry-After": str(max(wait, 1))},
            )
        except asyncio.TimeoutError:
            return JSONResponse(
                {"error": {"message": "bot reply timed out", "type": "timeout_error"}}, status_code=504
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("telegram exchange failed")
            return JSONResponse(
                {"error": {"message": f"telegram error: {redact(str(exc))}", "type": "upstream_error"}},
                status_code=502,
            )

        raw_text = redact(reply.text or "")
        content: str | None = raw_text
        tool_call = None
        if plan.tool_aware:
            content, tool_call = parse_reply(raw_text, plan.tool_names)
            if tool_call is not None and tool_call.name not in plan.tool_names:
                command = str(tool_call.arguments.get("command") or "")
                translated = translate_command(command, plan.tool_names)
                if translated is None:
                    content = f"[suggested command, no matching tool: {command}]"
                    tool_call = None
                else:
                    tool_call = translated

        if not tool_call and not (content or "").strip():
            error_type = "timeout_error" if reply.timed_out else "upstream_error"
            message = "bot did not reply before the timeout" if reply.timed_out else "bot returned an empty reply"
            return JSONResponse(
                {
                    "error": {
                        "message": message,
                        "type": error_type,
                        "telegram_message_id": reply.last_message_id,
                    }
                },
                status_code=504 if reply.timed_out else 502,
            )

        call_id = new_call_id() if tool_call else ""
        call_args = json.dumps(tool_call.arguments, ensure_ascii=False) if tool_call else ""
        if not body.get("stream"):
            if tool_call:
                message: dict[str, Any] = {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {"name": tool_call.name, "arguments": call_args},
                        }
                    ],
                }
                finish_reason = "tool_calls"
            else:
                message = {"role": "assistant", "content": content}
                finish_reason = "stop"
            return JSONResponse(
                {
                    "id": completion_id,
                    "object": "chat.completion",
                    "created": created,
                    "model": model,
                    "choices": [
                        {"index": 0, "message": message, "finish_reason": finish_reason}
                    ],
                    "usage": _usage(prompt, call_args or (content or "")),
                }
            )

        def frame(payload: dict[str, Any]) -> str:
            return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

        def delta(piece: str | None, finish: str | None = None) -> str:
            return frame(
                {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": model,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {} if piece is None else {"content": piece},
                            "finish_reason": finish,
                        }
                    ],
                }
            )

        def tool_call_frame() -> str:
            return frame(
                {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": model,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": call_id,
                                        "type": "function",
                                        "function": {
                                            "name": tool_call.name,
                                            "arguments": call_args,
                                        },
                                    }
                                ]
                            },
                            "finish_reason": None,
                        }
                    ],
                }
            )

        async def event_stream():  # noqa: ANN202
            yield frame(
                {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": model,
                    "choices": [
                        {"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}
                    ],
                }
            )
            if tool_call:
                yield tool_call_frame()
                yield delta(None, "tool_calls")
            else:
                for piece in _chunks(content or ""):
                    yield delta(piece)
                yield delta(None, "stop")
            yield "data: [DONE]\n\n"

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return Starlette(
        routes=[
            Route("/v1/models", models, methods=["GET"]),
            Route("/v1/chat/completions", chat_completions, methods=["POST"]),
            Route("/health", health, methods=["GET"]),
            Route("/debug/chat", debug_chat, methods=["GET"]),
            Route("/debug/history", debug_history, methods=["GET"]),
            Route("/debug/send", debug_send, methods=["POST"]),
            Route("/admin/reset", admin_reset, methods=["POST"]),
        ],
        lifespan=lifespan,
    )
