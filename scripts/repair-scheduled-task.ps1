param(
  [string]$TaskName = "Meridian Hourly Refresh",
  [string]$LegacyTaskName = "BigTech Radar 5h Refresh"
)

$ErrorActionPreference = "Stop"

$RefreshScript = (Resolve-Path (Join-Path $PSScriptRoot "scheduled-refresh.ps1")).Path
$Task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if (-not $Task) {
  $Task = Get-ScheduledTask -TaskName $LegacyTaskName -ErrorAction Stop
}
$Action = New-ScheduledTaskAction `
  -Execute "powershell.exe" `
  -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$RefreshScript`""
$Now = Get-Date
$FirstRun = $Now.Date.AddHours($Now.Hour + 1).AddMinutes(4)
$Trigger = New-ScheduledTaskTrigger `
  -Once `
  -At $FirstRun `
  -RepetitionInterval (New-TimeSpan -Hours 1) `
  -RepetitionDuration (New-TimeSpan -Days 3650)

Register-ScheduledTask `
  -TaskName $TaskName `
  -Action $Action `
  -Trigger $Trigger `
  -Settings $Task.Settings `
  -Principal $Task.Principal `
  -Force | Out-Null

if ($LegacyTaskName -ne $TaskName -and (Get-ScheduledTask -TaskName $LegacyTaskName -ErrorAction SilentlyContinue)) {
  Unregister-ScheduledTask -TaskName $LegacyTaskName -Confirm:$false
}

$Updated = Get-ScheduledTask -TaskName $TaskName
$Arguments = [string]$Updated.Actions.Arguments
if ($Arguments -notlike "*$RefreshScript*") {
  throw "Scheduled task action was not updated to $RefreshScript"
}
$Interval = [string]$Updated.Triggers[0].Repetition.Interval
if ($Interval -ne "PT1H") {
  throw "Scheduled task interval is $Interval instead of PT1H"
}

Write-Host "[radar] Hourly scheduled task configured: $TaskName"
Write-Host "[radar] Action: $($Updated.Actions.Execute) $Arguments"
Write-Host "[radar] First run: $FirstRun"
