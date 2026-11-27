"""Local development HTTP server, static-path confinement, and shared refresh-token/cache helpers."""
from __future__ import annotations

import json
import os
import secrets
import sys
import threading
import time
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping

from meridian import db, pipeline, queries
from meridian.domain import SECURITY_HEADERS, STATIC_DIR
from meridian.text import iso_now, query_int


def configured_refresh_token() -> str:
    return os.getenv("MERIDIAN_REFRESH_TOKEN", "").strip()


def extract_refresh_token(headers: Mapping[str, str]) -> str:
    authorization = headers.get("Authorization", "") or headers.get("authorization", "")
    bearer = authorization[7:].strip() if authorization.lower().startswith("bearer ") else ""
    return (
        headers.get("X-Meridian-Refresh-Token", "")
        or headers.get("x-meridian-refresh-token", "")
        or bearer
    )


def refresh_token_valid(provided: str) -> bool:
    expected = configured_refresh_token()
    return bool(expected and provided and secrets.compare_digest(expected, provided))


def static_cache_control(path: str) -> str | None:
    if path == "/" or path.endswith(".html"):
        return "no-store"
    if path.endswith((".js", ".css")):
        return "public, max-age=31536000, immutable"
    return None


def safe_static_path(request_path: str) -> Path:
    root = STATIC_DIR.resolve()
    parsed = urllib.parse.urlparse(request_path)
    raw_path = urllib.parse.unquote(parsed.path)
    if raw_path == "/":
        return root / "index.html"
    try:
        target = (root / raw_path.lstrip("/")).resolve()
        target.relative_to(root)
        return target
    except (OSError, ValueError):
        return root / "__invalid_path__"


class RadarHandler(SimpleHTTPRequestHandler):
    def translate_path(self, path: str) -> str:
        return str(safe_static_path(path))

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        if parsed.path == "/bootstrap.json" and queries.decision_read_requested():
            self.send_json(queries.api_runtime_bootstrap())
            return
        if parsed.path == "/api/overview":
            self.send_json(queries.api_overview())
            return
        if parsed.path in {"/api/events", "/api/public/items"}:
            self.send_json(queries.api_events(query))
            return
        if parsed.path in {"/api/daily", "/api/public/daily"}:
            self.send_json(queries.api_daily(query.get("date", [""])[0]))
            return
        if parsed.path.startswith(("/api/daily/", "/api/public/daily/")):
            self.send_json(queries.api_daily(parsed.path.rsplit("/", 1)[-1]))
            return
        if parsed.path in {"/api/dailies", "/api/public/dailies"}:
            self.send_json(queries.api_dailies(query_int(query, "limit", 14, 1, 90)))
            return
        if parsed.path in {"/api/sources", "/api/public/sources"}:
            self.send_json(queries.api_sources())
            return
        if parsed.path == "/api/companies":
            self.send_json(queries.api_companies())
            return
        if parsed.path == "/api/wechat/accounts":
            self.send_json(queries.api_wechat_accounts())
            return
        if parsed.path == "/api/status":
            self.send_json(queries.api_status())
            return
        return super().do_GET()

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/refresh":
            if not configured_refresh_token():
                self.send_json({"error": "refresh_endpoint_disabled"}, status=503)
                return
            if not refresh_token_valid(extract_refresh_token(self.headers)):
                self.send_json({"error": "unauthorized"}, status=401)
                return
            self.send_json(pipeline.refresh_sources())
            return
        self.send_error(404)

    def send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        if not path.startswith("/api/"):
            cache_control = static_cache_control(path)
            if cache_control:
                self.send_header("Cache-Control", cache_control)
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        super().end_headers()

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("[radar] " + fmt % args + "\n")


def auto_refresh_loop(interval_minutes: int) -> None:
    while True:
        time.sleep(max(60, interval_minutes * 60))
        try:
            pipeline.refresh_sources()
        except Exception as exc:
            sys.stderr.write(f"[radar] auto refresh failed: {exc}\n")


def run_server(port: int, refresh_interval_minutes: int) -> None:
    db.init_db()
    db.sync_config()
    queries.SERVER_STATUS["started_at"] = iso_now()
    queries.SERVER_STATUS["auto_refresh_enabled"] = refresh_interval_minutes > 0
    queries.SERVER_STATUS["refresh_interval_minutes"] = refresh_interval_minutes
    if refresh_interval_minutes > 0:
        thread = threading.Thread(target=auto_refresh_loop, args=(refresh_interval_minutes,), daemon=True)
        thread.start()
    server = ThreadingHTTPServer(("127.0.0.1", port), RadarHandler)
    print(f"Meridian running at http://127.0.0.1:{port}")
    server.serve_forever()
