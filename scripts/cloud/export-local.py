from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.cloud import storage


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create one verified migration archive from local Meridian and WeRSS data."
    )
    parser.add_argument("--radar-db", required=True, type=Path)
    parser.add_argument("--werss-root", required=True, type=Path)
    parser.add_argument("--backup-root", required=True, type=Path)
    args = parser.parse_args()

    radar_db = args.radar_db.resolve(strict=True)
    werss_root = args.werss_root.resolve(strict=True)
    if not werss_root.is_dir():
        raise NotADirectoryError(werss_root)
    werss_db = werss_root / "db.db"
    if not werss_db.is_file():
        raise FileNotFoundError(werss_db)

    storage.BACKUP_ROOT = args.backup_root.resolve()
    storage.RADAR_DB = radar_db
    storage.WERSS_ROOT = werss_root
    storage.WERSS_DB = werss_db
    archive = storage.create_backup()
    print(archive)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
