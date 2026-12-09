#!/bin/zsh
cd "$(dirname "$0")"
export PYTHONPATH="$PWD"
# Prefer the project venv once `uv sync` has installed everything; otherwise
# fall back to the local Telethon/uvicorn install used during development.
if [[ -x .venv/bin/python ]] && .venv/bin/python -c "import telethon, uvicorn, starlette, dotenv" 2>/dev/null; then
  PY=.venv/bin/python
else
  PY="$HOME/telegram-recon-mcp/.venv/bin/python"
fi

if [[ "${1:-}" == "login" ]]; then
  exec "$PY" -m instnict_gateway.login
fi
exec "$PY" -m instnict_gateway "$@"
