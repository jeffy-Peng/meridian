$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$DataDir = Join-Path $ProjectRoot "data\we-mp-rss"
$EnvFile = Join-Path $ProjectRoot "data\wechat-rss.env.ps1"
if (Test-Path $EnvFile) {
  . $EnvFile
}

$Username = $env:WECHAT_WERSS_USERNAME
$Password = $env:WECHAT_WERSS_PASSWORD
$Image = $env:WECHAT_WERSS_IMAGE
if (-not $Username -or -not $Password) {
  throw "Set WECHAT_WERSS_USERNAME and WECHAT_WERSS_PASSWORD in data\wechat-rss.env.ps1."
}
if (-not $Image -or $Image -notmatch '@sha256:[a-fA-F0-9]{64}$') {
  throw "Set WECHAT_WERSS_IMAGE to an immutable image digest (name@sha256:...)."
}
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null

docker ps *> $null
if ($LASTEXITCODE -ne 0) {
  throw "Docker daemon is not running. Start Docker Desktop first, then rerun this script."
}

$existing = docker ps -a --filter "name=we-mp-rss" --format "{{.Names}}"
if ($existing -contains "we-mp-rss") {
  docker start we-mp-rss | Out-Null
} else {
  docker run -d `
    --name we-mp-rss `
    --restart unless-stopped `
    -p 127.0.0.1:8001:8001 `
    -e DB=sqlite:////app/data/db.db `
    -e "USERNAME=$Username" `
    -e "PASSWORD=$Password" `
    -e MODEL=web `
    -e GATHER.CONTENT=True `
    -e RSS_LOCAL=True `
    -v "${DataDir}:/app/data" `
    $Image | Out-Null
}

Write-Host "WeRSS is starting at http://127.0.0.1:8001"
Write-Host "Credentials are loaded from the local environment file and are not printed."
Write-Host "After adding accounts and creating AK/SK, configure WECHAT_ACCOUNT_FEED_ENDPOINT or WECHAT_RSS_URL_TEMPLATE for Meridian."
