$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$VercelTeam = "team_cHvbtZGCzleYVyNa8eiR1ooL"
$VercelProject = "bigtech-radar"

Push-Location $ProjectRoot
try {
  $tokenArgs = @()
  if (-not $env:VERCEL_TOKEN) {
    Write-Warning "VERCEL_TOKEN is not set. Vercel CLI must already be logged in, otherwise deploy may wait for authentication."
  }

  if (-not (Test-Path (Join-Path $ProjectRoot ".vercel\project.json"))) {
    vercel.cmd link --yes --team $VercelTeam --project $VercelProject @tokenArgs
  }

  Write-Host "[radar] Deploying without secrets on the command line. Configure production secrets with 'vercel env add'."
  vercel.cmd deploy --prod --yes --archive=tgz --scope $VercelTeam @tokenArgs
}
finally {
  Pop-Location
}
