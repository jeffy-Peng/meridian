from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


STATE_FILE = Path(os.getenv("MERIDIAN_SCHEDULER_STATE", "/state/scheduler-health.json"))


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def write_state(payload: dict[str, object]) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = STATE_FILE.with_suffix(STATE_FILE.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(STATE_FILE)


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
