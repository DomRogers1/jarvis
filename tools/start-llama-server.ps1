<#
  Serve one local model on http://127.0.0.1:8765/v1 (OpenAI-compatible) for external
  tools (OpenCode + REA, Shannon). Uses exactly the same engine, flags and per-model
  settings as the LocalAI app. Close the window or press Ctrl+C to stop.
  Don't run it while the LocalAI app has a model loaded (16 GB VRAM fits one model).

  Usage:  .\start-llama-server.ps1 -Model devstral        (substring of the .gguf name)
          .\start-llama-server.ps1 -Model qwen4 -Ctx 65536
#>
param(
  [Parameter(Mandatory)] [string] $Model,
  [int] $Port = 8765,
  [int] $Ctx = 0,
  [string] $Alias = 'local'
)
$ErrorActionPreference = 'Stop'
$json = & C:\LocalAI\.venv\Scripts\python.exe -I C:\LocalAI\tools\server_args.py $Model $Port $Ctx $Alias
if ($LASTEXITCODE -ne 0) { throw "Could not prepare server arguments: $json" }
$cfg = $json | ConvertFrom-Json
$exe = $cfg.args[0]
$rest = @($cfg.args | Select-Object -Skip 1)
Write-Host "Serving $($cfg.model) as model '$Alias' on http://127.0.0.1:$Port/v1  (ctx $($cfg.ctx))" -ForegroundColor Magenta
$env:LLAMA_OFFLINE = '1'
Push-Location (Split-Path $exe)
try { & $exe @rest } finally { Pop-Location }
