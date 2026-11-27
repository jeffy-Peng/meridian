"""Pure text, date, URL, hashing, and similarity primitives for Meridian."""
from __future__ import annotations

import datetime as dt
import email.utils
import hashlib
import html
import re
import urllib.parse
from functools import lru_cache
from typing import Any

from meridian.domain import DATA_STALE_AFTER_HOURS


BEIJING_TZ = dt.timezone(dt.timedelta(hours=8))


def iso_now(hours_ago: int = 0) -> str:
    value = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours_ago)
    return value.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def beijing_today() -> str:
    return dt.datetime.now(dt.timezone.utc).astimezone(BEIJING_TZ).strftime("%Y-%m-%d")


def data_freshness(finished_at: str | None, now: dt.datetime | None = None) -> dict[str, Any]:
    current = now or dt.datetime.now(dt.timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=dt.timezone.utc)
    try:
        refreshed = dt.datetime.fromisoformat((finished_at or "").replace("Z", "+00:00"))
        if refreshed.tzinfo is None:
            refreshed = refreshed.replace(tzinfo=dt.timezone.utc)
        age_hours = max(0.0, (current.astimezone(dt.timezone.utc) - refreshed.astimezone(dt.timezone.utc)).total_seconds() / 3600)
    except (TypeError, ValueError):
        age_hours = None
    return {
        "refreshed_at": finished_at or None,
        "age_hours": round(age_hours, 1) if age_hours is not None else None,
        "stale_after_hours": DATA_STALE_AFTER_HOURS,
        "is_stale": age_hours is None or age_hours > DATA_STALE_AFTER_HOURS,
    }


def parse_date(value: str | None) -> str:
    if not value:
        return iso_now()
    value = value.strip()
    if not value:
        return iso_now()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}Z?", value):
            clean_date = value.rstrip("Z")
            parsed = dt.datetime.fromisoformat(f"{clean_date}T00:00:00+00:00")
            return parsed.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        iso_value = value.replace("Z", "+00:00")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", iso_value):
            iso_value = f"{iso_value}T00:00:00+00:00"
        parsed = dt.datetime.fromisoformat(iso_value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    except Exception:
        pass
    for fmt in ("%B %d, %Y", "%b %d, %Y"):
        try:
            parsed = dt.datetime.strptime(value, fmt).replace(tzinfo=dt.timezone.utc)
            return parsed.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        except Exception:
            pass
    try:
        parsed = email.utils.parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    except Exception:
        return iso_now()


def parse_date_metadata(value: str | None) -> tuple[str, str]:
    raw = str(value or "").strip()
    if not raw:
        return iso_now(), "unknown"
    has_time = bool(re.search(r"(?:T|\s)\d{1,2}:\d{2}|\d{1,2}:\d{2}:\d{2}", raw))
    return parse_date(raw), "datetime" if has_time else "date"


def value_has_clock_time(value: str) -> bool:
    return bool(re.search(r"(?i)(?:T|\s)\d{1,2}:\d{2}", value or ""))


def _beijing_day(value: str) -> str | None:
    try:
        parsed = dt.datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(BEIJING_TZ).date().isoformat()
    except (TypeError, ValueError):
        return None


def event_day_from_iso(value: str) -> str:
    return _beijing_day(value) or dt.datetime.now(BEIJING_TZ).date().isoformat()


def local_event_day(value: str) -> str:
    return _beijing_day(value) or "unknown"


@lru_cache(maxsize=512)
def term_pattern(needle: str) -> re.Pattern[str] | None:
    if re.search(r"[\u4e00-\u9fff]", needle):
        return None
    pattern = re.escape(needle).replace(r"\ ", r"\s+")
    return re.compile(rf"(?<![A-Za-z0-9]){pattern}(?![A-Za-z0-9])", flags=re.IGNORECASE)


def contains_term(text: str, term: str) -> bool:
    """Match ASCII terms on token boundaries and CJK phrases as substrings."""
    value = str(text or "")
    needle = str(term or "").strip()
    if not value or not needle:
        return False
    pattern = term_pattern(needle)
    if pattern is None:
        return needle.lower() in value.lower()
    return bool(pattern.search(value))


def contains_any(text: str, terms: list[str] | tuple[str, ...]) -> bool:
    return any(contains_term(text, term) for term in terms)


def strip_tags(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", value or "")
    value = html.unescape(value)
    return re.sub(r"\s+", " ", value).strip()


def has_cjk(value: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", value or ""))


def compact_text(value: str, limit: int = 260) -> str:
    value = re.sub(r"\s+", " ", value or "").strip()
    if len(value) <= limit:
        return value
    return value[:limit].rstrip() + "..."


def stable_hash(value: str) -> str:
    return hashlib.sha256((value or "").encode("utf-8", errors="ignore")).hexdigest()


def canonicalize_url(url: str) -> str:
    parsed = urllib.parse.urlsplit((url or "").strip())
    if not parsed.scheme or not parsed.netloc:
        return (url or "").strip()
    drop_prefixes = ("utm_",)
    drop_names = {
        "spm", "from", "share", "share_token", "shareid", "fbclid", "gclid",
        "yclid", "igshid", "ref", "ref_src", "source", "rss", "output",
    }
    query = []
    for key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True):
        lowered = key.lower()
        if lowered in drop_names or any(lowered.startswith(prefix) for prefix in drop_prefixes):
            continue
        query.append((key, value))
    path = parsed.path.rstrip("/") or "/"
    return urllib.parse.urlunsplit(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            path,
            urllib.parse.urlencode(query, doseq=True),
            "",
        )
    )


def parse_compact_source_url(url: str) -> dict[str, str]:
    parsed = urllib.parse.urlparse(url or "")
    values = {"scheme": parsed.scheme, "id": parsed.netloc or parsed.path.lstrip("/")}
    values.update({key: value[-1] for key, value in urllib.parse.parse_qs(parsed.query).items() if value})
    return values


def slug_text(value: str) -> str:
    cleaned = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "-", value or "").strip("-")
    return cleaned[:80] or stable_hash(value)[:12]


