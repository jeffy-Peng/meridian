$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$VercelTeam = "team_cHvbtZGCzleYVyNa8eiR1ooL"
$VercelProject = "bigtech-radar"
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$Python = if (Test-Path $VenvPython) { $VenvPython } else { "python" }

Push-Location $ProjectRoot
try {
  $tokenArgs = @()
  if (-not $env:VERCEL_TOKEN) {
    Write-Warning "VERCEL_TOKEN is not set. Vercel CLI must already be logged in, otherwise deploy may wait for authentication."
  }

  if (-not (Test-Path (Join-Path $ProjectRoot ".vercel\project.json"))) {
    vercel.cmd link --yes --team $VercelTeam --project $VercelProject @tokenArgs
  }

  & $Python (Join-Path $PSScriptRoot "build-bootstrap.py")
  if ($LASTEXITCODE -ne 0) { throw "Bootstrap generation failed." }

  Write-Host "[radar] Deploying without secrets on the command line. Configure production secrets with 'vercel env add'."
  vercel.cmd deploy --prod --yes --archive=tgz --scope $VercelTeam @tokenArgs
}
finally {
  Pop-Location
}
