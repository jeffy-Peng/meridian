param(
  [string]$Server = 'ubuntu@43.161.252.207',
  [string]$IdentityFile = "$env:USERPROFILE/.ssh/meridian-tencent-cloud-ed25519-v2",
  [string]$KnownHostsFile = "$env:USERPROFILE/.ssh/known_hosts_meridian_trial_20261011"
)
$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $ProjectRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $Python)) { throw 'Create the project virtualenv and install requirements first.' }
if ($Server -notmatch '^[a-zA-Z0-9_.-]+@[a-zA-Z0-9.-]+$') { throw 'Invalid SSH destination.' }
$stageJson = & $Python (Join-Path $PSScriptRoot 'cloud/package_release.py') stage
if ($LASTEXITCODE -ne 0) { throw 'Source snapshot failed.' }
$stage = $stageJson | ConvertFrom-Json
$StageRoot = $stage.stage

Push-Location $StageRoot
try {
  # Validate this exact snapshot. No refresh, credentials loading or DB upload.
  $env:MERIDIAN_VALIDATION_PYTHON = $Python
  try { & (Join-Path $StageRoot 'scripts/security-check.ps1') }
  finally { Remove-Item Env:MERIDIAN_VALIDATION_PYTHON -ErrorAction SilentlyContinue }
  if ($LASTEXITCODE -ne 0) { throw 'Local release checks failed.' }
  git -C $ProjectRoot diff --check
  if ($LASTEXITCODE -ne 0) { throw 'Working-tree whitespace check failed.' }
  @{passed=$true; checked_at=(Get-Date).ToString('o'); checks=@('unittest','py_compile','node syntax','pip-audit','bandit','git diff --check')} |
    ConvertTo-Json | Set-Content -LiteralPath (Join-Path $StageRoot 'validation.json') -Encoding utf8
}
finally { Pop-Location }

$packageJson = & $Python (Join-Path $PSScriptRoot 'cloud/package_release.py') pack $StageRoot
if ($LASTEXITCODE -ne 0) { throw 'Validated release packaging failed.' }
$package = $packageJson | ConvertFrom-Json
$sshOptions = @('-i',$IdentityFile,'-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=yes','-o',"UserKnownHostsFile=$KnownHostsFile")
& scp @sshOptions $package.archive "${Server}:/home/ubuntu/meridian-upload/$($package.release_id).tar.gz"
if ($LASTEXITCODE -ne 0) { throw 'Release transfer failed.' }
& scp @sshOptions (Join-Path $StageRoot 'deploy/cloud/publish-release.sh') "${Server}:/home/ubuntu/meridian-upload/publish-release.sh"
if ($LASTEXITCODE -ne 0) { throw 'Publisher transfer failed.' }
& ssh @sshOptions $Server "sudo sh /home/ubuntu/meridian-upload/publish-release.sh $($package.release_id) $($package.sha256)"
if ($LASTEXITCODE -ne 0) { throw 'Cloud publication failed; inspect rollback output.' }
$ready = Invoke-RestMethod -Uri 'https://meridian.jeffy.cc/health/ready' -TimeoutSec 30
if ($ready.status -ne 'ok') { throw 'Public readiness check failed.' }
$package | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $StageRoot 'published.json') -Encoding utf8
Write-Host "[cloud] Published $($package.release_id): https://meridian.jeffy.cc/"
