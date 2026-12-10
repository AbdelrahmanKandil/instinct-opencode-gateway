from __future__ import annotations

import json
import re
import shlex
import uuid
from dataclasses import dataclass
from typing import Any

INSTRUCTIONS_BASH = (
    "I run shell commands on my machine; you tell me the next one.\n"
    'Reply with JSON only: {"command":"<shell command>"}\n'
    "If the task is done, reply with the final answer as plain text."
)

INSTRUCTIONS_JSON = (
    "[tool protocol] You may call tools. Reply with exactly ONE JSON object and no prose:\n"
    '  call: {"tool":"<name>","arguments":{...}}\n'
    '  done: {"answer":"<text>"}\n'
    "Use a tool only when you need real data or to change files. Otherwise answer."
)

BASH_LANGS = {"bash", "sh", "shell", "zsh", "console"}
# OpenCode <2 calls its shell tool "bash"; 2.x calls it "shell".
SHELL_TOOLS = ("bash", "shell")
_GLOB_CHARS = re.compile(r"[*?\[]")

CATALOG_BUDGET = 800
RESULTS_BUDGET = 1500
USER_BUDGET = 700


@dataclass
class PromptPlan:
    text: str
    tool_names: set[str]
    tool_aware: bool
    # when set, the prompt is sent as these parts in order (only the reply to the last one is returned)
    parts: tuple[str, ...] = ()


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any]


def _first_line(text: Any, limit: int) -> str:
    return str(text or "").strip().split("\n")[0][:limit]


def compact_catalog(tools: list[dict], allowlist: set[str]) -> tuple[str, set[str]]:
    lines: list[str] = []
    names: set[str] = set()
    for item in tools or []:
        fn = item.get("function") if isinstance(item, dict) else None
        if not isinstance(fn, dict):
            continue
        name = str(fn.get("name") or "").strip()
        if not name or (allowlist and name not in allowlist):
            continue
        params = fn.get("parameters") or {}
        props = params.get("properties") or {}
        required = set(params.get("required") or [])
        args = ", ".join(f"{k}{'*' if k in required else ''}" for k in list(props)[:8])
        desc = _first_line(fn.get("description"), 90)
        lines.append(f"- {name}({args}): {desc}")
        names.add(name)
    text = "\n".join(lines)
    if len(text) > CATALOG_BUDGET:
        text = text[:CATALOG_BUDGET] + "\n[...tools truncated]"
    return text, names


def recent_tool_results(messages: list[dict[str, Any]]) -> str:
    """Tool results / notes that follow the latest user message."""
    names_by_id: dict[str, str] = {}
    for message in messages:
        if message.get("role") != "assistant":
            continue
        for call in message.get("tool_calls") or []:
            call_id = str(call.get("id") or "")
            fn = call.get("function") or {}
            if call_id:
                names_by_id[call_id] = str(fn.get("name") or "tool")

    results: list[str] = []
    idx = len(messages) - 1
    while idx >= 0 and messages[idx].get("role") != "user":
        message = messages[idx]
        if message.get("role") == "tool":
            content = message.get("content")
            text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
            name = names_by_id.get(str(message.get("tool_call_id") or ""), "tool")
            results.append(f"[{name}] {text}")
        idx -= 1
    return "\n".join(reversed(results))


def build_tool_prompt(
    user_text: str,
    tool_results: str,
    catalog: str,
    *,
    bash_ok: bool = True,
) -> str:
    if bash_ok:
        parts = [INSTRUCTIONS_BASH]
        if tool_results:
            trimmed = tool_results[:RESULTS_BUDGET]
            if len(tool_results) > RESULTS_BUDGET:
                trimmed += "\n[...truncated]"
            parts.append("Last output:\n" + trimmed)
        parts.append("Task: " + user_text[:USER_BUDGET].strip())
        return "\n\n".join(parts)

    instructions = INSTRUCTIONS_JSON
    parts = [instructions, "Tools available to me:\n" + (catalog or "(none)")]
    if tool_results:
        trimmed = tool_results[:RESULTS_BUDGET]
        if len(tool_results) > RESULTS_BUDGET:
            trimmed += "\n[...results truncated]"
        parts.append(
            "I ran the last step. Output:\n" + trimmed + "\n"
            "Decide the next bash command, or give your final answer if the task is done."
        )
    parts.append("My request:\n" + user_text[:USER_BUDGET])
    return "\n\n".join(parts)


_FENCE_RE = re.compile(r"```([a-zA-Z0-9_+-]*)[ \t]*\n(.*?)```", re.DOTALL)


def _fenced_blocks(text: str) -> list[tuple[str, str]]:
    return [(m.group(1), m.group(2)) for m in _FENCE_RE.finditer(text)]


def _strip_fences(text: str) -> str:
    stripped = text.strip()
    match = re.match(r"^```[a-zA-Z0-9_-]*\s*(.*?)\s*```$", stripped, re.DOTALL)
    if match:
        return match.group(1).strip()
    return stripped


def _iter_json_objects(text: str):  # noqa: ANN201
    for start, char in enumerate(text):
        if char != "{":
            continue
        depth = 0
        in_string = False
        escaped = False
        for pos in range(start, len(text)):
            ch = text[pos]
            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
                continue
            if ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    yield text[start : pos + 1]
                    break


