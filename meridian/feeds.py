"""RSS/Atom feed parsing, HTML newsroom link extraction, and FTC press release gap recovery."""
from __future__ import annotations

import datetime as dt
import html
import re
import urllib.parse
from typing import Any

from defusedxml import ElementTree

from meridian.domain import (
    FTC_BACKFILL_MAX_PAGES,
    FTC_PRESS_RELEASE_LIST_URL,
    GENERIC_LINK_TITLES,
    MAX_FEED_BYTES,
)
from meridian.network import fetch_public_resource
from meridian.text import canonicalize_url, compact_text, iso_now, parse_date, parse_date_metadata, strip_tags


def text_of(node: ElementTree.Element, names: list[str]) -> str:
    for name in names:
        found = node.find(name)
        if found is not None and found.text:
            return found.text.strip()
    return ""


def parse_rss(xml_text: str) -> list[dict[str, str]]:
    root = ElementTree.fromstring(xml_text.encode("utf-8"))
    items: list[dict[str, str]] = []

    for item in root.findall(".//item"):
        title = text_of(item, ["title"])
        link = text_of(item, ["link", "guid"])
        summary = strip_tags(text_of(item, ["description", "summary"]))
        published, precision = parse_date_metadata(text_of(item, ["pubDate", "published", "updated"]))
        if title and link:
            items.append({
                "title": title,
                "url": link,
                "summary": summary,
                "published_at": published,
                "published_precision": precision,
            })

    ns = {"atom": "http://www.w3.org/2005/Atom"}
    for entry in root.findall(".//atom:entry", ns):
        title = text_of(entry, ["{http://www.w3.org/2005/Atom}title"])
        link = ""
        link_node = entry.find("{http://www.w3.org/2005/Atom}link")
        if link_node is not None:
            link = link_node.attrib.get("href", "")
        summary = strip_tags(text_of(entry, ["{http://www.w3.org/2005/Atom}summary", "{http://www.w3.org/2005/Atom}content"]))
        published, precision = parse_date_metadata(
            text_of(entry, ["{http://www.w3.org/2005/Atom}published", "{http://www.w3.org/2005/Atom}updated"])
        )
        if title and link:
            items.append({
                "title": title,
                "url": link,
                "summary": summary,
                "published_at": published,
                "published_precision": precision,
            })

    return items


def link_title_from_html(value: str) -> str:
    value = re.sub(r"(?is)<(script|style|svg).*?</\1>", " ", value or "")
    return compact_text(strip_tags(value), 120)


def date_from_url_or_text(url: str, text: str) -> str | None:
    combined = f"{url} {text}"
    patterns = [
        r"(20\d{2})[-/_](\d{1,2})[-/_](\d{1,2})",
        r"(20\d{2})\.(\d{1,2})\.(\d{1,2})",
        r"(20\d{2})(\d{2})(\d{2})",
        r"(20\d{2})年(\d{1,2})月(\d{1,2})日",
    ]
    for pattern in patterns:
        match = re.search(pattern, combined)
        if match:
            year, month, day = [int(part) for part in match.groups()]
            try:
                parsed = dt.datetime(year, month, day, tzinfo=dt.timezone.utc)
                return parsed.replace(microsecond=0).isoformat().replace("+00:00", "Z")
            except ValueError:
                continue
    english_date = re.search(
        r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2},\s+20\d{2}\b",
        combined,
        re.IGNORECASE,
    )
    if english_date:
        for fmt in ("%B %d, %Y", "%b %d, %Y"):
            try:
                parsed = dt.datetime.strptime(english_date.group(0), fmt).replace(tzinfo=dt.timezone.utc)
                return parsed.replace(microsecond=0).isoformat().replace("+00:00", "Z")
            except ValueError:
                continue
    return None


def looks_like_article_url(url: str) -> bool:
    lowered = url.lower()
    if lowered.startswith(("mailto:", "tel:", "javascript:", "#")):
        return False
    blocked = [
        "/login", "/signup", "/privacy", "/terms", "/contact", "/about",
        "/careers", "/job", "/search", "/sitemap", "/cookie", "/tag/", "/category/", "/authors/",
        "/financial/", "/ir/newsletter", "/annual-general-meetings",
        "/ir-filings-sec", "/ir-events", "/ir-news-filings",
        "/esg#",
    ]
    if any(part in lowered for part in blocked):
        return False
    parsed = urllib.parse.urlsplit(url)
    if parsed.fragment and not parsed.query and not re.search(r"/20\d{2}|news|press|article|story", parsed.path.lower()):
        return False
    if re.search(r"/articles?/\d+\.html", lowered):
        return True
    if re.search(r"/news/[a-z]{2}\d+", lowered):
        return True
    positive = [
        "news", "blog", "press", "media", "article", "announcement", "announce",
        "release", "ir-", "report", "financial", "results", "notice",
        "公告", "新闻", "资讯", "动态", "业绩", "财报",
    ]
    return any(part in lowered for part in positive) or bool(re.search(r"/20\d{2}[/-]?\d{0,4}", lowered))


