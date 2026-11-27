"""SSRF-guarded outbound HTTP fetching, Google News URL decoding, and article extraction."""
from __future__ import annotations

import html
import ipaddress
import json
import re
import socket
import sys
import threading
import time
import urllib.parse
from typing import Any

import requests

from meridian.domain import (
    GOOGLE_NEWS_BROWSER_HEADERS,
    MAX_ARTICLE_BYTES,
    MAX_REDIRECTS,
    PUBLIC_DNS_CACHE_TTL_SECONDS,
    PUBLIC_DNS_JSON_ENDPOINTS,
    SYNTHETIC_DNS_NETWORKS,
)
from meridian.text import compact_text, parse_date, strip_tags, value_has_clock_time


PUBLIC_DNS_CACHE: dict[str, tuple[float, tuple[str, ...]]] = {}
PUBLIC_DNS_CACHE_LOCK = threading.Lock()


def extract_article_text(page_html: str) -> str:
    body = re.sub(r"(?is)<(script|style|noscript|svg).*?</\1>", " ", page_html or "")
    paragraphs = re.findall(r"(?is)<p[^>]*>(.*?)</p>", body)
    if paragraphs:
        text = " ".join(strip_tags(item) for item in paragraphs)
    else:
        text = strip_tags(body)
    return compact_text(text, 9000)


def public_dns_addresses(hostname: str) -> tuple[str, ...]:
    now = time.monotonic()
    with PUBLIC_DNS_CACHE_LOCK:
        cached = PUBLIC_DNS_CACHE.get(hostname)
        if cached and now - cached[0] < PUBLIC_DNS_CACHE_TTL_SECONDS:
            return cached[1]

    for endpoint in PUBLIC_DNS_JSON_ENDPOINTS:
        try:
            addresses: list[str] = []
            for record_type in ("A", "AAAA"):
                response = requests.get(
                    endpoint,
                    params={"name": hostname, "type": record_type},
                    headers={"Accept": "application/dns-json"},
                    timeout=5,
                )
                response.raise_for_status()
                payload = response.json()
                if int(payload.get("Status", -1)) != 0:
                    raise ValueError("public_dns_lookup_failed")
                for answer in payload.get("Answer", []):
                    if int(answer.get("type", 0)) not in {1, 28}:
                        continue
                    address = str(ipaddress.ip_address(str(answer.get("data", ""))))
                    if address not in addresses:
                        addresses.append(address)
            if not addresses:
                continue
            result = tuple(addresses)
            with PUBLIC_DNS_CACHE_LOCK:
                if len(PUBLIC_DNS_CACHE) >= 512:
                    PUBLIC_DNS_CACHE.clear()
                PUBLIC_DNS_CACHE[hostname] = (now, result)
            return result
        except (KeyError, OSError, TypeError, ValueError, requests.RequestException):
            continue
    return ()


def synthetic_dns_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(address in network for network in SYNTHETIC_DNS_NETWORKS)


