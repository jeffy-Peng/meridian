from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="microseconds")


def dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value) -> str:
    return hashlib.sha256(dump(value).encode("utf-8")).hexdigest()


def timestamp(value: str) -> str:
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp_timezone_required")
    return parsed.astimezone(dt.timezone.utc).isoformat(timespec="microseconds")


SCHEMA = """
CREATE TABLE IF NOT EXISTS company_identities (
 id TEXT PRIMARY KEY, names_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS observations (
 id INTEGER PRIMARY KEY, import_key TEXT UNIQUE NOT NULL, company_id TEXT NOT NULL,
 text TEXT NOT NULL, url TEXT NOT NULL, published_at TEXT NOT NULL, available_at TEXT NOT NULL,
 source_json TEXT NOT NULL, legacy_event_id INTEGER, content_hash TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS article_fetch_attempts (
 id INTEGER PRIMARY KEY, observation_id INTEGER NOT NULL REFERENCES observations(id),
 requested_url TEXT NOT NULL, resolved_url TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('success','failed')),
 error_code TEXT, article_observation_id INTEGER REFERENCES observations(id), body_hash TEXT,
 body_length INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
 id INTEGER PRIMARY KEY, company_id TEXT NOT NULL, created_at TEXT NOT NULL,
 current_fact_version_id INTEGER REFERENCES event_fact_versions(id),
 current_classification_id INTEGER REFERENCES event_classifications(id),
 current_importance_assessment_id INTEGER REFERENCES event_importance_assessments(id),
 current_evidence_assessment_id INTEGER REFERENCES event_evidence_assessments(id),
 current_publication_decision_id INTEGER REFERENCES publication_decisions(id)
);
CREATE TABLE IF NOT EXISTS event_fact_versions (
 id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id),
 facts_json TEXT NOT NULL, fact_hash TEXT NOT NULL, as_of_time TEXT NOT NULL,
 origin_observation_id INTEGER NOT NULL REFERENCES observations(id),
 previous_id INTEGER REFERENCES event_fact_versions(id), method TEXT NOT NULL DEFAULT 'model',
 actor TEXT NOT NULL DEFAULT 'system', reason TEXT NOT NULL DEFAULT '原始材料提取', created_at TEXT NOT NULL,
 UNIQUE(event_id, fact_hash)
);
CREATE TABLE IF NOT EXISTS event_observations (
 event_id INTEGER NOT NULL REFERENCES events(id), observation_id INTEGER NOT NULL REFERENCES observations(id),
 linked_at TEXT NOT NULL, PRIMARY KEY(event_id, observation_id)
);
CREATE TABLE IF NOT EXISTS event_observation_reviews (
 id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id),
 observation_id INTEGER NOT NULL REFERENCES observations(id),
 status TEXT NOT NULL CHECK(status IN ('included','excluded')), actor TEXT NOT NULL,
 reason TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS source_identity_reviews (
 id INTEGER PRIMARY KEY, observation_id INTEGER NOT NULL REFERENCES observations(id),
 profile_json TEXT NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS event_relations (
 id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id),
 target_event_id INTEGER NOT NULL REFERENCES events(id), relation TEXT NOT NULL,
 status TEXT NOT NULL, payload_json TEXT NOT NULL, run_id INTEGER REFERENCES model_runs(id),
 created_at TEXT NOT NULL, CHECK(event_id != target_event_id)
);
CREATE TABLE IF NOT EXISTS event_subject_reviews (
 id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id),
 fact_version_id INTEGER NOT NULL REFERENCES event_fact_versions(id),
 company_id TEXT NOT NULL REFERENCES company_identities(id), actor TEXT NOT NULL,
 reason TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS model_runs (
 id INTEGER PRIMARY KEY, task TEXT NOT NULL, cache_key TEXT NOT NULL, request_id TEXT NOT NULL,
 model_requested TEXT NOT NULL, model_returned TEXT, model_target TEXT NOT NULL,
 prompt_version TEXT NOT NULL, prompt_hash TEXT NOT NULL, input_json TEXT NOT NULL,
 raw_response TEXT NOT NULL, result_json TEXT, usage_json TEXT NOT NULL,
 status TEXT NOT NULL, error_code TEXT, elapsed_ms INTEGER NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS model_runs_cache ON model_runs(cache_key, status);
CREATE TABLE IF NOT EXISTS context_facts (
 id INTEGER PRIMARY KEY, company_id TEXT NOT NULL, context_key TEXT NOT NULL,
 payload_json TEXT NOT NULL, observation_id INTEGER NOT NULL REFERENCES observations(id),
 available_at TEXT NOT NULL, as_of_date TEXT NOT NULL, created_at TEXT NOT NULL,
 UNIQUE(company_id, context_key, observation_id, payload_json)
);
CREATE TABLE IF NOT EXISTS context_reviews (
 id INTEGER PRIMARY KEY, context_fact_id INTEGER NOT NULL REFERENCES context_facts(id),
 status TEXT NOT NULL CHECK(status IN ('confirmed','disputed','rejected','outdated')),
 actor TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS importance_context_snapshots (
 id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id),
 fact_version_id INTEGER NOT NULL REFERENCES event_fact_versions(id),
 content_hash TEXT NOT NULL, payload_json TEXT NOT NULL, created_at TEXT NOT NULL,
 UNIQUE(event_id, fact_version_id, content_hash)
);
CREATE TABLE IF NOT EXISTS event_classifications (
 id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id),
 fact_version_id INTEGER NOT NULL REFERENCES event_fact_versions(id),
 payload_json TEXT NOT NULL, method TEXT NOT NULL, actor TEXT NOT NULL,
 previous_id INTEGER REFERENCES event_classifications(id), created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS event_importance_assessments (
 id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id),
 fact_version_id INTEGER NOT NULL REFERENCES event_fact_versions(id),
 context_snapshot_id INTEGER NOT NULL REFERENCES importance_context_snapshots(id),
 payload_json TEXT NOT NULL, method TEXT NOT NULL, actor TEXT NOT NULL,
 previous_id INTEGER REFERENCES event_importance_assessments(id), created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS event_evidence_assessments (
 id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id),
 fact_version_id INTEGER NOT NULL REFERENCES event_fact_versions(id),
 payload_json TEXT NOT NULL, input_hash TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS event_content_versions (
 id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id),
 fact_version_id INTEGER NOT NULL REFERENCES event_fact_versions(id),
 evidence_assessment_id INTEGER NOT NULL REFERENCES event_evidence_assessments(id),
 payload_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS publication_decisions (
 id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id),
 fact_version_id INTEGER NOT NULL REFERENCES event_fact_versions(id),
 importance_assessment_id INTEGER NOT NULL REFERENCES event_importance_assessments(id),
 evidence_assessment_id INTEGER NOT NULL REFERENCES event_evidence_assessments(id),
 content_version_id INTEGER NOT NULL REFERENCES event_content_versions(id),
 policy_version TEXT NOT NULL, payload_json TEXT NOT NULL,
 previous_id INTEGER REFERENCES publication_decisions(id), created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
 id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('extract','assess')),
 target_id INTEGER NOT NULL, input_key TEXT UNIQUE NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
 attempts INTEGER NOT NULL DEFAULT 0, owner TEXT, lease_until TEXT, error_code TEXT,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS extraction_results (
 observation_id INTEGER PRIMARY KEY REFERENCES observations(id), run_id INTEGER REFERENCES model_runs(id),
 payload_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS event_company ON events(company_id);
CREATE INDEX IF NOT EXISTS jobs_pending ON jobs(status, id);
"""