def looks_like_article_title(title: str) -> bool:
    normalized = re.sub(r"\s+", " ", strip_tags(title or "")).strip()
    lowered = normalized.lower()
    if not normalized or len(normalized) < 6:
        return False
    if lowered in GENERIC_LINK_TITLES:
        return False
    if lowered.startswith(("skip to ", "view all ", "go to ")):
        return False
    if re.fullmatch(r"[\w\s&/.-]{1,28}", normalized) and not re.search(r"\d{4}|:|：|announc|launch|report|result|update|release|发布|公告|新闻|财报|业绩", lowered):
        return False
    return True


def parse_html_links(page_html: str, base_url: str) -> list[dict[str, str]]:
    base = urllib.parse.urlsplit(base_url)
    seen: set[str] = set()
    items: list[dict[str, str]] = []
    for match in re.finditer(r"""(?is)<a\b[^>]*href=["']([^"']+)["'][^>]*>(.*?)</a>""", page_html or ""):
        href = html.unescape(match.group(1)).strip()
        if not href or href.startswith("#"):
            continue
        title = link_title_from_html(match.group(2))
        if not looks_like_article_title(title):
            continue
        url = urllib.parse.urljoin(base_url, href)
        parsed = urllib.parse.urlsplit(url)
        if parsed.netloc and base.netloc and parsed.netloc.lower() != base.netloc.lower():
            continue
        if not looks_like_article_url(url):
            continue
        canonical = canonicalize_url(url)
        if canonical in seen:
            continue
        seen.add(canonical)
        detected_date = date_from_url_or_text(url, title)
        items.append({
            "title": title,
            "url": url,
            "summary": "",
            "published_at": detected_date or iso_now(),
            "published_precision": "date" if detected_date else "unknown",
        })
        if len(items) >= 40:
            break
    return items


def parse_source_items(body: str, source_url: str) -> list[dict[str, str]]:
    if canonicalize_url(source_url) == canonicalize_url(FTC_PRESS_RELEASE_LIST_URL):
        ftc_items = parse_ftc_press_release_page(body)
        if ftc_items:
            return ftc_items
    try:
        feed_items = parse_rss(body)
        if feed_items:
            return feed_items
    except Exception:
        pass
    return parse_html_links(body, source_url)


def parse_ftc_press_release_page(page_html: str) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    seen: set[str] = set()
    article_pattern = re.compile(
        r'''(?is)<article\b(?=[^>]*\bnode--type-press-release\b)'''
        r'''(?=[^>]*\bnode--view-mode-search-result\b)[^>]*>(.*?)</article>'''
    )
    for article_match in article_pattern.finditer(page_html or ""):
        article = article_match.group(1)
        title_match = re.search(
            r'''(?is)<h3\b[^>]*\bnode-title\b[^>]*>\s*<a\b[^>]*href=["']([^"']+)["'][^>]*>(.*?)</a>''',
            article,
        )
        time_match = re.search(r'''(?is)<time\b[^>]*datetime=["']([^"']+)["']''', article)
        if not title_match or not time_match:
            continue
        url = urllib.parse.urljoin(FTC_PRESS_RELEASE_LIST_URL, html.unescape(title_match.group(1)).strip())
        canonical_url = canonicalize_url(url)
        if canonical_url in seen:
            continue
        summary_match = re.search(
            r'''(?is)field--name-body.*?<div\b[^>]*class=["'][^"']*field__item[^"']*["'][^>]*>(.*?)</div>''',
            article,
        )
        seen.add(canonical_url)
        items.append({
            "title": compact_text(html.unescape(strip_tags(title_match.group(2))), 220),
            "url": url,
            "summary": compact_text(html.unescape(strip_tags(summary_match.group(1) if summary_match else "")), 500),
            "published_at": parse_date(time_match.group(1)),
            "published_precision": "datetime",
        })
    return items


def ftc_items_with_gap_recovery(
    rss_items: list[dict[str, str]],
    previous_cursor_url: str,
    *,
    page_fetcher: Any = fetch_public_resource,
) -> tuple[list[dict[str, str]], str]:
    previous = canonicalize_url(previous_cursor_url) if previous_cursor_url else ""
    rss_urls = {canonicalize_url(item.get("url", "")) for item in rss_items}
    if previous and previous in rss_urls:
        return rss_items, "ok"

    recovered: list[dict[str, str]] = []
    found_previous = not previous
    page_limit = 1 if not previous else FTC_BACKFILL_MAX_PAGES
    for page in range(page_limit):
        page_url = FTC_PRESS_RELEASE_LIST_URL if page == 0 else f"{FTC_PRESS_RELEASE_LIST_URL}?page={page}"
        _, _, page_html, _ = page_fetcher(page_url, timeout=20, max_bytes=MAX_FEED_BYTES)
        page_items = parse_ftc_press_release_page(page_html)
        if not page_items:
            break
        for item in page_items:
            if previous and canonicalize_url(item["url"]) == previous:
                found_previous = True
                break
            recovered.append(item)
        if found_previous:
            break

    combined: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in [*rss_items, *recovered]:
        canonical_url = canonicalize_url(item.get("url", ""))
        if not canonical_url or canonical_url in seen:
            continue
        seen.add(canonical_url)
        combined.append(item)
    if not previous:
        return combined, "initial_backfill"
    return combined, "recovered_gap" if found_previous else "coverage_gap"
