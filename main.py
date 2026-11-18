from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import os
import re
import shutil
import smtplib
import sqlite3
import ssl
import sys
import tempfile
import threading
import time
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware


ROOT = Path(__file__).resolve().parent
_configured_runtime_db = os.getenv("BIGTECH_RADAR_DB_PATH", "").strip()
USE_BUNDLED_DB = os.getenv("VERCEL") == "1" and not _configured_runtime_db
RUNTIME_DB = Path(
    _configured_runtime_db
    or (ROOT / "radar.db" if USE_BUNDLED_DB else Path(tempfile.gettempdir()) / "bigtech_radar.db")
)
os.environ["BIGTECH_RADAR_DB_PATH"] = str(RUNTIME_DB)
if USE_BUNDLED_DB:
    os.environ["MERIDIAN_DB_READ_ONLY"] = "1"

import app as radar  # noqa: E402


api = FastAPI(title="Meridian API", docs_url=None, redoc_url=None, openapi_url=None)


def configured_allowed_hosts() -> list[str]:
    configured = [
        item.strip()
        for item in os.getenv("MERIDIAN_ALLOWED_HOSTS", "").split(",")
        if item.strip()
    ]
    defaults = ["meridian.jeffy.cc", "*.vercel.app", "localhost", "127.0.0.1", "testserver"]
    return list(dict.fromkeys([*configured, *defaults]))


api.add_middleware(TrustedHostMiddleware, allowed_hosts=configured_allowed_hosts())
_runtime_lock = threading.Lock()
_runtime_initialized = False
_feedback_lock = threading.Lock()
_request_attempts: dict[str, list[float]] = {}
_feedback_email_pattern = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
MAX_FEEDBACK_BODY_BYTES = 8192
EVENT_QUERY_KEYS = {
    "mode", "company", "region", "segment", "event_type", "event_group", "source_tier",
    "push_level", "q", "tag", "sort", "day", "date", "include_demo", "min_score", "page", "page_size",
}


class RuntimeDatabaseUnavailable(RuntimeError):
    pass


def validate_feedback_payload(payload: object) -> tuple[str, str, bool]:
    if not isinstance(payload, dict):
        raise ValueError("invalid_payload")
    email = str(payload.get("email", "")).strip()
    message = str(payload.get("message", "")).strip()
    is_bot = bool(str(payload.get("company", "")).strip())
    if any(ord(char) < 32 or ord(char) == 127 for char in email):
        raise ValueError("invalid_email")
    if any((ord(char) < 32 and char not in "\r\n\t") or ord(char) == 127 for char in message):
        raise ValueError("invalid_message")
    if not is_bot and (len(email) > 254 or not _feedback_email_pattern.fullmatch(email)):
        raise ValueError("invalid_email")
    if not is_bot and not 8 <= len(message) <= 2000:
        raise ValueError("invalid_message")
    return email, message, is_bot


def feedback_delivery_configured() -> bool:
    required = (
        "FEEDBACK_SMTP_HOST",
        "FEEDBACK_SMTP_USER",
        "FEEDBACK_SMTP_PASSWORD",
        "FEEDBACK_TO_EMAIL",
    )
    return all(os.getenv(name, "").strip() for name in required)


def feedback_smtp_password() -> str:
    password = os.environ["FEEDBACK_SMTP_PASSWORD"]
    if os.getenv("FEEDBACK_SMTP_HOST", "").strip().lower() == "smtp.gmail.com":
        return "".join(password.split())
    return password


def request_client_key(request: Request) -> str:
    address = request.client.host if request.client else "unknown"
    if os.getenv("VERCEL") == "1":
        forwarded = (
            request.headers.get("x-vercel-forwarded-for", "")
            or request.headers.get("x-forwarded-for", "")
        ).split(",", 1)[0].strip()
        if forwarded:
            address = forwarded
    try:
        address = str(ipaddress.ip_address(address))
    except ValueError:
        address = "unknown"
    return hashlib.sha256(address.encode("utf-8", "ignore")).hexdigest()


def rate_limit_allowed(key: str, limit: int, window_seconds: int) -> bool:
    return reserve_rate_limits(((key, limit, window_seconds, str(window_seconds)),)) is None