RECORD_TABLES = {
    "event_classifications", "event_importance_assessments", "event_evidence_assessments",
    "event_content_versions", "publication_decisions", "event_fact_versions", "event_relations",
    "model_runs", "context_facts", "context_reviews", "importance_context_snapshots",
    "observations", "article_fetch_attempts", "extraction_results", "event_observation_reviews", "source_identity_reviews", "event_subject_reviews",
}
POINTERS = {
    "classification": ("event_classifications", "current_classification_id"),
    "importance": ("event_importance_assessments", "current_importance_assessment_id"),
    "evidence": ("event_evidence_assessments", "current_evidence_assessment_id"),
    "publication": ("publication_decisions", "current_publication_decision_id"),
}


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        if self.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='raw_items'").fetchone():
            self.conn.close()
            raise ValueError("legacy_database_is_read_only_to_shadow_pipeline")
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.executescript(SCHEMA)
        # Table names are constants, never model or CLI input. Histories are append-only.
        for table in sorted(RECORD_TABLES):
            for operation in ("UPDATE", "DELETE"):
                self.conn.execute(f"CREATE TRIGGER IF NOT EXISTS immutable_{table}_{operation} "
                                  f"BEFORE {operation} ON {table} BEGIN "
                                  "SELECT RAISE(ABORT, 'immutable_history'); END")

    def close(self):
        self.conn.close()

    @contextmanager
    def transaction(self):
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise

    def one(self, sql, params=()):
        row = self.conn.execute(sql, params).fetchone()
        return dict(row) if row else None

    def all(self, sql, params=()):
        return [dict(row) for row in self.conn.execute(sql, params)]

    def record(self, table: str, **values) -> int:
        if table not in RECORD_TABLES:
            raise ValueError("invalid_record_table")
        columns = {row["name"] for row in self.conn.execute(f"PRAGMA table_info({table})")}
        if not set(values) <= columns:
            raise ValueError("invalid_record_columns")
        values.setdefault("created_at", now())
        sql = f"INSERT INTO {table} ({','.join(values)}) VALUES ({','.join('?' for _ in values)})"
        return self.conn.execute(sql, tuple(values.values())).lastrowid

    def current(self, event_id: int, kind: str):
        table, pointer = POINTERS[kind]
        row = self.one(f"SELECT r.* FROM events e JOIN {table} r ON r.id=e.{pointer} WHERE e.id=?", (event_id,))
        if row:
            row["payload"] = json.loads(row["payload_json"])
        return row

    def event_observations(self, event_id):
        rows = self.all("""SELECT o.* FROM observations o JOIN event_observations eo ON eo.observation_id=o.id
            WHERE eo.event_id=? AND COALESCE((SELECT status FROM event_observation_reviews r
              WHERE r.event_id=eo.event_id AND r.observation_id=o.id ORDER BY r.id DESC LIMIT 1),'included')='included'
            ORDER BY o.id""", (event_id,))
        for row in rows:
            review = self.one("SELECT id,profile_json FROM source_identity_reviews WHERE observation_id=? ORDER BY id DESC LIMIT 1", (row["id"],))
            if review:
                row["source_json"] = review["profile_json"]
                row["source_review_id"] = review["id"]
        return rows

    def point(self, event_id: int, kind: str, record_id: int):
        table, pointer = POINTERS[kind]
        record = self.one(f"SELECT event_id,fact_version_id FROM {table} WHERE id=?", (record_id,))
        event = self.one("SELECT current_fact_version_id FROM events WHERE id=?", (event_id,))
        if not record or not event or record["event_id"] != event_id or record["fact_version_id"] != event["current_fact_version_id"]:
            raise ValueError("stale_or_cross_event_record")
        self.conn.execute(f"UPDATE events SET {pointer}=? WHERE id=?", (record_id, event_id))

    def enqueue(self, kind: str, target_id: int, revision: str):
        stamp = now()
        self.conn.execute("INSERT OR IGNORE INTO jobs(kind,target_id,input_key,created_at,updated_at) VALUES(?,?,?,?,?)",
                          (kind, target_id, digest([kind, target_id, revision]), stamp, stamp))

    def claim_job(self):
        stamp = now()
        lease = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=30)).isoformat(timespec="microseconds")
        with self.transaction():
            # Expired ownership is recoverable; attempts remain visible. No network transaction locks.
            self.conn.execute("UPDATE jobs SET status=CASE WHEN attempts>=3 THEN 'failed' ELSE 'pending' END,owner=NULL,error_code='lease_expired' WHERE status='running' AND lease_until<?", (stamp,))
            row = self.one("SELECT * FROM jobs WHERE status='pending' AND attempts<3 ORDER BY id LIMIT 1")
            if not row:
                return None
            owner = uuid.uuid4().hex
            self.conn.execute("UPDATE jobs SET status='running',owner=?,lease_until=?,attempts=attempts+1,updated_at=? WHERE id=?",
                              (owner, lease, stamp, row["id"]))
            return {**row, "owner": owner}

    def owns(self, job):
        return bool(self.one("SELECT id FROM jobs WHERE id=? AND owner=? AND status='running' AND lease_until>?",
                             (job["id"], job["owner"], now())))

    def finish_job(self, job, error: str | None = None):
        self.conn.execute("UPDATE jobs SET status=?,error_code=?,owner=NULL,lease_until=NULL,updated_at=? WHERE id=? AND owner=?",
                          ("failed" if error else "done", error, now(), job["id"], job["owner"]))
