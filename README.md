# Instinct OpenAI Gateway

**Use the [@instinct_telegram_bot](https://t.me/instinct_telegram_bot) chatbot as an OpenAI-compatible model inside [OpenCode](https://opencode.ai).**

![Python](https://img.shields.io/badge/python-3.12-blue)
![Docker](https://img.shields.io/badge/docker-ready-2496ED?logo=docker&logoColor=white)
![API](https://img.shields.io/badge/API-OpenAI--compatible-412991)
![Tests](https://img.shields.io/badge/tests-73%20passing-brightgreen)
![Platform](https://img.shields.io/badge/platform-macOS%20%7C%20Linux%20%7C%20Windows-lightgrey)

OpenCode speaks the OpenAI Chat Completions API. Instinct only speaks Telegram.
This gateway bridges the two: it logs in as a Telegram **user**, sends your
prompt as a normal chat message, waits for the bot's answer, and returns it as
`/v1/chat/completions` — including streaming and tool calls through
OpenCode's shell tool.

> Not affiliated with Instinct or Telegram. Use a **spare account**; automating a
> user account is a gray area under Telegram's terms.

---

## Warnings

> **If the bot goes silent.** The bot sometimes stops answering. Send it a
> casual message from the Telegram app (for example "I love you") to wake the
> thread. If it replies, send a *different* short message — repeating the same
> text can trip Telegram's anti-spam/flood limits and get the account
> restricted.

---

## Contents

- [⚠️ Warnings](#warnings)
- [Why this exists](#why-this-exists)
- [Features](#features)
- [How it works](#how-it-works)
- [Install](#install)
- [Configure OpenCode](#configure-opencode)
- [API](#api)
- [Tool calling](#tool-calling)
- [Configuration](#configuration)
- [Helper commands](#helper-commands)
- [Project layout](#project-layout)
- [Troubleshooting](#troubleshooting)
- [Security & privacy](#security--privacy)
- [Limitations](#limitations)
- [Development](#development)

---

## Why this exists

A Telegram bot cannot message another bot. To use `@instinct_telegram_bot` as a
model, something has to log in as a **user account**, talk to the bot in a
private chat, and translate the conversation into HTTP. That is exactly what
this project does — with the boring parts (OTP/2FA login, multi-message replies,
typing indicators, edits, flood waits, retries, dedupe, secret redaction) already
handled.

## Features

| | |
|---|---|
| **OpenAI-compatible** | `GET /v1/models`, `POST /v1/chat/completions` (JSON + SSE) |
| **Real session login** | API ID/hash, phone OTP, optional 2FA; session persisted |
| **Smart reply assembly** | multiple messages, edits, typing-aware "done" detection |
| **Tool calling** | compact command JSON translated to `read`/`grep`/`glob`/`bash` |
| **Resilient** | request dedupe, min send gap, Telegram flood-wait backoff, hard timeout |
| **Secret-safe** | outbound redaction, no `.env`/session in git, pre-commit scan |
| **Docker-first** | one image, one compose file, healthcheck, tiny footprint |
| **Installers** | `install.sh` (macOS/Linux) and `install.ps1` (Windows) |
| **Diagnostics** | `/health`, `/debug/chat`, `/debug/history`, `/admin/reset` |
| **Tested** | 59 unit/integration tests |

## How it works

```mermaid
flowchart LR
    A[OpenCode] -->|POST /v1/chat/completions| B[Gateway<br/>FastAPI/Starlette]
    B -->|queue, 1 at a time| C[Telethon user session]
    C -->|send message| D[Telegram]
    D --> E["@instinct_telegram_bot"]
    E -->|messages, edits, typing| C
    C --> F[Reply assembler]
    F -->|SSE or JSON| B
    B --> A
```

1. OpenCode sends the latest user prompt (injected instruction blocks are
   stripped).
2. The gateway forwards it to the bot from your Telegram account.
3. Incoming messages/edits are assembled into one answer; completion is decided
   by a quiet period after the last message/typing update.
4. The answer is redacted and streamed back as OpenAI chunks or a JSON body.

Requests are serialized because one Telegram chat cannot serve two turns at once.

## Install

### macOS / Linux (one command)

```bash
git clone https://github.com/SecFathy/instinct-opencode-gateway.git
cd instinct-opencode-gateway
./install.sh
```

The installer:

1. checks Docker and starts it if needed (offers to install Homebrew/Docker),
2. asks for your Telegram `api_id`, `api_hash`, phone and bot username,
3. writes `.env` (`chmod 600`) and `state/`,
4. builds the image,
5. runs the one-time Telegram login,
6. starts the gateway and waits for `/health`.

### Windows (Docker Desktop)

```powershell
git clone https://github.com/SecFathy/instinct-opencode-gateway.git
cd instinct-opencode-gateway
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

If the code prompt does not accept input, the login falls back to file relay:
write the code to `state\otp.txt` (and `state\password.txt` for 2FA).

### Manual (Docker)

```bash
cp .env.example .env        # fill TG_API_ID, TG_API_HASH, TG_PHONE
./docker.sh build
./docker.sh login           # enter the Telegram code
./docker.sh up
```

### Manual (no Docker)

Requires Python 3.12.

```bash
uv sync
cp .env.example .env        # fill credentials
./run.sh login
./run.sh
```

### Get Telegram API credentials

1. Open <https://my.telegram.org> and log in with the **spare account**.
2. Go to **API development tools**, create an app.
3. Copy `api_id` and `api_hash` into `.env`.

## Configure OpenCode

Add the provider to `~/.config/opencode/opencode.json` (or `opencode.jsonc`):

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
          "capabilities": { "tools": true, "input": ["text"], "output": ["text"] }
        }
      }
    }
  },

  // Important: keep OpenCode's own title/compaction prompts off the bot.
  "agent": {
    "title":   { "model": "opencode-go/deepseek-v4.1-flash" },
    "summary": { "model": "opencode-go/deepseek-v4.1-flash" }
  }
}
```

The model appears as **`instnict/instnict`**:

```bash
opencode run -m instnict/instnict "hello"
opencode                 # pick "instnict" in the model picker
```

> The `agent.title` / `agent.summary` overrides matter. Without them, OpenCode
> sends its title-generation and compaction prompts to the gateway too, which
> wastes bot messages and fails (the bot cannot produce OpenCode's summary
> template).

## API

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | status, uptime, counters |
| `GET` | `/v1/models` | lists `instnict` |
| `POST` | `/v1/chat/completions` | JSON or SSE |
| `GET` | `/debug/chat?limit=10` | last messages in the bot thread |
| `GET` | `/debug/history?limit=10` | recent prompts/replies with timing (redacted) |
| `POST` | `/debug/send` | send raw text without waiting |
| `POST` | `/admin/reset` | send `RESET_COMMAND` + clear dedupe |

```bash
curl -s http://127.0.0.1:8788/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"instnict","messages":[{"role":"user","content":"say hello"}]}'
```

Streaming is standard SSE (`data: {...}` … `data: [DONE]`).

## Tool calling

The bot refuses tool-call JSON (`{"tool":...}` — its own guardrail says *"I don't
put tool commands in chat as text"*). It does answer a bare command object,
framed as advice:

```json
{"command":"ls -la"}
```

The gateway asks only for that, then hands it to OpenCode's shell tool
(`shell` in OpenCode 2.x, `bash` in older versions — both are recognised). The
command runs exactly as the bot wrote it, so writes, edits and pipelines work.

If the shell tool is not offered (or not in `TOOLS_ALLOWLIST`), simple read-only
commands are mapped onto the file tools instead:

| Bot command | Tool call |
|---|---|
| `ls [dir]` | `read(path=dir or ".")` |
| `ls *.md` | `glob(pattern="*.md")` |
| `cat` / `head` / `tail` / `wc FILE` | `read(path=FILE)` |
| `grep` / `rg PATTERN [PATH]` | `grep(pattern, path)` |
| `grep PATTERN *.py` | `grep(pattern, path=".", include="*.py")` |
| `find [PATH] [-name GLOB]` | `glob(pattern="**/GLOB", path)` |

Pipelines are reduced to their first command. Commands with no mapping are **not
executed** — they come back as `[suggested command, no matching tool: ...]`.

The bot never answers system-prompt-style instructions (a `[tool protocol]`
header, tool catalogs, `{"tool":...}` schemas). Keep the prompt conversational.

Enable with `TOOLS_MODE=auto` (default in `.env.example`) and
`"capabilities": { "tools": true }`.

> **Security:** with a shell tool, a third-party bot chooses commands that run
> on your machine, and command output is sent back to it over Telegram. Set
> OpenCode's shell permission to `ask`, and only use it in a directory with
> nothing sensitive.

## Configuration

`.env` (loaded by Docker Compose and by `run.sh`):

| Variable | Default | Description |
|---|---|---|
| `TG_API_ID` | — | Telegram app id |
| `TG_API_HASH` | — | Telegram app hash |
| `TG_PHONE` | — | account phone, international format |
| `TG_BOT` | `@instinct_telegram_bot` | target bot |
| `TG_SESSION` | `./instnict.session` | session file (Docker uses `/app/state/…`) |
| `PORT` | `8788` | container/listener port |
| `HOST` | `127.0.0.1` | bind address (`0.0.0.0` inside Docker) |
| `IDLE_MS` | `1500` | quiet period that ends a reply |
| `MAX_WAIT_S` | `180` | hard request cap |
| `RESET_COMMAND` | *(empty)* | sent on a fresh conversation (e.g. `/new`) |
| `PREAMBLE` | `0` | forward OpenCode's system prompt as a prefix |
| `GATEWAY_TOKEN` | *(empty)* | require `Authorization: Bearer <token>` |
| `MIN_SEND_GAP_MS` | `1200` | minimum gap between sends |
| `MAX_PROMPT_PARTS` | `4` | a prompt longer than `MAX_PROMPT_CHARS` is sent in up to this many parts ("Part i of n, just reply OK"; only the reply to the last part is returned). `1` turns it off (truncate). Over the cap, it is truncated and a warning is logged |
| `PART_GAP_MS` | `3000` | minimum gap between the parts of one prompt |
| `PART_ACK_S` | `20` | how long to wait for the bot's short OK after each part |
| `DEDUPE_S` | `60` | reuse a reply for an identical prompt |
| `MAX_FLOOD_WAIT_S` | `90` | sleep-and-retry limit for Telegram flood waits |
| `TOOLS_MODE` | `off` | `auto` enables the command/tool loop |
| `TOOLS_ALLOWLIST` | `bash,shell,read,write,edit,glob,grep,list` | tools offered in `auto` |
| `CAPTURE_REQUESTS` | `0` | dump the last request next to the session (debug) |
| `GATEWAY_PORT` | `8788` | host port published by Compose |

## Helper commands

macOS / Linux:

```bash
./docker.sh build|login|up|down|logs|status|test|api
```

Windows:

```powershell
.\docker.ps1 build|login|up|down|logs|status|test|api
```

Change the host port if 8788 is taken:

```bash
GATEWAY_PORT=8789 ./docker.sh up      # then use :8789 in baseURL
```

Optional macOS login item (no Docker):

```bash
./install-service.sh
```

## Project layout

```
instnict_gateway/
  server.py     OpenAI endpoints, SSE, tool-call responses
  telegram.py   Telethon session, send/dedupe/flood handling, history
  assembler.py  multi-message reply assembly
  tools.py      command protocol, parsing, tool translation
  redact.py     credential redaction
  login.py      OTP/2FA login
  config.py     environment config
tests/          59 tests (unittest)
scripts/        check-secrets.sh (pre-commit guard)
Dockerfile, docker-compose.yml, docker.sh, docker.ps1
install.sh, install.ps1, run.sh, install-service.sh
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Cannot connect to the Docker daemon` | Start Docker Desktop / `sudo systemctl start docker` |
| `port is already allocated` | Stop the other gateway or `GATEWAY_PORT=8789 ./docker.sh up` |
| `database is locked` | Two gateways share one session: `docker compose down` (and stop the launchd service) |
| Bot never replies | `curl localhost:8788/debug/chat?limit=5`; wait, or the account is flood-limited |
| Reply looks unrelated | Someone messaged the bot during the request; retry without touching the chat |
| `Compaction summary did not match…` | Keep the `agent.title`/`agent.summary` overrides in the OpenCode config |
| Model missing in picker | `opencode models \| grep instnict` — it is `instnict/instnict` |
| Login code rejected | Request a fresh code; codes are single-use and expire quickly |

## Security & privacy

- `state/instnict.session` and `.env` grant **full access to the Telegram
  account**. They are `chmod 600`, git-ignored, and never copied into the repo.
- The API binds to `127.0.0.1` only; inside Docker it listens on `0.0.0.0` but
  Compose publishes it to loopback. Add `GATEWAY_TOKEN` for defense in depth.
- Replies, errors, and history are redacted (`Bearer`, `KEY=value`, JWTs, AWS/
  GitHub/Slack/Google keys, env secrets).
- `scripts/check-secrets.sh` runs as a pre-commit hook
  (`git config core.hooksPath .githooks`).
- Prefer a **spare account**; avoid automating your primary account at volume.

## Limitations

- Instinct is a **chatbot**: it ignores system prompts/AGENTS.md and media.
  Writes and edits happen through shell commands, not the `write`/`edit` tools.
- One shared Telegram thread per account — parallel OpenCode sessions share
  context, and chatting manually during a request can pollute the reply.
- Latency follows the bot (≈5–30 s, longer for complex asks).

## Development

```bash
uv sync
PYTHONPATH=$PWD uv run python -m unittest discover -s tests -v
./scripts/check-secrets.sh
```

CI runs the same suite on every push (`.github/workflows/tests.yml`).
