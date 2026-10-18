param(
  [ValidateRange(1, 1000)][int]$Limit = 10,
  [ValidateRange(1, 500)][int]$MaxCalls = 30,
  [ValidateRange(0, 2147483647)][int]$LegacyEventId = 0,
  [bool]$FetchArticles = $true
)
$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
Push-Location $ProjectRoot
try {
  $LlmEnvFile = Join-Path $ProjectRoot "data\llm.env.ps1"
  if (Test-Path $LlmEnvFile) { . $LlmEnvFile }
  $ImportArgs = @("-m", "intelligence", "import", "--limit", "$Limit")
  if ($LegacyEventId -gt 0) { $ImportArgs += @("--legacy-event-id", "$LegacyEventId") }
  if ($FetchArticles) { $ImportArgs += "--fetch-articles" }
  & $PythonExe @ImportArgs
  if ($LASTEXITCODE -ne 0) { throw "Shadow import failed." }
  & $PythonExe -m intelligence work --limit ($Limit * 3) --max-calls $MaxCalls
  if ($LASTEXITCODE -ne 0) { throw "Some shadow jobs failed; inspect with python -m intelligence status." }
  & $PythonExe -m intelligence status
  if ($LASTEXITCODE -ne 0) { throw "Shadow status failed." }
}
finally { Pop-Location }
