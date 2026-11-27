"""WeChat official-account ingestion adapters (WeRSS, provider API, RSS/JSON, local JSONL, Sogou)."""
from __future__ import annotations

import datetime as dt
import html
import json
import os
import re
import sys
import time
import urllib.parse
from typing import Any

import requests

from meridian.domain import OFFICIAL_WECHAT_ROLES, WECHAT_ARTICLE_DIR
from meridian.feeds import parse_source_items
from meridian.text import compact_text, iso_now, parse_compact_source_url, parse_date, slug_text, stable_hash, strip_tags


WECHAT_ACCOUNT_FETCH_CACHE: dict[str, tuple[list[dict[str, str]], str]] = {}
WECHAT_WERSS_CAPABILITY_CACHE: dict[str, Any] = {"checked_at": 0.0, "data": None}


class WechatAccountNotFoundError(RuntimeError):
    pass


def is_wechat_article_url(url: str) -> bool:
    parsed = urllib.parse.urlparse(url or "")
    return parsed.netloc.lower() == "mp.weixin.qq.com" and (
        parsed.path.rstrip("/") == "/s" or parsed.path.startswith("/s/")
    )


def parse_provider_time(value: Any) -> str:
    if value is None or value == "":
        return iso_now()
    if isinstance(value, (int, float)):
        timestamp = int(value)
        if timestamp > 10_000_000_000:
            timestamp = timestamp // 1000
        return dt.datetime.fromtimestamp(timestamp, tz=dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    text = str(value).strip()
    if re.fullmatch(r"\d{9,13}", text):
        return parse_provider_time(int(text))
    return parse_date(text)


def wechat_account_authenticity_score(article: dict[str, Any], source_info: dict[str, str]) -> int:
    score = 0
    if is_wechat_article_url(str(article.get("url", ""))):
        score += 30
    account_name = str(article.get("account_name") or article.get("source_name") or "")
    configured_account = source_info.get("account", "")
    if account_name and configured_account and compact_text(account_name, 80) == compact_text(configured_account, 80):
        score += 15
    if source_info.get("biz") or "__biz=" in str(article.get("url", "")):
        score += 10
    role = source_info.get("role", "")
    if role in OFFICIAL_WECHAT_ROLES:
        score += 25
    elif role in {"top_media", "industry_data", "specialist_media"}:
        score += 15
    if source_info.get("verified", "0") in {"1", "true", "yes"}:
        score += 15
    if source_info.get("provider", source_info.get("id", "")):
        score += 5
    if article.get("published_at") or article.get("publish_time") or article.get("update_time"):
        score += 5
    return min(100, score)


def normalize_wechat_article(raw: dict[str, Any], source_info: dict[str, str]) -> dict[str, str] | None:
    url = str(raw.get("url") or raw.get("article_url") or raw.get("content_url") or raw.get("link") or "").strip()
    if not is_wechat_article_url(url):
        return None
    title = compact_text(str(raw.get("title") or raw.get("name") or ""), 140)
    if not title:
        return None
    account_name = str(raw.get("account_name") or raw.get("nickname") or raw.get("source_name") or source_info.get("account", ""))
    digest = str(raw.get("digest") or raw.get("summary") or raw.get("description") or "")
    content = str(raw.get("content_text") or raw.get("content") or raw.get("body") or "")
    source_score = wechat_account_authenticity_score({**raw, "url": url, "account_name": account_name}, source_info)
    if source_score < 55:
        return None
    summary_parts = [
        f"公众号：{compact_text(account_name, 60)}",
        f"真实性评分：{source_score}/100",
    ]
    if digest:
        summary_parts.append(compact_text(strip_tags(digest), 220))
    elif content:
        summary_parts.append(compact_text(strip_tags(content), 220))
    published_at = parse_provider_time(raw.get("published_at") or raw.get("publish_time") or raw.get("update_time"))
    return {
        "title": title,
        "url": url,
        "summary": "；".join(part for part in summary_parts if part),
        "published_at": published_at,
        "source_url": str(raw.get("source_url") or url),
    }


def _local_wechat_candidates(source_info: dict[str, str]) -> list[Any]:
    account = source_info.get("account", source_info.get("id", ""))
    provider = source_info.get("provider", source_info.get("id", "provider"))
    return [
        WECHAT_ARTICLE_DIR / f"{slug_text(provider)}_{slug_text(account)}.jsonl",
        WECHAT_ARTICLE_DIR / f"{slug_text(account)}.jsonl",
        WECHAT_ARTICLE_DIR / "all.jsonl",
    ]


def local_wechat_account_items(source_info: dict[str, str], max_items: int) -> list[dict[str, str]]:
    account = source_info.get("account", source_info.get("id", ""))
    items: list[dict[str, str]] = []
    for path in _local_wechat_candidates(source_info):
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError:
                continue
            raw_account = str(raw.get("account_name") or raw.get("nickname") or "")
            if path.name == "all.jsonl" and account and raw_account and raw_account != account:
                continue
            normalized = normalize_wechat_article(raw, source_info)
            if normalized:
                items.append(normalized)
            if len(items) >= max_items:
                return items
    return items


def provider_wechat_account_items(source_info: dict[str, str], max_items: int) -> list[dict[str, str]]:
    provider = (source_info.get("provider") or source_info.get("id") or "").upper().replace("-", "_")
    endpoint = (
        os.getenv(f"{provider}_WECHAT_ENDPOINT")
        or os.getenv("WECHAT_ACCOUNT_FEED_ENDPOINT")
        or ""
    )
    token = (
        os.getenv(f"{provider}_WECHAT_TOKEN")
        or os.getenv("WECHAT_ACCOUNT_FEED_TOKEN")
        or ""
    )
    if not endpoint:
        return []
    payload = {
        "provider": source_info.get("provider") or source_info.get("id"),
        "account": source_info.get("account") or source_info.get("id"),
        "biz": source_info.get("biz", ""),
        "days": int(source_info.get("days", "7") or 7),
        "count": max_items,
    }
    headers = {"User-Agent": "BigTechRadar/1.0", "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    resp = requests.post(endpoint, json=payload, headers=headers, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    rows = data.get("items") or data.get("articles") or data.get("data") or data
    if not isinstance(rows, list):
        return []
    items: list[dict[str, str]] = []
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        normalized = normalize_wechat_article(raw, source_info)
        if normalized:
            items.append(normalized)
        if len(items) >= max_items:
            break
    return items


def werss_login_token() -> str:
    base_url = os.getenv("WECHAT_WERSS_BASE_URL", "").rstrip("/")
    username = os.getenv("WECHAT_WERSS_USERNAME", "")
    password = os.getenv("WECHAT_WERSS_PASSWORD", "")
    if not base_url or not username or not password:
        return ""
    cache_key = f"werss-token|{base_url}|{username}"
    if cache_key in WECHAT_ACCOUNT_FETCH_CACHE:
        cached = WECHAT_ACCOUNT_FETCH_CACHE[cache_key][0]
        if cached and isinstance(cached[0], dict):
            return str(cached[0].get("token", ""))
    resp = requests.post(
        f"{base_url}/api/v1/wx/auth/login",
        data={"username": username, "password": password},
        headers={"User-Agent": "BigTechRadar/1.0"},
        timeout=20,
    )
    resp.raise_for_status()
    data = resp.json()
    token = str((data.get("data") or {}).get("access_token") or data.get("access_token") or "")
    if token:
        WECHAT_ACCOUNT_FETCH_CACHE[cache_key] = ([{"token": token}], iso_now())
    return token


def werss_headers() -> dict[str, str]:
    headers = {"User-Agent": "BigTechRadar/1.0", "Accept": "application/json, application/rss+xml, text/xml, */*"}
    token = werss_login_token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def werss_capability_status(force: bool = False) -> dict[str, Any]:
    base_url = os.getenv("WECHAT_WERSS_BASE_URL", "").rstrip("/")
    status: dict[str, Any] = {
        "configured": bool(base_url),
        "service_online": False,
        "api_login": False,
        "wechat_login": False,
        "search_available": False,
        "code": "not_configured" if not base_url else "unknown",
        "message": "",
        "checked_at": "",
    }
    if not base_url:
        return status

    now = time.time()
    cached = WECHAT_WERSS_CAPABILITY_CACHE.get("data")
    if not force and cached and now - float(WECHAT_WERSS_CAPABILITY_CACHE.get("checked_at") or 0) < 300:
        return dict(cached)

    try:
        headers = werss_headers()
        status["api_login"] = "Authorization" in headers
        base_resp = requests.get(f"{base_url}/api/v1/wx/sys/base_info", headers=headers, timeout=8)
        status["service_online"] = base_resp.ok

        qr_resp = requests.get(f"{base_url}/api/v1/wx/auth/qr/status", headers=headers, timeout=8)
        if qr_resp.ok:
            qr_data = (qr_resp.json().get("data") or {})
            status["wechat_login"] = bool(qr_data.get("login_status"))

        if status["wechat_login"]:
            probe = requests.get(
                f"{base_url}/api/v1/wx/mps/search/%E7%BE%8E%E5%9B%A2",
                params={"limit": 1, "offset": 0},
                headers=headers,
                timeout=20,
            )
            if probe.status_code == 200:
                payload = probe.json()
                rows = ((payload.get("data") or {}).get("list") or [])
                status["search_available"] = isinstance(rows, list)
            else:
                status["message"] = "WeRSS search endpoint unavailable."

        if not status["service_online"]:
            status["code"] = "service_offline"
        elif not status["api_login"]:
            status["code"] = "api_login_failed"
        elif not status["wechat_login"]:
            status["code"] = "wechat_not_logged_in"
        elif not status["search_available"]:
            status["code"] = "wechat_access_denied"
            if not status["message"]:
                status["message"] = "WeRSS 已扫码，但微信公众平台搜索接口不可用。"
        else:
            status["code"] = "ready"
            status["message"] = "WeRSS 公众号搜索接口可用。"
    except Exception as exc:
        status["code"] = "probe_error"
        status["message"] = "WeRSS capability check failed."
        sys.stderr.write(f"[radar] WeRSS capability check failed: {type(exc).__name__}\n")

    status["checked_at"] = iso_now()
    WECHAT_WERSS_CAPABILITY_CACHE["checked_at"] = now
    WECHAT_WERSS_CAPABILITY_CACHE["data"] = dict(status)
    return status


def werss_account_items(source_info: dict[str, str], max_items: int) -> list[dict[str, str]]:
    base_url = os.getenv("WECHAT_WERSS_BASE_URL", "").rstrip("/")
    if not base_url:
        return []
    account = source_info.get("account") or source_info.get("id", "")
    if not account:
        return []
    lookup_account = source_info.get("wechat_name") or account
    headers = werss_headers()
    feed_id = source_info.get("feed_id", "")
    if not feed_id:
        resp = requests.get(
            f"{base_url}/api/v1/wx/mps",
            params={"kw": lookup_account, "limit": 20, "offset": 0},
            headers=headers,
            timeout=20,
        )
        resp.raise_for_status()
        rows = (((resp.json().get("data") or {}).get("list")) or [])
        for row in rows:
            name = str(row.get("mp_name") or row.get("name") or "")
            if re.sub(r"\s+", "", name).casefold() == re.sub(r"\s+", "", lookup_account).casefold():
                feed_id = str(row.get("id") or row.get("mp_id") or "")
                break
    if not feed_id:
        resp = requests.get(
            f"{base_url}/api/v1/wx/mps/search/{urllib.parse.quote(lookup_account, safe='')}",
            params={"limit": 10, "offset": 0},
            headers=headers,
            timeout=20,
        )
        resp.raise_for_status()
        rows = (((resp.json().get("data") or {}).get("list")) or [])
        normalized_account = re.sub(r"\s+", "", lookup_account).casefold()
        candidate = next(
            (
                row
                for row in rows
                if re.sub(r"\s+", "", str(row.get("nickname") or row.get("mp_name") or row.get("name") or "")).casefold()
                == normalized_account
            ),
            None,
        )
        if candidate:
            add_resp = requests.post(
                f"{base_url}/api/v1/wx/mps",
                json={
                    "mp_name": str(candidate.get("nickname") or lookup_account),
                    "mp_cover": str(candidate.get("round_head_img") or ""),
                    "mp_id": str(candidate.get("fakeid") or candidate.get("mp_id") or ""),
                    "avatar": str(candidate.get("round_head_img") or ""),
                    "mp_intro": str(candidate.get("signature") or ""),
                },
                headers=headers,
                timeout=30,
            )
            add_resp.raise_for_status()
            feed_id = str((add_resp.json().get("data") or {}).get("id") or "")
    if not feed_id:
        raise WechatAccountNotFoundError(account)
    resp = requests.get(
        f"{base_url}/feed/{urllib.parse.quote(feed_id, safe='')}.xml",
        params={"limit": max_items, "offset": 0},
        headers=headers,
        timeout=30,
    )
    resp.raise_for_status()
    try:
        return json_wechat_feed_items(resp.json(), source_info, max_items)
    except Exception:
        items: list[dict[str, str]] = []
        for raw in parse_source_items(resp.text, resp.url):
            normalized = normalize_wechat_article(normalize_feed_entry(raw, source_info), source_info)
            if normalized:
                items.append(normalized)
            if len(items) >= max_items:
                break
        return items


def render_wechat_template(template: str, source_info: dict[str, str]) -> str:
    account = source_info.get("account") or source_info.get("id", "")
    values = {
        **source_info,
        "account": urllib.parse.quote(account, safe=""),
        "account_raw": account,
        "id": urllib.parse.quote(source_info.get("id", ""), safe=""),
        "id_raw": source_info.get("id", ""),
        "feed_id": urllib.parse.quote(source_info.get("feed_id", account), safe=""),
        "feed_id_raw": source_info.get("feed_id", account),
    }
    return template.format(**values)


def normalize_feed_entry(raw: dict[str, Any], source_info: dict[str, str]) -> dict[str, Any]:
    link = raw.get("url") or raw.get("link") or raw.get("guid") or raw.get("id") or ""
    return {
        "account_name": raw.get("account_name") or raw.get("author") or raw.get("source_name") or source_info.get("account", ""),
        "title": raw.get("title") or raw.get("name") or "",
        "url": link,
        "published_at": raw.get("published_at") or raw.get("pubDate") or raw.get("published") or raw.get("date") or "",
        "digest": raw.get("summary") or raw.get("description") or raw.get("content") or "",
        "source_url": raw.get("source_url") or link,
    }


def json_wechat_feed_items(payload: Any, source_info: dict[str, str], max_items: int) -> list[dict[str, str]]:
    rows = payload
    if isinstance(payload, dict):
        rows = payload.get("items") or payload.get("articles") or payload.get("data") or payload.get("entries") or []
    if not isinstance(rows, list):
        return []
    items: list[dict[str, str]] = []
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        normalized = normalize_wechat_article(normalize_feed_entry(raw, source_info), source_info)
        if normalized:
            items.append(normalized)
        if len(items) >= max_items:
            break
    return items


def rss_wechat_account_items(source_info: dict[str, str], max_items: int) -> list[dict[str, str]]:
    feed_url = source_info.get("feed_url") or source_info.get("rss_url") or ""
    template = os.getenv("WECHAT_RSS_URL_TEMPLATE", "")
    if not feed_url and template:
        feed_url = render_wechat_template(template, source_info)
    if not feed_url:
        return []
    headers = {"User-Agent": "BigTechRadar/1.0", "Accept": "application/rss+xml, application/atom+xml, application/json, text/xml, */*"}
    token = os.getenv("WECHAT_RSS_TOKEN", "")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    resp = requests.get(feed_url, headers=headers, timeout=30)
    resp.raise_for_status()
    text = resp.text
    try:
        return json_wechat_feed_items(resp.json(), source_info, max_items)
    except Exception:
        pass
    items: list[dict[str, str]] = []
    for raw in parse_source_items(text, feed_url):
        normalized = normalize_wechat_article(normalize_feed_entry(raw, source_info), source_info)
        if normalized:
            items.append(normalized)
        if len(items) >= max_items:
            break
    return items


def wechat_ingestion_status(source_info: dict[str, str]) -> str:
    if source_info.get("collection_policy") == "covered_by_parent":
        return "covered_by_parent"
    if any(path.exists() for path in _local_wechat_candidates(source_info)):
        return "ready"
    provider = (source_info.get("provider") or source_info.get("id") or "").upper().replace("-", "_")
    if os.getenv(f"{provider}_WECHAT_ENDPOINT") or os.getenv("WECHAT_ACCOUNT_FEED_ENDPOINT"):
        return "ready"
    if source_info.get("feed_url") or source_info.get("rss_url") or os.getenv("WECHAT_RSS_URL_TEMPLATE"):
        return "ready"
    if os.getenv("WECHAT_WERSS_BASE_URL"):
        return str(werss_capability_status().get("code") or "probe_error")
    return "missing_ingestion"


def wechat_ingestion_configured(source_info: dict[str, str]) -> bool:
    return wechat_ingestion_status(source_info) == "ready"


def wechat_account_items(source_url: str, max_items: int) -> list[dict[str, str]]:
    cache_key = f"{source_url}|{max_items}"
    if cache_key in WECHAT_ACCOUNT_FETCH_CACHE:
        return WECHAT_ACCOUNT_FETCH_CACHE[cache_key][0]
    source_info = parse_compact_source_url(source_url)
    source_info["provider"] = source_info.get("provider") or source_info.get("id", "")
    for loader in (local_wechat_account_items, provider_wechat_account_items, rss_wechat_account_items):
        items = loader(source_info, max_items)
        if items:
            WECHAT_ACCOUNT_FETCH_CACHE[cache_key] = (items, iso_now())
            return items
    items = []
    if os.getenv("WECHAT_WERSS_BASE_URL") and werss_capability_status().get("code") == "ready":
        items = werss_account_items(source_info, max_items)
    WECHAT_ACCOUNT_FETCH_CACHE[cache_key] = (items, iso_now())
    return items


def wechat_search_url(query: str, page: int = 1) -> str:
    params = {"type": "2", "query": query, "ie": "utf8", "s_from": "input", "page": str(max(1, page))}
    return "https://weixin.sogou.com/weixin?" + urllib.parse.urlencode(params)


def parse_sogou_wechat_time(block: str) -> str:
    match = re.search(r"""timeConvert\(['"]?(\d{9,13})['"]?\)""", block or "")
    if not match:
        return iso_now()
    try:
        timestamp = int(match.group(1))
        if timestamp > 10_000_000_000:
            timestamp = timestamp // 1000
        parsed = dt.datetime.fromtimestamp(timestamp, tz=dt.timezone.utc)
        return parsed.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    except Exception:
        return iso_now()


def parse_sogou_wechat_results(page_html: str, search_url: str, max_items: int) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    seen: set[str] = set()
    for match in re.finditer(r"""(?is)<li[^>]+id=["']sogou_vr_11002601_box_\d+["'][^>]*>.*?</li>""", page_html or ""):
        block = match.group(0)
        title_match = re.search(r"""(?is)<h3[^>]*>\s*<a[^>]+href=["']([^"']+)["'][^>]*>(.*?)</a>\s*</h3>""", block)
        if not title_match:
            continue
        raw_href = html.unescape(title_match.group(1)).strip()
        title = compact_text(strip_tags(title_match.group(2)), 120)
        summary_match = re.search(r"""(?is)<p[^>]+class=["']txt-info["'][^>]*>(.*?)</p>""", block)
        account_match = re.search(r"""(?is)<span[^>]+class=["']all-time-y2["'][^>]*>(.*?)</span>""", block)
        summary = compact_text(strip_tags(summary_match.group(1) if summary_match else ""), 240)
        account = compact_text(strip_tags(account_match.group(1) if account_match else ""), 60)
        if not title:
            continue
        item_hash = stable_hash(f"{title}|{account}|{summary}")[:16]
        if item_hash in seen:
            continue
        seen.add(item_hash)
        source_note = f"微信公众号：{account}。" if account else "微信公众号搜索结果。"
        result_link = urllib.parse.urljoin("https://weixin.sogou.com", raw_href)
        durable_url = f"{search_url}&item={item_hash}"
        items.append(
            {
                "title": title,
                "url": durable_url,
                "summary": compact_text(f"{source_note}{summary}", 300),
                "published_at": parse_sogou_wechat_time(block),
                "source_url": result_link,
            }
        )
        if len(items) >= max_items:
            break
    return items


def wechat_search_items(source_url: str, max_items: int) -> list[dict[str, str]]:
    info = parse_compact_source_url(source_url)
    query = info.get("query") or info.get("q") or info.get("id", "")
    if not query:
        return []
    page = int(info.get("page", "1") or 1)
    days = max(1, int(info.get("days", "45") or 45))
    search_url = wechat_search_url(query, page)
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36",
        "Referer": "https://weixin.sogou.com/",
    }
    resp = requests.get(search_url, headers=headers, timeout=20)
    resp.raise_for_status()
    if "antispider" in resp.url.lower() or "请输入验证码" in resp.text:
        raise RuntimeError("sogou_wechat_antispider")
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
    fresh_items: list[dict[str, str]] = []
    for item in parse_sogou_wechat_results(resp.text, search_url, max_items * 3):
        try:
            published = dt.datetime.fromisoformat(item["published_at"].replace("Z", "+00:00"))
        except Exception:
            published = dt.datetime.now(dt.timezone.utc)
        if published >= cutoff:
            fresh_items.append(item)
        if len(fresh_items) >= max_items:
            break
    return fresh_items
