param([Parameter(Position = 0)][string]$Command = "help")
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot
$port = if ($env:GATEWAY_PORT) { $env:GATEWAY_PORT } else { "8788" }
$base = "http://127.0.0.1:$port"

switch ($Command) {
    "build" { docker compose build }
    "login" { docker compose run --rm gateway python -m instnict_gateway.login }
    "up" {
        docker compose up -d
        for ($i = 0; $i -lt 30; $i++) {
            try { Invoke-RestMethod "$base/health" -TimeoutSec 2 | Out-Null; Write-Host "Gateway ready at $base/v1"; break }
            catch { Start-Sleep 1 }
        }
    }
    "down" { docker compose down }
    "logs" { docker compose logs -f --tail 100 }
    "status" { Invoke-RestMethod "$base/health" | ConvertTo-Json }
    "api" { Write-Host "baseURL: $base/v1"; Write-Host "model:   instnict" }
    "test" {
        $body = @{ model = "instnict"; messages = @(@{ role = "user"; content = "Reply with the single word: READY" }) } | ConvertTo-Json -Depth 5
        $reply = Invoke-RestMethod "$base/v1/chat/completions" -Method Post -ContentType "application/json" -Body $body -TimeoutSec 120
        $reply.choices[0].message.content
    }
    default {
        Write-Host @"
Usage: .\docker.ps1 <command>

  build    build the image
  login    one-time Telegram login (interactive OTP)
  up       start the gateway
  down     stop it
  logs     follow logs
  status   health + counters
  test     one chat completion
  api      print baseURL/model
"@
    }
}
