# Instinct OpenAI gateway — installer for Windows (Docker Desktop).
# Installs/starts Docker if needed, asks for Telegram credentials, logs in, and
# starts the gateway on http://127.0.0.1:8788/v1
# Run with: powershell -ExecutionPolicy Bypass -File .\install.ps1
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

function Say($m) { Write-Host "`n$m" -ForegroundColor Cyan }
function Ok($m) { Write-Host "OK $m" -ForegroundColor Green }
function Die($m) { Write-Host "ERROR $m" -ForegroundColor Red; exit 1 }

Say "Instinct gateway installer - Windows"

# --- Docker ---------------------------------------------------------------
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        $a = Read-Host "Docker Desktop is not installed. Install it with winget now? [y/N]"
        if ($a -match '^[Yy]') {
            winget install -e --id Docker.DockerDesktop --accept-source-agreements --accept-package-agreements
            Say "Docker Desktop installed. Sign out/in or reboot if the daemon does not start, then re-run."
        } else {
            Die "Install Docker Desktop: https://www.docker.com/products/docker-desktop/"
        }
    } else {
        Die "Install Docker Desktop: https://www.docker.com/products/docker-desktop/"
    }
}

docker info *> $null
if ($LASTEXITCODE -ne 0) {
    $exe = "C:\Program Files\Docker\Docker\Docker Desktop.exe"
    if (Test-Path $exe) {
        Say "Starting Docker Desktop..."
        Start-Process $exe
    }
    Say "Waiting for the Docker daemon..."
    for ($i = 0; $i -lt 60; $i++) {
        docker info *> $null
        if ($LASTEXITCODE -eq 0) { break }
        Start-Sleep 2
    }
    docker info *> $null
    if ($LASTEXITCODE -ne 0) { Die "Docker daemon is not running. Start Docker Desktop and re-run." }
}
Ok "Docker is running"

docker compose version *> $null
if ($LASTEXITCODE -ne 0) { Die "Docker Compose v2 is required (it ships with Docker Desktop)." }

# --- Credentials ----------------------------------------------------------
if (Test-Path .env) {
    Ok "Using existing .env"
} else {
    Say "Telegram API credentials"
    Write-Host "Get them at https://my.telegram.org -> API development tools"
    $id = Read-Host "API ID"
    $hash = Read-Host "API HASH"
    $phone = Read-Host "Phone (with country code, e.g. +201234567890)"
    $bot = Read-Host "Bot username [@instinct_telegram_bot]"
    if ([string]::IsNullOrWhiteSpace($bot)) { $bot = "@instinct_telegram_bot" }
    if ([string]::IsNullOrWhiteSpace($id)) { Die "API ID is required" }
    if ([string]::IsNullOrWhiteSpace($hash)) { Die "API HASH is required" }
    if ([string]::IsNullOrWhiteSpace($phone)) { Die "Phone is required" }

    $content = @"
TG_API_ID=$id
TG_API_HASH=$hash
TG_PHONE=$phone
TG_BOT=$bot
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
"@ -replace "`r`n", "`n"
    [IO.File]::WriteAllText((Join-Path $PWD ".env"), $content + "`n", (New-Object Text.UTF8Encoding($false)))
    Ok ".env written"
}

New-Item -ItemType Directory -Force -Path state | Out-Null

# --- Build, login, start --------------------------------------------------
Say "Building the image (first run takes a minute)..."
docker compose build

Say "Telegram login (one time - enter the code when asked)"
docker compose run --rm gateway python -m instnict_gateway.login

Say "Starting the gateway..."
docker compose up -d

$port = if ($env:GATEWAY_PORT) { $env:GATEWAY_PORT } else { "8788" }
Say "Waiting for the API..."
$ready = $false
for ($i = 0; $i -lt 30; $i++) {
    try {
        Invoke-RestMethod -Uri "http://127.0.0.1:$port/health" -TimeoutSec 2 | Out-Null
        $ready = $true
        break
    } catch { Start-Sleep 1 }
}
if (-not $ready) { Die "Gateway did not start. Run: docker compose logs" }

Ok "Gateway is live at http://127.0.0.1:$port/v1"

Write-Host @"

Add this to %USERPROFILE%\.config\opencode\opencode.json (inside "provider"):

  "instnict": {
    "npm": "@ai-sdk/openai-compatible",
    "name": "Instinct (Telegram)",
    "options": { "baseURL": "http://127.0.0.1:$port/v1", "apiKey": "local", "timeout": 190000 },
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
  docker compose logs -f     follow logs
  .\docker.ps1 test          live completion check
  docker compose down        stop the gateway

"@
