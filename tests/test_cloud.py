from __future__ import annotations

import io
import json
import os
import sqlite3
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app
import main
from fastapi.testclient import TestClient
from meridian import db as meridian_db
from scripts.cloud import scheduler, storage


class CloudApiTests(unittest.TestCase):
    def test_cloud_status_reports_the_external_scheduler(self):
        with patch.dict(
            os.environ,
            {"MERIDIAN_CLOUD_MODE": "1", "MERIDIAN_REFRESH_INTERVAL_SECONDS": "3600"},
            clear=False,
        ):
            status, dependency = app.deployment_refresh_status()
        self.assertTrue(status["auto_refresh_enabled"])
        self.assertEqual(status["refresh_interval_minutes"], 60)
        self.assertIn("云端调度器每 60 分钟", dependency)

    def test_liveness_does_not_require_a_database(self):
        client = TestClient(main.api, raise_server_exceptions=False)
        with patch.object(main, "ensure_runtime_db", side_effect=RuntimeError("missing")) as ensure:
            response = client.get("/health/live")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})
        ensure.assert_not_called()

    def test_missing_snapshot_returns_a_retryable_service_response(self):
        client = TestClient(main.api, raise_server_exceptions=False)
        with patch.object(
            main,
            "ensure_runtime_db",
            side_effect=main.RuntimeDatabaseUnavailable("missing"),
        ):
            response = client.get("/api/overview")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": "runtime database unavailable"})
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")

    def test_invalid_read_only_snapshot_returns_service_unavailable(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "radar.db"
            db_path.touch()
            with patch.object(meridian_db, "DB_PATH", db_path), patch.object(
                main, "_runtime_initialized", False
            ), patch.dict(
                os.environ, {"MERIDIAN_DB_READ_ONLY": "1"}, clear=False
            ):
                response = TestClient(main.api, raise_server_exceptions=False).get("/api/overview")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": "runtime database unavailable"})

    def test_readiness_opens_the_persistent_database(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "radar.db"
            with patch.object(meridian_db, "DB_PATH", db_path):
                app.init_db()
                with patch.dict(os.environ, {"MERIDIAN_DB_READ_ONLY": "1"}, clear=False), patch.object(
                    main, "_runtime_initialized", False
                ):
                    response = TestClient(main.api).get("/health/ready")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})


