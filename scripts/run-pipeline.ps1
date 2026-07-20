$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$PythonExe = if (Test-Path $VenvPython) { $VenvPython } else { (Get-Command python -ErrorAction Stop).Source }
$EnvFile = Join-Path $ProjectRoot "data\wechat-rss.env.ps1"
$LlmEnvFile = Join-Path $ProjectRoot "data\llm.env.ps1"
Push-Location $ProjectRoot
try {
  if (Test-Path $EnvFile) {
    . $EnvFile
  }

  if (Test-Path $LlmEnvFile) {
    . $LlmEnvFile
  }

  if ($env:WECHAT_WERSS_BASE_URL) {
    Write-Host "[radar] Ensuring local WeRSS service..."
    powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "ensure-werss-local.ps1")
  }

  if (-not $env:BIGTECH_LLM_API_KEY) {
    throw "BIGTECH_LLM_API_KEY is not configured. Copy data/llm.env.example.ps1 to data/llm.env.ps1 and add the DeepSeek key."
  }
  $env:BIGTECH_LLM_API_STYLE = "openai"
  $env:BIGTECH_LLM_BASE_URL = "https://api.deepseek.com"
  $env:BIGTECH_LLM_MODEL = "deepseek-v4-flash"

  Write-Host "[radar] Initializing and refreshing sources..."
  & $PythonExe .\app.py --refresh
  if ($LASTEXITCODE -ne 0) {
    throw "Source refresh failed with exit code $LASTEXITCODE"
  }

  Write-Host "[radar] Compressing pending events with DeepSeek V4 Flash..."
  & $PythonExe .\app.py --enrich --enrich-limit 30 --enrich-workers 4
  if ($LASTEXITCODE -ne 0) {
    throw "LLM enrichment failed with exit code $LASTEXITCODE"
  }

  if (-not (Test-Path (Join-Path $ProjectRoot "radar.db"))) {
    throw "radar.db was not created."
  }

  Write-Host "[radar] Deploying latest database snapshot to Vercel..."
  & (Join-Path $PSScriptRoot "deploy-vercel.ps1")
  if ($LASTEXITCODE -ne 0) {
    throw "Vercel deploy failed with exit code $LASTEXITCODE"
  }
}
finally {
  Pop-Location
}
