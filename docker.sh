#!/bin/zsh
# Docker helper for the Instinct gateway.
#   ./docker.sh build    build the image
#   ./docker.sh login    one-time Telegram login (interactive OTP)
#   ./docker.sh up       start the gateway in the background
#   ./docker.sh down     stop it
#   ./docker.sh logs     follow logs
#   ./docker.sh status   health + counters
#   ./docker.sh test     one chat completion through the API
set -euo pipefail
cd "$(dirname "$0")"

PORT="${GATEWAY_PORT:-8788}"
BASE="http://127.0.0.1:${PORT}"

ensure_env() {
  if [[ ! -f .env ]]; then
    cp .env.example .env
    chmod 600 .env
    echo "Created .env from .env.example — fill in TG_API_ID, TG_API_HASH, TG_PHONE."
    exit 1
  fi
}

case "${1:-help}" in
  build)
    docker compose build
    ;;
  login)
    ensure_env
    mkdir -p state && chmod 700 state
    docker compose run --rm gateway python -m instnict_gateway.login
    ;;
  up)
    ensure_env
    mkdir -p state && chmod 700 state
    docker compose up -d
    for _ in {1..20}; do
      sleep 1
      if curl -fsS -m 2 "$BASE/health" >/dev/null 2>&1; then
        echo "Gateway ready at $BASE/v1"
        curl -sS -m 3 "$BASE/health"; echo
        exit 0
      fi
    done
    echo "Gateway did not become healthy; run: ./docker.sh logs"
    exit 1
    ;;
  down)
    docker compose down
    ;;
  logs)
    docker compose logs -f --tail 100
    ;;
  status)
    curl -sS -m 5 "$BASE/health" | python3 -m json.tool
    ;;
  test)
    curl -sS -m 120 "$BASE/v1/chat/completions" \
      -H 'Content-Type: application/json' \
      -d '{"model":"instnict","messages":[{"role":"user","content":"Reply with the single word: READY"}]}' \
      | python3 -c "import json,sys; d=json.load(sys.stdin); c=d.get('choices'); print(c[0]['message']['content'] if c else d)"
    ;;
  api)
    echo "baseURL: $BASE/v1"
    echo "model:   instnict"
    ;;
  *)
    sed -n '2,12p' "$0"
    ;;
esac