class CloudStorageTests(unittest.TestCase):
    def configured_storage(self, root: Path):
        data_root = root / "data"
        backup_root = root / "backups"
        return patch.multiple(
            storage,
            DATA_ROOT=data_root,
            BACKUP_ROOT=backup_root,
            RADAR_DB=data_root / "db" / "radar.db",
            WERSS_ROOT=data_root / "werss",
            WERSS_DB=data_root / "werss" / "db.db",
        )

    def test_backup_verify_and_restore_round_trip(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            with self.configured_storage(root), patch.object(meridian_db, "DB_PATH", storage.RADAR_DB):
                storage.RADAR_DB.parent.mkdir(parents=True)
                storage.WERSS_ROOT.mkdir(parents=True)
                app.init_db()
                with app.connect() as conn:
                    conn.execute(
                        "INSERT INTO companies(id, name, aliases_json, themes_json) VALUES (?, ?, '[]', '[]')",
                        ("test", "Test"),
                    )
                conn = sqlite3.connect(storage.WERSS_DB)
                try:
                    conn.execute("CREATE TABLE account(id INTEGER PRIMARY KEY, name TEXT)")
                    conn.execute("INSERT INTO account(name) VALUES ('official')")
                    conn.commit()
                finally:
                    conn.close()
                (storage.WERSS_ROOT / "settings.json").write_text('{"enabled":true}', encoding="utf-8")

                archive = storage.create_backup()
                manifest = storage.verify_backup(archive)
                self.assertEqual(manifest["radar_counts"]["sources"], 0)
                self.assertIn("radar.db", manifest["files"])
                self.assertIn("werss.db", manifest["files"])

                with app.connect() as conn:
                    conn.execute("DELETE FROM companies")
                conn = sqlite3.connect(storage.WERSS_DB)
                try:
                    conn.execute("DELETE FROM account")
                    conn.commit()
                finally:
                    conn.close()
                storage.restore_backup(archive, confirmed=True)

                with app.connect() as conn:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0], 1)
                conn = sqlite3.connect(storage.WERSS_DB)
                try:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM account").fetchone()[0], 1)
                finally:
                    conn.close()
                self.assertEqual(
                    (storage.WERSS_ROOT / "settings.json").read_text(encoding="utf-8"),
                    '{"enabled":true}',
                )

    def test_restore_requires_confirmation(self):
        with self.assertRaisesRegex(RuntimeError, "restore_requires"):
            storage.restore_backup(Path("missing.tar.gz"), confirmed=False)

    def test_verify_rejects_archive_traversal(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            archive_path = Path(temp_dir) / "unsafe.tar.gz"
            payload = b"bad"
            with tarfile.open(archive_path, "w:gz") as archive:
                member = tarfile.TarInfo("../escape")
                member.size = len(payload)
                archive.addfile(member, io.BytesIO(payload))
            with self.assertRaisesRegex(RuntimeError, "unsafe_backup_member"):
                storage.verify_backup(archive_path)


class CloudSchedulerTests(unittest.TestCase):
    def test_scheduler_health_requires_recent_success_or_active_run(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            state_file = Path(temp_dir) / "health.json"
            with patch.object(scheduler, "STATE_FILE", state_file), patch.dict(
                os.environ,
                {"MERIDIAN_REFRESH_INTERVAL_SECONDS": "60", "MERIDIAN_SCHEDULER_MAX_AGE_SECONDS": "120"},
                clear=False,
            ):
                scheduler.write_state({"status": "ok"})
                self.assertEqual(scheduler.health_check(), 0)
                scheduler.write_state({"status": "error"})
                self.assertEqual(scheduler.health_check(), 1)
                scheduler.write_state({"status": "running"})
                os.utime(state_file, (state_file.stat().st_atime, state_file.stat().st_mtime - 121))
                self.assertEqual(scheduler.health_check(), 1)

    def test_scheduler_state_is_valid_json(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            state_file = Path(temp_dir) / "health.json"
            with patch.object(scheduler, "STATE_FILE", state_file):
                scheduler.write_state({"status": "ok", "finished_at": "now"})
                self.assertEqual(json.loads(state_file.read_text(encoding="utf-8"))["status"], "ok")

    def test_scheduler_wechat_logout_alert_throttles_and_resets_on_recovery(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            alert_file = Path(temp_dir) / "wechat-alert.json"
            sent: list[tuple[str, str]] = []
            env = {
                "WECHAT_WERSS_BASE_URL": "http://werss:8001",
                "FEEDBACK_SMTP_HOST": "smtp.gmail.com",
                "FEEDBACK_SMTP_USER": "user@example.com",
                "FEEDBACK_SMTP_PASSWORD": "secret",
                "FEEDBACK_TO_EMAIL": "user@example.com",
                "MERIDIAN_WECHAT_ALERT_COOLDOWN_SECONDS": "86400",
            }
            with patch.object(scheduler, "WECHAT_ALERT_STATE_FILE", alert_file), patch.dict(
                os.environ, env, clear=False
            ):
                first = scheduler.maybe_notify_wechat_logout(
                    status_provider=lambda: {"code": "wechat_not_logged_in", "wechat_login": False},
                    email_sender=lambda subject, body: sent.append((subject, body)),
                )
                second = scheduler.maybe_notify_wechat_logout(
                    status_provider=lambda: {"code": "wechat_not_logged_in", "wechat_login": False},
                    email_sender=lambda subject, body: sent.append((subject, body)),
                )
                recovered = scheduler.maybe_notify_wechat_logout(
                    status_provider=lambda: {"code": "ready", "wechat_login": True},
                    email_sender=lambda subject, body: sent.append((subject, body)),
                )
                third = scheduler.maybe_notify_wechat_logout(
                    status_provider=lambda: {"code": "wechat_not_logged_in", "wechat_login": False},
                    email_sender=lambda subject, body: sent.append((subject, body)),
                )
            self.assertEqual((first, second, recovered, third), ("sent", "suppressed", "ok", "sent"))
            self.assertEqual(len(sent), 2)


class CloudComposeTests(unittest.TestCase):
    def test_cloud_static_assets_use_versioned_cache_headers(self):
        caddyfile = (app.ROOT / "deploy" / "cloud" / "Caddyfile").read_text(encoding="utf-8")
        self.assertIn("/company-logos/*", caddyfile)
        self.assertIn('header @immutable Cache-Control "public, max-age=31536000, immutable"', caddyfile)
        self.assertIn('header @bootstrap Cache-Control "no-store"', caddyfile)

    def test_werss_healthcheck_uses_the_image_python_binary(self):
        compose = (app.ROOT / "deploy" / "cloud" / "compose.wechat.yaml").read_text(encoding="utf-8")
        self.assertIn('["CMD", "python3", "-c"', compose)

    def test_offline_werss_digest_is_recognized(self):
        ops = (app.ROOT / "deploy" / "cloud" / "ops.sh").read_text(encoding="utf-8")
        self.assertIn("(.+@)?sha256:", ops)

    def test_release_ops_reuses_the_current_release_image(self):
        ops = (app.ROOT / "deploy" / "cloud" / "ops.sh").read_text(encoding="utf-8")
        self.assertIn('cd -P -- "$(dirname -- "$0")/../.." && pwd -P', ops)
        self.assertIn('/opt/meridian/releases/*) DEFAULT_IMAGE_TAG=$(basename "$PROJECT_ROOT")', ops)

    def test_backup_manifest_records_the_release_image(self):
        compose = (app.ROOT / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn("MERIDIAN_RELEASE: ${MERIDIAN_IMAGE_TAG:-local}", compose)

    def test_backup_flushes_werss_redis_state(self):
        ops = (app.ROOT / "deploy" / "cloud" / "ops.sh").read_text(encoding="utf-8")
        self.assertIn("compose exec -T werss python3 -c", ops)
        self.assertIn("SAVE\\r\\n", ops)


if __name__ == "__main__":
    unittest.main()