def public_http_url(
    url: str,
    resolver: Any = socket.getaddrinfo,
    public_dns_resolver: Any = public_dns_addresses,
) -> bool:
    try:
        parsed = urllib.parse.urlsplit(str(url or "").strip())
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return False
        if parsed.username or parsed.password:
            return False
        try:
            literal_address = ipaddress.ip_address(parsed.hostname)
        except ValueError:
            literal_address = None
        if literal_address is not None:
            return literal_address.is_global
        addresses = resolver(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
        if not addresses:
            return False
        resolved = [ipaddress.ip_address(address[4][0]) for address in addresses]
        if all(synthetic_dns_address(address) for address in resolved):
            verified = [ipaddress.ip_address(address) for address in public_dns_resolver(parsed.hostname)]
            return bool(verified) and all(address.is_global for address in verified)
        return all(address.is_global for address in resolved)
    except (OSError, ValueError, TypeError):
        return False


def fetch_public_resource(
    url: str,
    timeout: int = 12,
    max_bytes: int = MAX_ARTICLE_BYTES,
    headers: dict[str, str] | None = None,
    allow_not_modified: bool = False,
) -> tuple[int, dict[str, str], str, str]:
    current = str(url or "").strip()
    for _ in range(MAX_REDIRECTS + 1):
        if not public_http_url(current):
            raise ValueError("unsafe_outbound_url")
        request_headers = {"User-Agent": "Meridian/1.0 (+security-limited research fetcher)"}
        request_headers.update(headers or {})
        response = requests.get(
            current,
            headers=request_headers,
            timeout=timeout,
            allow_redirects=False,
            stream=True,
        )
        try:
            response_headers = {str(key).lower(): str(value) for key, value in response.headers.items()}
            if response.status_code == 304 and allow_not_modified:
                return 304, response_headers, "", current
            if response.is_redirect or response.is_permanent_redirect:
                location = response.headers.get("Location", "")
                if not location:
                    raise ValueError("redirect_without_location")
                current = urllib.parse.urljoin(current, location)
                continue
            response.raise_for_status()
            content_type = response.headers.get("Content-Type", "").lower()
            if content_type and not any(kind in content_type for kind in ("html", "text", "xml", "json")):
                raise ValueError("unsupported_article_content_type")
            try:
                content_length = int(response.headers.get("Content-Length", "0") or 0)
            except ValueError:
                content_length = 0
            if content_length > max_bytes:
                raise ValueError("article_too_large")
            chunks: list[bytes] = []
            total = 0
            for chunk in response.iter_content(chunk_size=64 * 1024):
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError("article_too_large")
                chunks.append(chunk)
            encoding = response.encoding or "utf-8"
            text = b"".join(chunks).decode(encoding, errors="replace")
            return response.status_code, response_headers, text, current
        finally:
            response.close()
    raise ValueError("too_many_redirects")


def fetch_public_text(url: str, timeout: int = 12, max_bytes: int = MAX_ARTICLE_BYTES) -> str:
    _, _, text, _ = fetch_public_resource(url, timeout=timeout, max_bytes=max_bytes)
    return text


def fetch_article_text(url: str) -> str:
    try:
        return extract_article_text(fetch_public_text(url))
    except Exception:
        return ""


def resolve_google_news_url(
    url: str,
    *,
    page_fetcher: Any = fetch_public_resource,
    poster: Any = requests.post,
    url_validator: Any = public_http_url,
) -> str:
    """Resolve one opaque Google News article URL without trusting decoded output."""
    source = str(url or "").strip()
    parsed = urllib.parse.urlsplit(source)
    path = [part for part in parsed.path.split("/") if part]
    if parsed.hostname != "news.google.com" or len(path) < 2 or path[-2] not in {"articles", "read"}:
        return source
    token = path[-1]
    page_html = ""
    last_error: Exception | None = None
    for prefix in ("articles", "rss/articles"):
        try:
            _, _, page_html, _ = page_fetcher(
                f"https://news.google.com/{prefix}/{token}",
                timeout=15,
                max_bytes=1_500_000,
                headers=GOOGLE_NEWS_BROWSER_HEADERS,
            )
            if page_html:
                break
        except Exception as exc:
            last_error = exc
    if not page_html:
        raise ValueError("google_news_parameters_unavailable") from last_error
    signature = re.search(r'''data-n-a-sg=["']([^"']+)''', page_html)
    timestamp_value = re.search(r'''data-n-a-ts=["']([^"']+)''', page_html)
    if not signature or not timestamp_value or not timestamp_value.group(1).isdigit():
        raise ValueError("google_news_parameters_invalid")
    inner = json.dumps([
        "garturlreq",
        [["X", "X", ["X", "X"], None, None, 1, 1, "US:en", None, 1, None, None, None, None, None, 0, 1],
         "X", "X", 1, [1, 1, 1], 1, 1, None, 0, 0, None, 0],
        token,
        int(timestamp_value.group(1)),
        signature.group(1),
    ], separators=(",", ":"))
    request_payload = {"f.req": json.dumps([[["Fbv4je", inner]]], separators=(",", ":"))}
    endpoint = "https://news.google.com/_/DotsSplashUi/data/batchexecute"
    if not url_validator(endpoint):
        raise ValueError("unsafe_outbound_url")
    response = poster(
        endpoint,
        headers={**GOOGLE_NEWS_BROWSER_HEADERS, "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
        data=request_payload,
        timeout=15,
        allow_redirects=False,
    )
    try:
        response.raise_for_status()
        raw = response.text
        if len(raw.encode("utf-8")) > 200_000 or "\n\n" not in raw:
            raise ValueError("google_news_decode_response_invalid")
        rows = json.loads(raw.split("\n\n", 1)[1])
        encoded = next((row[2] for row in rows if isinstance(row, list) and len(row) > 2 and row[1] == "Fbv4je"), None)
        decoded_payload = json.loads(encoded) if isinstance(encoded, str) else None
        decoded = decoded_payload[1] if isinstance(decoded_payload, list) and len(decoded_payload) > 1 else ""
        if not isinstance(decoded, str) or not url_validator(decoded):
            raise ValueError("google_news_decoded_url_invalid")
        return decoded
    finally:
        response.close()


def fetch_article_document(url: str) -> dict[str, Any]:
    """Return a bounded article snapshot; failures are data, never destructive updates."""
    resolved = str(url or "").strip()
    try:
        resolved = resolve_google_news_url(resolved)
        _, _, page_html, final_url = fetch_public_resource(
            resolved, timeout=20, headers=GOOGLE_NEWS_BROWSER_HEADERS,
        )
        article_text = extract_article_text(page_html)
        if len(article_text) < 300:
            return {"status": "failed", "resolved_url": final_url, "text": "", "error_code": "article_text_too_short"}
        return {"status": "success", "resolved_url": final_url, "text": article_text, "error_code": None}
    except ValueError as exc:
        return {"status": "failed", "resolved_url": resolved, "text": "", "error_code": str(exc)[:100]}
    except requests.HTTPError as exc:
        status = getattr(exc.response, "status_code", None)
        return {"status": "failed", "resolved_url": resolved, "text": "", "error_code": f"http_{status}" if status else "article_http_error"}
    except requests.RequestException:
        return {"status": "failed", "resolved_url": resolved, "text": "", "error_code": "article_transport_error"}
    except Exception:
        return {"status": "failed", "resolved_url": resolved, "text": "", "error_code": "article_fetch_failed"}


def extract_meta_datetime(page_html: str) -> str | None:
    candidates: list[tuple[int, str]] = []

    def collect(pattern: str, base_score: int) -> None:
        for match in re.finditer(pattern, page_html or ""):
            value = html.unescape(match.group(1)).strip()
            if value:
                score = base_score + (100 if value_has_clock_time(value) else 0)
                candidates.append((score, value))

    collect(r'''(?is)"datePublished"\s*:\s*"([^"]+)"''', 90)
    collect(
        r"""(?is)<meta[^>]+(?:property|name)=["']article:published_time["'][^>]+content=["']([^"']+)["']""",
        80,
    )
    collect(
        r"""(?is)<meta[^>]+content=["']([^"']+)["'][^>]+(?:property|name)=["']article:published_time["']""",
        80,
    )
    collect(
        r"""(?is)<meta[^>]+(?:property|name)=["'](?:datePublished|date|pubdate|publishdate)["'][^>]+content=["']([^"']+)["']""",
        70,
    )
    collect(
        r"""(?is)<meta[^>]+content=["']([^"']+)["'][^>]+(?:property|name)=["'](?:datePublished|date|pubdate|publishdate)["']""",
        70,
    )
    collect(r"""(?is)<time[^>]+datetime=["']([^"']+)["']""", 60)
    collect(r'''(?is)"dateCreated"\s*:\s*"([^"]+)"''', 50)
    if not candidates:
        plain_text = strip_tags(page_html or "")
        match = re.search(
            r"""(?is)Text of this article\s+((?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4})\s+(?:UPDATE|PRESS RELEASE|FEATURE|PHOTOS)""",
            plain_text,
        )
        if match:
            return html.unescape(match.group(1)).strip()
        return None
    return max(candidates, key=lambda item: item[0])[1]


def fetch_article_published_at(url: str) -> str | None:
    try:
        raw_date = extract_meta_datetime(fetch_public_text(url))
        if raw_date:
            return parse_date(raw_date)
    except Exception as exc:
        sys.stderr.write(f"[radar] article date fetch skipped for {url}: {exc}\n")
    return None


def resolve_published_at(item: dict[str, Any]) -> str:
    if item.get("published_at_strategy") == "article":
        article_date = fetch_article_published_at(str(item.get("url", "")))
        if article_date:
            return article_date
    return parse_date(str(item.get("published_at") or ""))