def _decode(obj: dict[str, Any]) -> tuple[str | None, ToolCall | None]:
    if "answer" in obj and isinstance(obj["answer"], str):
        return obj["answer"], None
    if "final" in obj and isinstance(obj["final"], str):
        return obj["final"], None

    # Compact form the bot accepts: {"command":"ls -la"}
    for key in ("command", "cmd", "shell", "run"):
        value = obj.get(key)
        if isinstance(value, str) and value.strip():
            command = value.strip()
            if command.startswith("$ "):
                command = command[2:]
            return None, ToolCall(name="bash", arguments={"command": command})

    call = obj
    if isinstance(obj.get("function"), dict):
        call = obj["function"]
    name = call.get("tool") or call.get("name") or call.get("function")
    if isinstance(name, dict):
        name = name.get("name")
    if not isinstance(name, str) or not name.strip():
        return None, None

    args: Any = call.get("arguments", call.get("args", call.get("parameters", {})))
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except json.JSONDecodeError:
            return None, None
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return None, None
    return None, ToolCall(name=name.strip(), arguments=args)


def shell_tool(available: set[str]) -> str | None:
    """The name of the shell tool the client offers, if any."""
    for name in SHELL_TOOLS:
        if name in available:
            return name
    return None


def _is_glob(value: str) -> bool:
    return bool(_GLOB_CHARS.search(value))


def _first_segment(command: str) -> str:
    return re.split(r"[|<>;&]", command, maxsplit=1)[0].strip()


def translate_command(command: str, available: set[str]) -> ToolCall | None:
    """Map a small shell command onto the file tools OpenCode actually offers."""
    command = _first_segment(command)
    if not command:
        return None
    try:
        parts = shlex.split(command)
    except ValueError:
        return None
    if not parts:
        return None

    base = parts[0]
    args = [p for p in parts[1:] if not p.startswith("-") and p not in ("|", "||", "&&", ";")]

    if base in ("ls", "dir", "ll", "la"):
        path = args[0] if args else "."
        if _is_glob(path) and "glob" in available:
            return ToolCall("glob", {"pattern": path})
        if "read" in available:
            return ToolCall("read", {"path": path})
        if "glob" in available:
            return ToolCall("glob", {"pattern": "*", "path": path})

    if base in ("cat", "head", "tail", "less", "more", "bat", "wc", "nl") and args:
        path = args[-1]
        if _is_glob(path):
            if "glob" in available:
                return ToolCall("glob", {"pattern": path})
        elif "read" in available:
            return ToolCall("read", {"path": path})

    if base in ("grep", "egrep", "rg", "ag") and args:
        pattern = args[0]
        paths = args[1:]
        if "grep" in available:
            arguments: dict[str, Any] = {"pattern": pattern, "path": "."}
            if len(paths) == 1 and not _is_glob(paths[0]):
                arguments["path"] = paths[0]
            elif len(paths) == 1 and paths[0] not in ("*", "**", "**/*"):
                arguments["include"] = paths[0]
            return ToolCall("grep", arguments)

    if base == "find":
        path = parts[1] if len(parts) > 1 and not parts[1].startswith("-") else "."
        if "glob" in available:
            pattern = "**/*"
            if "-name" in parts:
                idx = parts.index("-name")
                if idx + 1 < len(parts):
                    pattern = "**/" + parts[idx + 1]
            return ToolCall("glob", {"pattern": pattern, "path": path})

    return None


def parse_reply(text: str, allowed: set[str]) -> tuple[str | None, ToolCall | None]:
    """Return (answer_text, tool_call). Falls back to plain text as an answer."""
    raw = text or ""
    blocks = _fenced_blocks(raw)
    if len(blocks) == 1:
        lang, body = blocks[0]
        language = lang.lower()
        if language in BASH_LANGS and shell_tool(allowed) and body.strip():
            command = body.strip()
            if command.startswith("$ "):
                command = command[2:]
            return None, ToolCall(name="bash", arguments={"command": command})

    candidates: list[str] = [_strip_fences(raw)]
    for lang, body in blocks:
        if lang.lower() in ("json", ""):
            candidates.append(body.strip())
    candidates.extend(_iter_json_objects(raw))

    for candidate in candidates:
        try:
            obj = json.loads(candidate)
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(obj, dict):
            continue

        if isinstance(obj.get("tool_calls"), list) and obj["tool_calls"]:
            answer, call = _decode(obj["tool_calls"][0])
        else:
            answer, call = _decode(obj)
        if answer is not None:
            return answer, None
        if call is not None and (not allowed or call.name in allowed or call.name in SHELL_TOOLS):
            return None, call

    return raw.strip(), None


def resolve_call(call: ToolCall, available: set[str]) -> ToolCall | None:
    """Fit a parsed call onto the tools the client offers, or None if nothing fits.

    Shell commands go to the client's shell tool under its own name; without
    one, simple read-only commands are mapped onto read/grep/glob.
    """
    if call.name in SHELL_TOOLS:
        command = str(call.arguments.get("command") or "").strip()
        if not command:
            return None
        shell = shell_tool(available)
        if shell:
            return ToolCall(shell, {**call.arguments, "command": command})
        return translate_command(command, available)
    if call.name in available:
        return call
    return None


def new_call_id() -> str:
    return f"call_{uuid.uuid4().hex[:24]}"