def reserve_rate_limits(checks: tuple[tuple[str, int, int, str], ...]) -> str | None:
    with _feedback_lock:
        now = time.monotonic()
        reservations = {}
        for key, limit, window, retry_after in checks:
            recent = [stamp for stamp in _request_attempts.get(key, []) if now - stamp < window]
            if len(recent) >= limit:
                return retry_after
            reservations[key] = [*recent, now]
        _request_attempts.update(reservations)
        if len(_request_attempts) > 4096:
            cutoff = now - 3600
            stale = [bucket for bucket, stamps in _request_attempts.items() if not stamps or max(stamps) < cutoff]
            for bucket in stale:
                _request_attempts.pop(bucket, None)
    return None


def same_origin_request(request: Request) -> bool:
    origin = request.headers.get("origin", "").strip()
    host = request.headers.get("host", "").strip().lower()
    if not origin or origin == "null" or not host:
        return False
    parsed = urlparse(origin)
    if parsed.username or parsed.password or parsed.scheme not in {"http", "https"}:
        return False
    if os.getenv("VERCEL") == "1" and parsed.scheme != "https":
        return False
    return parsed.netloc.lower() == host


async def read_json_body_limited(request: Request, max_bytes: int = MAX_FEEDBACK_BODY_BYTES) -> object:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise HTTPException(status_code=415, detail="json_required")
    try:
        content_length = int(request.headers.get("content-length", "0") or 0)
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid_content_length") from None
    if content_length < 0 or content_length > max_bytes:
        raise HTTPException(status_code=413, detail="payload_too_large")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > max_bytes:
            raise HTTPException(status_code=413, detail="payload_too_large")
    try:
        return json.loads(bytes(body))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="invalid_json") from None


def reject_unknown_query(request: Request, allowed: set[str]) -> None:
    if len(request.url.query) > 1024 or any(key not in allowed for key in request.query_params.keys()):
        raise HTTPException(status_code=400, detail="invalid_query")


def validate_date_path(value: str) -> str:
    if not re.fullmatch(r"20\d{2}-\d{2}-\d{2}", value or ""):
        raise HTTPException(status_code=404, detail="not_found")
    return value


def http_refresh_enabled() -> bool:
    return os.getenv("MERIDIAN_ENABLE_HTTP_REFRESH", "").strip().lower() in {"1", "true", "yes"}


def send_feedback_email(email: str, message: str) -> None:
    host = os.environ["FEEDBACK_SMTP_HOST"].strip()
    port = int(os.getenv("FEEDBACK_SMTP_PORT", "465"))
    username = os.environ["FEEDBACK_SMTP_USER"].strip()
    password = feedback_smtp_password()
    recipient = os.environ["FEEDBACK_TO_EMAIL"].strip()
    sender = os.getenv("FEEDBACK_FROM_EMAIL", username).strip()

    mail = EmailMessage()
    mail["Subject"] = "Meridian 用户反馈"
    mail["From"] = sender
    mail["To"] = recipient
    mail["Reply-To"] = email
    mail.set_content(f"用户邮箱：{email}\n\n反馈内容：\n{message}\n")

    context = ssl.create_default_context()
    use_ssl = os.getenv("FEEDBACK_SMTP_SSL", "1").lower() not in {"0", "false", "no"}
    if use_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=12, context=context) as smtp:
            smtp.login(username, password)
            smtp.send_message(mail)
        return
    with smtplib.SMTP(host, port, timeout=12) as smtp:
        smtp.starttls(context=context)
        smtp.login(username, password)
        smtp.send_message(mail)


