# Copy this file to data/wechat-rss.env.ps1 and edit values.
# scripts/run-pipeline.ps1 loads data/wechat-rss.env.ps1 before every refresh.

# Local WeRSS service. Use a unique password and pin the container by digest.
# $env:WECHAT_WERSS_BASE_URL = "http://127.0.0.1:8001"
# $env:WECHAT_WERSS_USERNAME = "replace-me"
# $env:WECHAT_WERSS_PASSWORD = "replace-with-a-long-random-password"
# $env:WECHAT_WERSS_IMAGE = "ghcr.io/rachelos/we-mp-rss@sha256:replace-with-64-hex-characters"

# Option A: Generic RSS/JSON feed template.
# Supported placeholders:
# - {account}: URL-encoded account name
# - {account_raw}: raw account name
# - {feed_id}: URL-encoded feed_id if configured, otherwise account
# - {feed_id_raw}: raw feed_id if configured, otherwise account
# $env:WECHAT_RSS_URL_TEMPLATE = "http://127.0.0.1:8001/rss/{account}.xml"
# $env:WECHAT_RSS_TOKEN = ""

# Option B: A proxy endpoint that returns JSON articles.
# BigTech Radar POSTs:
# { provider, account, biz, days, count }
# $env:WECHAT_ACCOUNT_FEED_ENDPOINT = "http://127.0.0.1:8001/your-proxy/articles"
# $env:WECHAT_ACCOUNT_FEED_TOKEN = ""

# Option C: Provider-specific proxy endpoint.
# $env:NEWRANK_WECHAT_ENDPOINT = "https://your-newrank-proxy.example.com/articles"
# $env:NEWRANK_WECHAT_TOKEN = ""
