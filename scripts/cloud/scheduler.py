from __future__ import annotations

import argparse
from email.message import EmailMessage
import json
import os
import smtplib
import ssl
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

STATE_FILE = Path(os.getenv("MERIDIAN_SCHEDULER_STATE", "/state/scheduler-health.json"))
WECHAT_ALERT_STATE_FILE = Path(os.getenv("MERIDIAN_WECHAT_ALERT_STATE", "/state/wechat-alert-state.json"))


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def write_state(payload: dict[str, object], target: Path | None = None) -> None:
    destination = target or STATE_FILE
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(destination)


def _smtp_configured() -> bool:
    return all(
        os.getenv(key, "").strip()
        for key in ("FEEDBACK_SMTP_HOST", "FEEDBACK_SMTP_USER", "FEEDBACK_SMTP_PASSWORD", "FEEDBACK_TO_EMAIL")
    )


def _send_alert_email(subject: str, body: str) -> None:
    host = os.environ["FEEDBACK_SMTP_HOST"].strip()
    port = int(os.getenv("FEEDBACK_SMTP_PORT", "465"))
    username = os.environ["FEEDBACK_SMTP_USER"].strip()
    password = os.environ["FEEDBACK_SMTP_PASSWORD"]
    if host.lower() == "smtp.gmail.com":
        password = "".join(password.split())
    recipient = os.environ["FEEDBACK_TO_EMAIL"].strip()
    sender = os.getenv("FEEDBACK_FROM_EMAIL", username).strip()

    mail = EmailMessage()
    mail["Subject"] = subject
    mail["From"] = sender
    mail["To"] = recipient
    mail.set_content(body)

    context = ssl.create_default_context()
    use_ssl = os.getenv("FEEDBACK_SMTP_SSL", "1").lower() not in {"0", "false", "no"}
    if use_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=15, context=context) as smtp:
            smtp.login(username, password)
            smtp.send_message(mail)
        return
    with smtplib.SMTP(host, port, timeout=15) as smtp:
        smtp.starttls(context=context)
        smtp.login(username, password)
        smtp.send_message(mail)


def maybe_notify_wechat_logout(status_provider=None, email_sender=None) -> str:
    if not os.getenv("WECHAT_WERSS_BASE_URL", "").strip() or not _smtp_configured():
        return "unconfigured"
    if status_provider is None:
        from meridian import wechat as meridian_wechat
        status_provider = lambda: meridian_wechat.werss_capability_status(force=True)
    if email_sender is None:
        email_sender = _send_alert_email

    status = status_provider() or {}
    code = str(status.get("code") or "")
    now = time.time()
    previous: dict[str, object] = {}
    if WECHAT_ALERT_STATE_FILE.is_file():
        try:
            previous = json.loads(WECHAT_ALERT_STATE_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = {}

    if status.get("wechat_login"):
        if previous.get("active"):
            write_state({"active": False, "recovered_at": iso_now(), "last_code": code}, WECHAT_ALERT_STATE_FILE)
        return "ok"

    if code != "wechat_not_logged_in":
        return "ignored"

    cooldown = max(300, int(os.getenv("MERIDIAN_WECHAT_ALERT_COOLDOWN_SECONDS", "86400")))
    last_sent = float(previous.get("last_sent_ts") or 0.0)
    if previous.get("active") and (now - last_sent) < cooldown:
        return "suppressed"

    email_sender(
        "Meridian 提醒：WeRSS 微信登录态已过期，请重新扫码",
        (
            "Meridian 云端调度器检测到 WeRSS 的微信公众平台登录已失效（wechat_not_logged_in），"
            "当前 15 个核心企业公众号将暂停更新。\n\n"
            "恢复步骤：\n"
            "1. 在本机开启 SSH 隧道映射云端内网 WeRSS 端口（8001）。\n"
            "2. 浏览器访问 http://127.0.0.1:8001 登录 WeRSS 后台并重新微信扫码。\n"
            "3. 扫码完成后，下一次每小时调度会自动恢复采集并清除告警。\n"
        ),
    )
    write_state(
        {"active": True, "last_sent_ts": now, "last_sent_at": iso_now(), "last_code": code},
        WECHAT_ALERT_STATE_FILE,
    )
    return "sent"


def run_once() -> bool:
    started_at = iso_now()
    write_state({"status": "running", "started_at": started_at, "finished_at": None, "error": None})
    try:
        subprocess.run([sys.executable, "app.py", "--refresh"], check=True)
        subprocess.run(
            [
                sys.executable,
                "app.py",
                "--enrich",
                "--enrich-limit",
                os.getenv("MERIDIAN_ENRICH_LIMIT", "30"),
                "--enrich-workers",
                os.getenv("MERIDIAN_ENRICH_WORKERS", "4"),
            ],
            check=True,
        )
    except subprocess.CalledProcessError as exc:
        write_state(
            {
                "status": "error",
                "started_at": started_at,
                "finished_at": iso_now(),
                "error": f"pipeline_exit_{exc.returncode}",
            }
        )
        return False
    try:
        maybe_notify_wechat_logout()
    except Exception as exc:
        sys.stderr.write(f"[scheduler] WeChat logout alert skipped: {type(exc).__name__}\n")
    write_state({"status": "ok", "started_at": started_at, "finished_at": iso_now(), "error": None})
    return True


def health_check() -> int:
    if not STATE_FILE.is_file():
        return 1
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 1
    interval = max(60, int(os.getenv("MERIDIAN_REFRESH_INTERVAL_SECONDS", "3600")))
    maximum_age = int(os.getenv("MERIDIAN_SCHEDULER_MAX_AGE_SECONDS", str(interval * 3 + 600)))
    age = time.time() - STATE_FILE.stat().st_mtime
    return 0 if state.get("status") in {"running", "ok"} and age <= maximum_age else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--health-check", action="store_true")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if args.health_check:
        return health_check()
    if args.once:
        return 0 if run_once() else 1

    interval = max(60, int(os.getenv("MERIDIAN_REFRESH_INTERVAL_SECONDS", "3600")))
    while True:
        started = time.monotonic()
        run_once()
        elapsed = time.monotonic() - started
        time.sleep(max(1, interval - elapsed))


if __name__ == "__main__":
    raise SystemExit(main())