def ensure_runtime_db() -> None:
    global _runtime_initialized
    if _runtime_initialized:
        return
    with _runtime_lock:
        if _runtime_initialized:
            return
        if USE_BUNDLED_DB:
            if not radar.DB_PATH.is_file():
                raise RuntimeDatabaseUnavailable("bundled database snapshot is missing")
            try:
                with radar.connect() as conn:
                    conn.execute("SELECT 1 FROM events LIMIT 1").fetchone()
            except sqlite3.Error as exc:
                raise RuntimeDatabaseUnavailable("bundled database snapshot is invalid") from exc
            _runtime_initialized = True
            return
        if os.getenv("MERIDIAN_DB_READ_ONLY") == "1":
            if not radar.DB_PATH.is_file():
                raise RuntimeDatabaseUnavailable("runtime database is missing")
            try:
                with radar.connect() as conn:
                    conn.execute("SELECT 1 FROM events LIMIT 1").fetchone()
            except sqlite3.Error as exc:
                raise RuntimeDatabaseUnavailable("runtime database is invalid") from exc
            _runtime_initialized = True
            return
        bundled_db = ROOT / "radar.db"
        if bundled_db.exists() and radar.DB_PATH.resolve() != bundled_db.resolve():
            radar.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                dir=radar.DB_PATH.parent,
                prefix="meridian-db-",
                suffix=".tmp",
                delete=False,
            ) as handle:
                temporary = Path(handle.name)
            try:
                shutil.copyfile(bundled_db, temporary)
                os.replace(temporary, radar.DB_PATH)
            finally:
                temporary.unlink(missing_ok=True)
        radar.init_db()
        radar.sync_config()
        with radar.connect() as conn:
            count = conn.execute("SELECT COUNT(*) AS n FROM events").fetchone()["n"]
        if count == 0 and os.getenv("MERIDIAN_SEED_DEMO") == "1":
            radar.seed_demo_events()
        _runtime_initialized = True


