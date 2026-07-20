$ErrorActionPreference = "Stop"

$WeRssRoot = if ($env:WECHAT_WERSS_ROOT) { $env:WECHAT_WERSS_ROOT } else { Join-Path $HOME "Documents\we-mp-rss" }
$Python = Join-Path $WeRssRoot ".venv\Scripts\python.exe"
$LogDir = Join-Path $WeRssRoot "logs"
$OutLog = Join-Path $LogDir "server.out.log"
$ErrLog = Join-Path $LogDir "server.err.log"

if (-not (Test-Path $Python)) {
  throw "WeRSS virtualenv not found: $Python"
}

try {
  $res = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:8001/api/v1/wx/sys/base_info" -TimeoutSec 5
  if ($res.StatusCode -eq 200) {
    Write-Host "[werss] already running at http://127.0.0.1:8001"
    exit 0
  }
} catch {
  # Start below.
}

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

Get-CimInstance Win32_Process -Filter "name='python.exe'" |
  Where-Object { $_.CommandLine -like "*we-mp-rss*main.py*" } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }

Start-Process `
  -FilePath $Python `
  -ArgumentList @("main.py", "-job", "True", "-init", "True") `
  -WorkingDirectory $WeRssRoot `
  -RedirectStandardOutput $OutLog `
  -RedirectStandardError $ErrLog `
  -WindowStyle Hidden

$deadline = (Get-Date).AddSeconds(45)
do {
  Start-Sleep -Seconds 3
  try {
    $res = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:8001/api/v1/wx/sys/base_info" -TimeoutSec 5
    if ($res.StatusCode -eq 200) {
      Write-Host "[werss] started at http://127.0.0.1:8001"
      exit 0
    }
  } catch {
    # Keep waiting.
  }
} while ((Get-Date) -lt $deadline)

throw "WeRSS did not become ready. Check $OutLog and $ErrLog"
