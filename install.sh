#!/usr/bin/env bash
# Instinct OpenAI gateway — installer for macOS and Linux.
# Installs/starts Docker if needed, asks for Telegram credentials, logs in, and
# starts the gateway on http://127.0.0.1:8788/v1
set -euo pipefail
cd "$(dirname "$0")"

BOLD=$'\033[1m'
RED=$'\033[31m'
GREEN=$'\033[32m'
OFF=$'\033[0m'
say() { printf '\n%s%s%s\n' "$BOLD" "$*" "$OFF"; }
ok() { printf '%s✔ %s%s\n' "$GREEN" "$*" "$OFF"; }
die() { printf '%s✖ %s%s\n' "$RED" "$*" "$OFF" >&2; exit 1; }

OS="$(uname -s)"
say "Instinct gateway installer — $OS"

# --- Docker ---------------------------------------------------------------
if ! command -v docker >/dev/null 2>&1; then
  say "Docker is required."
  if [ "$OS" = "Darwin" ]; then
    if command -v brew >/dev/null 2>&1; then
      read -r -p "Install Docker Desktop with Homebrew now? [y/N] " answer
      if [[ "$answer" =~ ^[Yy]$ ]]; then
        brew install --cask docker
        open -a Docker >/dev/null 2>&1 || true
      else
        die "Install Docker Desktop: https://www.docker.com/products/docker-desktop/"
      fi
    else
      die "Install Docker Desktop: https://www.docker.com/products/docker-desktop/"
    fi
  else
    read -r -p "Install Docker Engine via get.docker.com (needs sudo)? [y/N] " answer
    if [[ "$answer" =~ ^[Yy]$ ]]; then
      curl -fsSL https://get.docker.com | sudo sh
      sudo usermod -aG docker "$USER" 2>/dev/null || true
      ok "Docker installed. If 'docker ps' asks for permission, log out/in or run: newgrp docker"
    else
      die "Install Docker: https://docs.docker.com/engine/install/"
    fi
  fi
fi

if ! docker info >/dev/null 2>&1; then
  if [ "$OS" = "Darwin" ]; then
    say "Starting Docker Desktop…"
    open -a Docker >/dev/null 2>&1 || true
  fi
  say "Waiting for the Docker daemon…"
  for _ in $(seq 1 60); do
    docker info >/dev/null 2>&1 && break
    sleep 2
  done
  docker info >/dev/null 2>&1 || die "Docker daemon is not running. Start Docker and re-run this script."
fi
ok "Docker is running"

docker compose version >/dev/null 2>&1 || die "Docker Compose v2 is required (it ships with Docker Desktop)."

# --- Credentials ----------------------------------------------------------
if [ -f .env ]; then
  ok "Using existing .env"
else
  say "Telegram API credentials"
  printf 'Get them at https://my.telegram.org → API development tools\n'
  read -r -p "API ID: " TG_API_ID
  read -r -p "API HASH: " TG_API_HASH
  read -r -p "Phone (with country code, e.g. +201234567890): " TG_PHONE
  read -r -p "Bot username [@instinct_telegram_bot]: " TG_BOT
  TG_BOT=${TG_BOT:-@instinct_telegram_bot}
  [ -n "$TG_API_ID" ] || die "API ID is required"
  [ -n "$TG_API_HASH" ] || die "API HASH is required"
  [ -n "$TG_PHONE" ] || die "Phone is required"

  cat > .env <<EOF
TG_API_ID=$TG_API_ID
TG_API_HASH=$TG_API_HASH
TG_PHONE=$TG_PHONE
TG_BOT=$TG_BOT
TG_SESSION=./instnict.session
PORT=8788
HOST=127.0.0.1
IDLE_MS=1500
MAX_WAIT_S=180
RESET_COMMAND=
PREAMBLE=0
GATEWAY_TOKEN=
MIN_SEND_GAP_MS=1200
DEDUPE_S=60
MAX_FLOOD_WAIT_S=90
TOOLS_MODE=auto
TOOLS_ALLOWLIST=bash,read,write,edit,glob,grep,list
CAPTURE_REQUESTS=0
EOF
  chmod 600 .env
  ok ".env written (chmod 600)"
fi

mkdir -p state && chmod 700 state

# --- Build, login, start --------------------------------------------------
say "Building the image (first run takes a minute)…"
docker compose build

say "Telegram login (one time — enter the code when asked)"
docker compose run --rm gateway python -m instnict_gateway.login

say "Starting the gateway…"
docker compose up -d

PORT="${GATEWAY_PORT:-8788}"
say "Waiting for the API…"
for _ in $(seq 1 30); do
  curl -fsS -m 2 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1 && break
  sleep 1
done
curl -fsS -m 3 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1 || die "Gateway did not start. Run: docker compose logs"

ok "Gateway is live at http://127.0.0.1:$PORT/v1"

cat <<EOF

${BOLD}Add this to ~/.config/opencode/opencode.json (inside "provider"):${OFF}

  "instnict": {
    "npm": "@ai-sdk/openai-compatible",
    "name": "Instinct (Telegram)",
    "options": { "baseURL": "http://127.0.0.1:$PORT/v1", "apiKey": "local", "timeout": 190000 },
    "models": {
      "instnict": {
        "name": "Instinct",
        "limit": { "context": 200000, "output": 8192 },
        "capabilities": { "tools": true, "input": ["text"], "output": ["text"] }
      }
    }
  }

Then run:  opencode run -m instnict/instnict "hello"

Useful commands:
  ./docker.sh logs      follow logs
  ./docker.sh test      live completion check
  ./docker.sh down      stop the gateway

EOF
