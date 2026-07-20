$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$LogDir = Join-Path $ProjectRoot "logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

$Stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$LogFile = Join-Path $LogDir "refresh-$Stamp.log"
$HealthFile = Join-Path $LogDir "refresh-health.json"
$Health = [ordered]@{
  status = "running"
  started_at = (Get-Date).ToString("o")
  finished_at = $null
  log_file = $LogFile
  error = $null
}

Start-Transcript -Path $LogFile -Force | Out-Null
try {
  Write-Host "[radar] Scheduled refresh started at $(Get-Date -Format o)"
  & (Join-Path $PSScriptRoot "run-pipeline.ps1")
  Write-Host "[radar] Scheduled refresh completed at $(Get-Date -Format o)"
  $Health.status = "ok"
}
catch {
  $Health.status = "error"
  $Health.error = $_.Exception.Message
  Write-Error $_
  throw
}
finally {
  $Health.finished_at = (Get-Date).ToString("o")
  $HealthTemp = "$HealthFile.tmp"
  $Health | ConvertTo-Json | Set-Content -Path $HealthTemp -Encoding UTF8
  Move-Item -Path $HealthTemp -Destination $HealthFile -Force
  Stop-Transcript | Out-Null
}
