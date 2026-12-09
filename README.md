# instnict-gateway

OpenAI-compatible HTTP gateway that lets OpenCode (or any OpenAI client) use the
Telegram bot **@instinct_telegram_bot** as if it were a model.

It logs in as a Telegram *user* account (a bot cannot message another bot),
sends your prompt as a normal chat message, waits for the bot's reply, and
returns it as a chat completion.

```
OpenCode ──/v1/chat/completions──► gateway (127.0.0.1:8788)
                                     │  one request at a time
                                     ▼
                              Telethon user session
                                     │  send text
                                     ▼
                                @instinct_telegram_bot
                                     │  messages / edits / typing
                                     ▼
                            reply assembler ──► SSE / JSON
```

## Requirements

- Python 3.12
- A Telegram account (preferably a spare one) that can chat with the bot
- `api_id` / `api_hash` from <https://my.telegram.org>

## Setup

```sh
cd ~/instnict-gateway
cp .env.example .env        # fill in TG_API_ID / TG_API_HASH / TG_PHONE
uv sync                     # needs network; see fallback below
```

If pypi is unreachable, `run.sh` falls back to the local development venv at
`~/telegram-recon-mcp/.venv`, which already has Telethon, Starlette and uvicorn.

### Login (one time)

```sh
./run.sh login        # interactive: asks for the OTP (and 2FA password)
```

Non-interactive alternative (`login.py` writes a prompt and waits):

```sh
PYTHONPATH=$PWD ~/telegram-recon-mcp/.venv/bin/python -m instnict_gateway.login
# then write the code into otp.txt (and password.txt if 2FA is enabled)
```

The session is stored in `instnict.session` — treat it like a password
(`chmod 600`).

## Run

```sh
./run.sh                        # foreground
nohup ./run.sh > server.log 2>&1 &   # background
./install-service.sh            # optional: start at login via LaunchAgent
```

Endpoints:

| Path | Purpose |
|---|---|
| `GET /health` | session / bot status |
| `GET /v1/models` | model list (`instnict`) |
| `POST /v1/chat/completions` | chat completions (JSON or SSE) |
| `GET /debug/chat?limit=10` | last messages in the bot chat (diagnostics) |
| `GET /debug/history?limit=10` | recent prompts/replies with timing (redacted) |
| `POST /debug/send` `{"text":"..."}` | send without waiting (diagnostics) |
| `POST /admin/reset` | send `RESET_COMMAND` and clear the dedupe cache |

Smoke test:

```sh
curl -s http://127.0.0.1:8788/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"instnict","messages":[{"role":"user","content":"Reply with the word pong"}]}'
```

## Docker

Everything (Python, dependencies, Telegram session) runs in one container; only
the API port is published, on loopback.

```sh
cp .env.example .env        # fill TG_API_ID / TG_API_HASH / TG_PHONE
./docker.sh build
./docker.sh login           # type the Telegram code at the prompt
./docker.sh up              # API on http://127.0.0.1:8788/v1
./docker.sh test            # one live chat completion
./docker.sh logs            # follow
./docker.sh down            # stop
```

- `./state/` holds `instnict.session` (persisted volume, chmod 600). Delete it to
  log in again with a different account.
- The container listens on `0.0.0.0:8788` internally but Compose publishes it as
  `127.0.0.1:8788` only. Change the host port with `GATEWAY_PORT=8789 ./docker.sh up`.
- Don't run the Docker gateway and the LaunchAgent at the same time — they would
  share the same Telegram account/session.
- If `docker compose run` has no TTY, the login falls back to file relay: write
  the code to `state/otp.txt` (and `state/password.txt` for 2FA).
- This machine runs the Docker gateway on `:8788`; the LaunchAgent is disabled
  (`launchctl disable gui/$(id -u)/com.fathy.instnict-gateway`) so only one
  process uses the Telegram session.



Already added to `~/.config/opencode/opencode.jsonc`:

```jsonc
{
  "provider": {
    "instnict": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "Instinct (Telegram)",
      "options": {
        "baseURL": "http://127.0.0.1:8788/v1",
        "apiKey": "local",
        "timeout": 190000
      },
      "models": {
        "instnict": {
          "name": "Instinct",
          "limit": { "context": 200000, "output": 8192 },
          "capabilities": { "tools": false, "input": ["text"], "output": ["text"] }
        }
      }
    }
  },
  "agent": {
    "title":   { "model": "opencode-go/deepseek-v4.1-flash" },
    "summary": { "model": "opencode-go/deepseek-v4.1-flash" }
  }
}
```

The `title` / `summary` agent overrides matter: without them OpenCode sends its
title-generation and compaction prompts to the gateway too, which spams the bot
and fails because the bot does not produce OpenCode's summary template.

Use it:

```sh
opencode run -m instnict/instnict "hello"
opencode               # interactive, then pick "instnict" in the model picker
```

## Behaviour

- **Only the latest user message is forwarded.** The bot keeps its own chat
  memory, so continuity comes from Telegram, not from OpenCode's history.