@api.middleware("http")
async def prepare_runtime(request: Request, call_next):
    if request.url.path != "/health/live":
        try:
            ensure_runtime_db()
        except RuntimeDatabaseUnavailable:
            response = JSONResponse(
                {"detail": "runtime database unavailable"},
                status_code=503,
                headers={"Cache-Control": "no-store"},
            )
            for name, value in radar.SECURITY_HEADERS.items():
                response.headers[name] = value
            return response
    response = await call_next(request)
    for name, value in radar.SECURITY_HEADERS.items():
        response.headers[name] = value
    if request.url.path == "/" or request.url.path.endswith(".html"):
        response.headers["Cache-Control"] = "no-store"
    elif request.url.path.endswith((".js", ".css")):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = (
            "public, max-age=0, s-maxage=60, stale-while-revalidate=300"
            if request.method == "GET" and response.status_code == 200
            else "no-store"
        )
        if response.status_code in {401, 403, 413, 429}:
            safe_path = re.sub(r"[^a-zA-Z0-9_./-]", "?", request.url.path)[:120]
            sys.stderr.write(
                f"[security] status={response.status_code} path={safe_path} "
                f"client={request_client_key(request)[:12]}\n"
            )
    elif request.url.path.startswith("/health/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@api.get("/health/live", include_in_schema=False)
def health_live():
    return JSONResponse({"status": "ok"})


@api.get("/health/ready", include_in_schema=False)
def health_ready():
    ensure_runtime_db()
    with radar.connect() as conn:
        conn.execute("SELECT 1").fetchone()
    return JSONResponse({"status": "ok"})


@api.get("/", include_in_schema=False)
def root():
    return RedirectResponse(url="/index.html", status_code=307)


@api.get("/api/overview")
def overview(request: Request):
    reject_unknown_query(request, set())
    return JSONResponse(radar.api_overview())


@api.get("/api/events")
def events(request: Request):
    reject_unknown_query(request, EVENT_QUERY_KEYS)
    query = dict(request.query_params.multi_items())
    parsed = {key: [value] for key, value in query.items()}
    return JSONResponse(radar.api_events(parsed))


@api.get("/api/daily")
def daily(request: Request):
    reject_unknown_query(request, {"date"})
    return JSONResponse(radar.api_daily(request.query_params.get("date", "")))


@api.get("/api/daily/{date_value}")
def daily_by_date(date_value: str, request: Request):
    reject_unknown_query(request, set())
    return JSONResponse(radar.api_daily(validate_date_path(date_value)))


@api.get("/api/dailies")
def dailies(request: Request):
    reject_unknown_query(request, {"limit"})
    query = {"limit": [request.query_params.get("limit", "14")]}
    return JSONResponse(radar.api_dailies(radar.query_int(query, "limit", 14, 1, 90)))


@api.get("/api/public/items")
def public_items(request: Request):
    reject_unknown_query(request, EVENT_QUERY_KEYS)
    query = dict(request.query_params.multi_items())
    parsed = {key: [value] for key, value in query.items()}
    return JSONResponse(radar.api_events(parsed))


@api.get("/api/public/daily")
def public_daily(request: Request):
    reject_unknown_query(request, {"date"})
    return JSONResponse(radar.api_daily(request.query_params.get("date", "")))


@api.get("/api/public/daily/{date_value}")
def public_daily_by_date(date_value: str, request: Request):
    reject_unknown_query(request, set())
    return JSONResponse(radar.api_daily(validate_date_path(date_value)))


@api.get("/api/public/dailies")
def public_dailies(request: Request):
    reject_unknown_query(request, {"limit"})
    query = {"limit": [request.query_params.get("limit", "14")]}
    return JSONResponse(radar.api_dailies(radar.query_int(query, "limit", 14, 1, 90)))


@api.get("/api/public/sources")
def public_sources(request: Request):
    reject_unknown_query(request, set())
    return JSONResponse(radar.api_sources())


@api.get("/api/companies")
def companies(request: Request):
    reject_unknown_query(request, set())
    return JSONResponse(radar.api_companies())


@api.get("/api/sources")
def sources(request: Request):
    reject_unknown_query(request, set())
    return JSONResponse(radar.api_sources())


@api.get("/api/status")
def status(request: Request):
    reject_unknown_query(request, set())
    return JSONResponse(radar.api_status())


@api.post("/api/refresh")
def refresh(request: Request):
    if not http_refresh_enabled() or not radar.configured_refresh_token():
        raise HTTPException(status_code=404, detail="not_found")
    client_key = request_client_key(request)
    if not rate_limit_allowed(f"refresh:{client_key}", 10, 600):
        raise HTTPException(status_code=429, detail="rate_limited", headers={"Retry-After": "600"})
    authorization = request.headers.get("Authorization", "")
    bearer = authorization[7:].strip() if authorization.lower().startswith("bearer ") else ""
    provided = request.headers.get("X-Meridian-Refresh-Token", "") or bearer
    if not radar.refresh_token_valid(provided):
        raise HTTPException(
            status_code=401,
            detail="unauthorized",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return JSONResponse(radar.refresh_sources())


@api.post("/api/feedback")
async def feedback(request: Request):
    if not same_origin_request(request):
        raise HTTPException(status_code=403, detail="origin_not_allowed")
    try:
        email, message, is_bot = validate_feedback_payload(await read_json_body_limited(request))
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="invalid_feedback") from None
    if is_bot:
        return JSONResponse({"ok": True})
    if not feedback_delivery_configured():
        raise HTTPException(status_code=503, detail="feedback_not_configured")
    client_key = request_client_key(request)
    duplicate_key = hashlib.sha256(f"{email.lower()}\0{message}".encode("utf-8", "ignore")).hexdigest()
    duplicate_window = 3600
    rate_checks = (
        ("feedback:global", 30, 600, "600"),
        (f"feedback:ip:{client_key}", 3, 900, "900"),
        (f"feedback:duplicate:{duplicate_key}", 1, duplicate_window, str(duplicate_window)),
    )
    retry_after = reserve_rate_limits(rate_checks)
    if retry_after:
        raise HTTPException(status_code=429, detail="feedback_rate_limited",
                            headers={"Retry-After": retry_after})
    try:
        await asyncio.to_thread(send_feedback_email, email, message)
    except (smtplib.SMTPAuthenticationError, smtplib.SMTPRecipientsRefused,
            smtplib.SMTPSenderRefused, smtplib.SMTPDataError, ConnectionRefusedError) as exc:
        # Definite rejection: preserve send-attempt quotas, permit a retry after one minute.
        with _feedback_lock:
            _request_attempts[f"feedback:duplicate:{duplicate_key}"] = [
                time.monotonic() - duplicate_window + 60
            ]
        detail = "feedback_smtp_auth_failed" if isinstance(exc, smtplib.SMTPAuthenticationError) else "feedback_delivery_failed"
        raise HTTPException(status_code=502, detail=detail) from None
    except (OSError, smtplib.SMTPException, ValueError):
        raise HTTPException(status_code=502, detail="feedback_delivery_failed") from None
    return JSONResponse({"ok": True})


app = api
