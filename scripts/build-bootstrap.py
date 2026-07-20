from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app  # noqa: E402


TARGET = ROOT / "public" / "bootstrap.json"


def build_bootstrap() -> dict[str, object]:
    app.DB_PATH = ROOT / "radar.db"
    return {
        "overview": app.api_overview(),
        "hot_topics": app.api_events({
            "mode": ["selected"],
            "sort": ["hot"],
            "day": ["today"],
            "page": ["1"],
            "page_size": ["5"],
        }),
        "events": app.api_events({
            "mode": ["selected"],
            "sort": ["time"],
            "page": ["1"],
            "page_size": ["20"],
        }),
    }


def main() -> None:
    payload = build_bootstrap()
    temporary = TARGET.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    os.replace(temporary, TARGET)
    print(f"[radar] Built {TARGET.name} ({TARGET.stat().st_size} bytes).")


if __name__ == "__main__":
    main()
