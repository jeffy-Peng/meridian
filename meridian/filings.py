"""Regulatory filing adapters for SEC EDGAR and HKEX announcements."""
from __future__ import annotations

import datetime as dt
import html
import json
import os
import re
import threading
import time
import urllib.parse
from typing import Any

import requests

from meridian.domain import SEC_MAX_ATTEMPTS, SEC_MIN_REQUEST_INTERVAL_SECONDS
from meridian.text import BEIJING_TZ, parse_compact_source_url, parse_date, strip_tags


HKEX_ACTIVE_STOCK_CACHE: list[dict[str, Any]] | None = None
SEC_REQUEST_LOCK = threading.Lock()
SEC_LAST_REQUEST_AT = 0.0


def sec_request_headers() -> dict[str, str]:
    configured_user_agent = os.getenv("SEC_USER_AGENT", "").strip()
    if configured_user_agent:
        user_agent = configured_user_agent
    else:
        contact_email = os.getenv("SEC_CONTACT_EMAIL", "").strip()
        if contact_email and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", contact_email):
            raise ValueError("sec_contact_email_invalid")
        user_agent = f"Meridian/1.0 {contact_email}".strip()
    return {"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"}


def sec_submissions_json(url: str) -> dict[str, Any]:
    global SEC_LAST_REQUEST_AT
    for attempt in range(SEC_MAX_ATTEMPTS):
        with SEC_REQUEST_LOCK:
            wait_seconds = SEC_MIN_REQUEST_INTERVAL_SECONDS - (time.monotonic() - SEC_LAST_REQUEST_AT)
            if wait_seconds > 0:
                time.sleep(wait_seconds)
            response = requests.get(url, headers=sec_request_headers(), timeout=20)
            SEC_LAST_REQUEST_AT = time.monotonic()

        status_code = int(getattr(response, "status_code", 200) or 200)
        if status_code == 429 or status_code >= 500:
            if attempt + 1 < SEC_MAX_ATTEMPTS:
                time.sleep(2 ** attempt)
                continue
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("sec_submissions_invalid_response")
        return payload
    raise RuntimeError("sec_submissions_retry_exhausted")


def sec_company_items(source_url: str, max_items: int) -> list[dict[str, str]]:
    info = parse_compact_source_url(source_url)
    cik = re.sub(r"\D", "", info.get("cik") or info.get("id", ""))
    if not cik:
        return []
    cik_padded = cik.zfill(10)
    url = f"https://data.sec.gov/submissions/CIK{cik_padded}.json"
    data = sec_submissions_json(url)
    filings = data.get("filings")
    recent = filings.get("recent") if isinstance(filings, dict) else None
    if not isinstance(recent, dict):
        raise ValueError("sec_submissions_invalid_response")
    forms = recent.get("form", [])
    accession_numbers = recent.get("accessionNumber", [])
    filing_dates = recent.get("filingDate", [])
    report_dates = recent.get("reportDate", [])
    primary_docs = recent.get("primaryDocument", [])
    descriptions = recent.get("primaryDocDescription", [])
    if not all(isinstance(column, list) for column in (forms, accession_numbers, filing_dates, report_dates, primary_docs, descriptions)):
        raise ValueError("sec_submissions_invalid_response")
    accepted = {"10-K", "10-Q", "8-K", "6-K", "20-F", "40-F", "S-1", "F-1", "SC 13G", "SC 13D", "DEF 14A"}
    items: list[dict[str, str]] = []
    cik_int = str(int(cik))
    for index, form in enumerate(forms):
        base_form = str(form).removesuffix("/A")
        if base_form not in accepted:
            continue
        if index >= len(accession_numbers) or index >= len(filing_dates) or index >= len(primary_docs):
            continue
        accession = str(accession_numbers[index]).strip()
        primary_doc = str(primary_docs[index]).strip()
        filing_date = str(filing_dates[index]).strip()
        if not accession or not primary_doc or not filing_date or primary_doc.startswith("/") or ".." in primary_doc:
            continue
        accession_path = accession.replace("-", "")
        report_date = report_dates[index] if index < len(report_dates) else ""
        description = descriptions[index] if index < len(descriptions) else ""
        doc_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{accession_path}/{primary_doc}"
        title = f"SEC {form}: {description or primary_doc or accession}"
        summary = f"SEC filing {form}; filing date {filing_date}; report date {report_date or 'N/A'}."
        items.append({"title": title, "url": doc_url, "summary": summary, "published_at": parse_date(filing_date)})
        if len(items) >= max_items:
            break
    return items


