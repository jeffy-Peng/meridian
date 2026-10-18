from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DATA_ROOT = Path(os.getenv("MERIDIAN_DATA_ROOT", "/var/lib/meridian"))
BACKUP_ROOT = Path(os.getenv("MERIDIAN_BACKUP_ROOT", "/var/backups/meridian"))
RADAR_DB = DATA_ROOT / "db" / "radar.db"
WERSS_ROOT = DATA_ROOT / "werss"
WERSS_DB = WERSS_ROOT / "db.db"
FORMAT_VERSION = 1


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def sqlite_backup(source: Path, target: Path) -> None:
    if not source.is_file():
        raise FileNotFoundError(source)
    source_uri = f"{source.resolve().as_uri()}?mode=ro"
    source_conn = sqlite3.connect(source_uri, uri=True, timeout=10.0)
    target_conn = sqlite3.connect(target)
    try:
        source_conn.backup(target_conn)
        result = target_conn.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise RuntimeError(f"sqlite_integrity_check_failed:{source.name}:{result}")
    finally:
        target_conn.close()
        source_conn.close()


def database_counts(path: Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    conn = sqlite3.connect(path)
    try:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        for table in ("events", "raw_items", "sources", "refresh_runs"):
            if table in tables:
                counts[table] = int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    finally:
        conn.close()
    return counts


def safe_archive_name(name: str) -> None:
    path = Path(name)
    if path.is_absolute() or ".." in path.parts:
        raise RuntimeError(f"unsafe_backup_member:{name}")


def add_werss_files(staging: Path) -> None:
    if not WERSS_ROOT.is_dir():
        return
    target_root = staging / "werss-files"
    ignored = {"db.db", "db.db-wal", "db.db-shm", "db.db-journal"}
    for source in WERSS_ROOT.rglob("*"):
        if source.is_symlink() or not source.is_file() or source.name in ignored:
            continue
        relative = source.relative_to(WERSS_ROOT)
        target = target_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)


def build_manifest(staging: Path, backup_id: str) -> dict[str, Any]:
    files: dict[str, dict[str, Any]] = {}
    for path in sorted(staging.rglob("*")):
        if path.is_file() and path.name != "manifest.json":
            relative = path.relative_to(staging).as_posix()
            files[relative] = {"sha256": sha256_file(path), "bytes": path.stat().st_size}
    return {
        "format_version": FORMAT_VERSION,
        "backup_id": backup_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "app_release": os.getenv("MERIDIAN_RELEASE", "unknown"),
        "radar_counts": database_counts(staging / "radar.db"),
        "files": files,
    }


def create_backup() -> Path:
    BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
    backup_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    final_path = BACKUP_ROOT / f"meridian-{backup_id}.tar.gz"
    if final_path.exists():
        raise FileExistsError(final_path)
    with tempfile.TemporaryDirectory(prefix="meridian-backup-", dir=BACKUP_ROOT) as temp_dir:
        staging = Path(temp_dir)
        sqlite_backup(RADAR_DB, staging / "radar.db")
        if WERSS_DB.is_file():
            sqlite_backup(WERSS_DB, staging / "werss.db")
        add_werss_files(staging)
        manifest = build_manifest(staging, backup_id)
        (staging / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temporary_archive = final_path.with_suffix(final_path.suffix + ".tmp")
        with tarfile.open(temporary_archive, "w:gz") as archive:
            for path in sorted(staging.rglob("*")):
                if path.is_file():
                    archive.add(path, arcname=path.relative_to(staging).as_posix(), recursive=False)
        temporary_archive.replace(final_path)
    os.chmod(final_path, 0o600)
    verify_backup(final_path)
    return final_path


def extract_verified(archive_path: Path, destination: Path) -> dict[str, Any]:
    with tarfile.open(archive_path, "r:gz") as archive:
        members = archive.getmembers()
        for member in members:
            safe_archive_name(member.name)
            if not member.isfile() and not member.isdir():
                raise RuntimeError(f"unsupported_backup_member:{member.name}")
        archive.extractall(destination, members=members, filter="data")
    manifest_path = destination / "manifest.json"
    if not manifest_path.is_file():
        raise RuntimeError("backup_manifest_missing")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if int(manifest.get("format_version") or 0) != FORMAT_VERSION:
        raise RuntimeError("unsupported_backup_format")
    files = manifest.get("files")
    if not isinstance(files, dict):
        raise RuntimeError("backup_file_manifest_invalid")
    for name, metadata in files.items():
        safe_archive_name(name)
        path = destination / name
        if not path.is_file() or sha256_file(path) != metadata.get("sha256"):
            raise RuntimeError(f"backup_hash_mismatch:{name}")
    for database in (destination / "radar.db", destination / "werss.db"):
        if database.is_file():
            conn = sqlite3.connect(database)
            try:
                result = conn.execute("PRAGMA integrity_check").fetchone()[0]
                if result != "ok":
                    raise RuntimeError(f"backup_database_invalid:{database.name}")
            finally:
                conn.close()
    return manifest


def verify_backup(archive_path: Path) -> dict[str, Any]:
    if not archive_path.is_file():
        raise FileNotFoundError(archive_path)
    with tempfile.TemporaryDirectory(prefix="meridian-verify-") as temp_dir:
        return extract_verified(archive_path, Path(temp_dir))


def atomic_restore(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".restore-tmp")
    shutil.copy2(source, temporary)
    temporary.replace(target)
    for suffix in ("-wal", "-shm", "-journal"):
        target.with_name(target.name + suffix).unlink(missing_ok=True)


def restore_backup(archive_path: Path, confirmed: bool) -> dict[str, Any]:
    if not confirmed:
        raise RuntimeError("restore_requires_--confirm")
    with tempfile.TemporaryDirectory(prefix="meridian-restore-") as temp_dir:
        staging = Path(temp_dir)
        manifest = extract_verified(archive_path, staging)
        atomic_restore(staging / "radar.db", RADAR_DB)
        if (staging / "werss.db").is_file():
            atomic_restore(staging / "werss.db", WERSS_DB)
        files_root = staging / "werss-files"
        if files_root.is_dir():
            for source in files_root.rglob("*"):
                if source.is_file():
                    target = WERSS_ROOT / source.relative_to(files_root)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, target)
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("backup")
    verify_parser = subparsers.add_parser("verify")
    verify_parser.add_argument("archive", type=Path)
    restore_parser = subparsers.add_parser("restore")
    restore_parser.add_argument("archive", type=Path)
    restore_parser.add_argument("--confirm", action="store_true")
    args = parser.parse_args()

    if args.command == "backup":
        path = create_backup()
        print(json.dumps({"status": "ok", "backup": str(path)}, ensure_ascii=False))
        return 0
    if args.command == "verify":
        manifest = verify_backup(args.archive)
        print(json.dumps({"status": "ok", "manifest": manifest}, ensure_ascii=False))
        return 0
    manifest = restore_backup(args.archive, args.confirm)
    print(json.dumps({"status": "ok", "manifest": manifest}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