- Injected instruction blocks (`<EXTREMELY_IMPORTANT>`, `<system-reminder>`) are
  stripped before forwarding; the real prompt is what follows them.
- **One shared chat** per Telegram account: all OpenCode sessions talk to the
  same bot thread. `RESET_COMMAND` (e.g. `/new`) is sent when a fresh OpenCode
  conversation starts, if configured.
- Replies are assembled from one or more Telegram messages; edits replace the
  text; completion needs `IDLE_MS` of silence after the last message/typing
  update, capped by `MAX_WAIT_S`.
- Streaming is synthesized: the full reply is produced first, then emitted as
  OpenAI SSE chunks.
- **Tool calling works through a compact shell protocol.** The bot refuses
  `{"tool":...}` JSON, but answers `{"command":"ls"}`. The gateway translates
  that into the file tools OpenCode actually offers (`read`, `grep`, `glob`) or
  `bash` when it is exposed.
- **Don't chat with the bot from the same account while it serves a request.**
  The gateway shares the bot thread; an interleaved message can be captured as
  the reply. Use the Telegram app on another account, or wait.
- Images, files and voice are not forwarded.
- The bot can be slow (≈5–30 s, longer for complex requests) and may briefly
  ignore messages when busy; `MAX_WAIT_S` (default 180 s) bounds the wait.

### Tool calling

The bot's guardrail rejects tool-call JSON, so the gateway asks for the smallest
thing that works — a bare command object:

```
{"command":"<shell command>"}
```

and maps it onto the tools OpenCode actually exposes:

| Bot command | Tool call |
|---|---|
| `ls [dir]` | `read(path=dir or ".")` |
| `cat` / `head` / `tail FILE` | `read(path=FILE)` |
| `grep` / `rg PATTERN [PATH]` | `grep(pattern, path)` |
| `find [PATH]` | `glob(pattern="**/*", path)` |
| other commands, when `bash` is offered | `bash(command)` |

Pipelines and redirections are reduced to the first command. Commands with no
mapping are **not executed**; they return as
`[suggested command, no matching tool: ...]`. Write/edit operations still need a
real coding model.

Requires `TOOLS_MODE=auto` and `capabilities.tools: true` (both are set in this
setup). Unit coverage lives in `tests/test_tools.py` and `tests/test_server.py`.

## Environment

| Variable | Default | Meaning |
|---|---|---|
| `TG_API_ID`, `TG_API_HASH` | — | Telegram app credentials |
| `TG_PHONE` | — | account phone (international format) |
| `TG_BOT` | `@instinct_telegram_bot` | target bot |
| `TG_SESSION` | `./instnict.session` | session file |
| `PORT` | `8788` | local port |
| `IDLE_MS` | `1500` | silence before a reply is considered done |
| `MAX_WAIT_S` | `180` | hard cap per request |
| `RESET_COMMAND` | *(empty)* | message sent at the start of a new conversation |
| `PREAMBLE` | `0` | forward OpenCode's system prompt as a prefix |
| `GATEWAY_TOKEN` | *(empty)* | require `Authorization: Bearer <token>` |
| `MIN_SEND_GAP_MS` | `1200` | minimum gap between Telegram sends |
| `DEDUPE_S` | `60` | reuse a reply for an identical prompt within this window |
| `MAX_FLOOD_WAIT_S` | `90` | sleep-and-retry up to this long on Telegram flood wait |
| `TOOLS_MODE` | `off` | `auto` enables the compact command/tool loop |
| `TOOLS_ALLOWLIST` | `bash,read,write,edit,glob,grep,list` | tools offered in `auto` mode |
| `CAPTURE_REQUESTS` | `0` | dump the last request body next to the session (debug) |

## Troubleshooting

- **"Compaction summary did not match the required template"** — OpenCode tried
  to compact using the bot. Keep the `agent.title` / `agent.summary` overrides
  and the 200k context limit. Delete the stuck session with
  `opencode session delete <id>` if a run is wedged.
- **Bot not replying** — check `GET /debug/chat`; the bot may be busy or rate
  limiting. Wait, then retry.
- **`database is locked`** on startup — an old gateway process still holds the
  session file: `pkill -9 -f instnict_gateway` and start again.
- **A tool call never appears** — check `GET /debug/chat`: if the bot answered
  `{"command":...}` but OpenCode has no matching tool, the gateway returns the
  command as text instead of executing it.
- **The reply looks unrelated** — someone messaged the bot from the same
  account while a request was in flight. Retry without touching the chat.
- **Model missing from the picker** — it is listed as `instnict/instnict`;
  `opencode models | grep instnict`.

## Tests

```sh
PYTHONPATH=$PWD ~/telegram-recon-mcp/.venv/bin/python -m unittest discover -s tests -v
```

Before pushing, `./scripts/check-secrets.sh` verifies that no `.env`, session
file, or credential pattern is tracked. Enable it as a pre-commit hook with
`git config core.hooksPath .githooks`.