def normalize_for_match(value: str) -> str:
    value = html.unescape(value or "").lower()
    value = re.sub(r"https?://\S+", " ", value)
    value = re.sub(r"[\W_]+", " ", value, flags=re.UNICODE)
    return re.sub(r"\s+", " ", value).strip()


def text_tokens(value: str) -> set[str]:
    normalized = normalize_for_match(value)
    tokens = set(re.findall(r"[a-z0-9]{2,}|[\u4e00-\u9fff]{2,}", normalized))
    stop = {
        "the", "and", "for", "with", "from", "into", "this", "that", "will",
        "company", "announces", "announced", "update", "news", "latest",
    }
    return {token for token in tokens if token not in stop}


def token_similarity(left: str, right: str) -> float:
    left_tokens = text_tokens(left)
    right_tokens = text_tokens(right)
    if not left_tokens or not right_tokens:
        return 0.0
    return len(left_tokens & right_tokens) / len(left_tokens | right_tokens)


def cjk_bigrams(value: str) -> set[str]:
    bigrams: set[str] = set()
    for characters in re.findall(r"[\u4e00-\u9fff]+", value or ""):
        bigrams.update(
            characters[index:index + 2]
            for index in range(len(characters) - 1)
        )
    return bigrams


def cjk_title_similarity(left: str, right: str) -> float:
    left_bigrams = cjk_bigrams(left)
    right_bigrams = cjk_bigrams(right)
    if min(len(left_bigrams), len(right_bigrams)) < 5:
        return 0.0
    return (2 * len(left_bigrams & right_bigrams)) / (len(left_bigrams) + len(right_bigrams))


def title_fingerprint(title: str) -> str:
    normalized = normalize_for_match(title)
    tokens = sorted(text_tokens(normalized))
    compact = " ".join(tokens[:24]) or normalized[:120]
    return stable_hash(compact)[:24]


def item_content_hash(title: str, summary: str) -> str:
    normalized = normalize_for_match(f"{title} {summary}")
    return stable_hash(normalized)[:32]


def build_event_key(company_id: str, event_type: str, published_at: str, title: str, summary: str) -> str:
    tokens = sorted(text_tokens(f"{title} {summary}"))
    topic = " ".join(tokens[:14]) or normalize_for_match(title)[:80]
    raw = "|".join([company_id, event_day_from_iso(published_at), event_type, topic])
    return stable_hash(raw)[:32]


def escape_like_term(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def query_int(
    query: dict[str, list[str]],
    key: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    try:
        value = int(query.get(key, [str(default)])[0] or default)
    except (TypeError, ValueError, OverflowError):
        value = default
    return min(maximum, max(minimum, value))
