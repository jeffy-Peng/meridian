from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from meridian import db as meridian_db  # noqa: E402
from meridian import queries as meridian_queries  # noqa: E402


TARGET = ROOT / "public" / "bootstrap.json"


def build_bootstrap() -> dict[str, object]:
    meridian_db.DB_PATH = ROOT / "radar.db"
    return meridian_queries.api_runtime_bootstrap()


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