def hkex_active_stocks() -> list[dict[str, Any]]:
    global HKEX_ACTIVE_STOCK_CACHE
    if HKEX_ACTIVE_STOCK_CACHE is None:
        resp = requests.get(
            "https://www1.hkexnews.hk/ncms/script/eds/activestock_sehk_e.json",
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=20,
        )
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, list):
            raise ValueError("hkex_active_stocks_invalid_response")
        HKEX_ACTIVE_STOCK_CACHE = payload
    return HKEX_ACTIVE_STOCK_CACHE


def hkex_stock_id(stock_code: str) -> str | None:
    normalized = re.sub(r"\D", "", stock_code or "").zfill(5)
    for item in hkex_active_stocks():
        if str(item.get("c", "")).zfill(5) == normalized:
            return str(item.get("i", ""))
    return None


def parse_hkex_datetime(value: str) -> str:
    try:
        parsed = dt.datetime.strptime(value, "%d/%m/%Y %H:%M")
        parsed = parsed.replace(tzinfo=BEIJING_TZ)
        return parsed.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    except Exception:
        return parse_date(value)


def hkex_announcement_items(source_url: str, max_items: int) -> list[dict[str, str]]:
    info = parse_compact_source_url(source_url)
    code = info.get("code") or info.get("id", "")
    if not code:
        raise ValueError("hkex_stock_code_missing")
    stock_id = info.get("stockId") or hkex_stock_id(code)
    if not stock_id:
        raise ValueError(f"hkex_stock_not_found:{code}")
    today = dt.datetime.now(BEIJING_TZ).date()
    from_date = today - dt.timedelta(days=int(info.get("days", "45") or 45))
    params = {
        "sortDir": "0",
        "sortByOptions": "DateTime",
        "category": "0",
        "market": "SEHK",
        "stockId": stock_id,
        "documentType": "-1",
        "fromDate": from_date.strftime("%Y%m%d"),
        "toDate": today.strftime("%Y%m%d"),
        "title": "",
    }
    resp = requests.get(
        "https://www1.hkexnews.hk/search/titleSearchServlet.do",
        params=params,
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www1.hkexnews.hk/search/titlesearch.xhtml"},
        timeout=20,
    )
    resp.raise_for_status()
    payload = resp.json()
    if not isinstance(payload, dict) or "result" not in payload:
        raise ValueError("hkex_announcements_invalid_response")
    raw_rows = payload["result"]
    try:
        rows = json.loads(raw_rows) if isinstance(raw_rows, str) else raw_rows
    except json.JSONDecodeError as exc:
        raise ValueError("hkex_announcements_invalid_response") from exc
    if not isinstance(rows, list):
        raise ValueError("hkex_announcements_invalid_response")
    items: list[dict[str, str]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = html.unescape(strip_tags(row.get("TITLE", "")))
        long_text = html.unescape(strip_tags(row.get("LONG_TEXT", "") or row.get("SHORT_TEXT", "")))
        file_link = row.get("FILE_LINK", "")
        if not title or not file_link:
            continue
        url = urllib.parse.urljoin("https://www1.hkexnews.hk", file_link)
        published_at = parse_hkex_datetime(row.get("DATE_TIME", ""))
        summary = f"HKEX announcement: {long_text or title}"
        items.append({"title": title, "url": url, "summary": summary, "published_at": published_at})
        if len(items) >= max_items:
            break
    return items
