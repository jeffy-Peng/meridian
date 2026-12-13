"""Offline end-to-end Python handler benchmark. Run with python -m benchmarks.perf.run."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import sqlite3
import tempfile
import time
from unittest.mock import patch

from meridian import db, queries


def seed(size):
    db.init_db()
    with db.connect() as conn:
        conn.executemany("INSERT INTO companies(id,name,aliases_json,themes_json) VALUES(?,?,'[]','[]')",
                         [(f"c{i}", f"公司{i}") for i in range(40)])
        conn.execute("""INSERT INTO sources(company_id,name,url,type,credibility)
                      SELECT id,name,'https://example.org/' || id,'official_rss',95 FROM companies""")
        conn.execute("""
            WITH RECURSIVE nums(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM nums WHERE i < ?)
            INSERT INTO events(company_id,company_name,title,summary,url,source_name,source_type,
                               source_tier,credibility,event_type,score,confidence,push_level,
                               why_it_matters,published_at,discovered_at,event_key)
            SELECT 'c'||(i%40),'公司'||(i%40),'测试产品正式发布 '||i,?,
                   'https://example.org/post/'||i,'测试来源','official_rss','A',95,'ai',i%101,
                   '高','常规','测试',datetime('2025-01-01','+'||i||' minutes'),'2025-06-01',
                   'k'||CASE WHEN i%10=0 THEN i-1 ELSE i END
            FROM nums
        """, (size, "测试产品支持更多语言并开放试用。" * 8))
        conn.execute("""
            INSERT INTO raw_items(source_id,company_id,company_name,title,summary,url,canonical_url,
                source_name,source_type,source_tier,source_category,credibility,published_at,
                discovered_at,title_fingerprint,content_hash,event_key,event_id)
            SELECT (id%40)+1,company_id,company_name,title,summary,url,url,source_name,source_type,
                   source_tier,source_category,credibility,published_at,discovered_at,'','',event_key,id
            FROM events
        """)
        conn.execute("""INSERT INTO event_sources
                        SELECT event_id,id,source_name,url,source_tier,published_at FROM raw_items""")


def run(case, size, repetitions):
    query = {"mode": ["all"], "page_size": ["20"]}
    if case == "company":
        query["company"] = ["c1", "c2"]
    cpu = []
    durations = []
    digests = set()
    for _ in range(repetitions + 1):
        start_cpu = time.process_time()
        start = time.perf_counter()
        result = queries.api_events(query)
        payload = json.dumps(result, sort_keys=True, ensure_ascii=False).encode()
        durations.append(round((time.perf_counter() - start) * 1000, 2))
        cpu.append(round((time.process_time() - start_cpu) * 1000, 2))
        digests.add(hashlib.sha256(payload).hexdigest())
    assert len(digests) == 1 and len(result["items"]) == 20
    expected = size // 20 if case == "company" else size - size // 10
    assert result["pagination"]["total"] == expected
    first, *warm = durations
    ordered = sorted(warm)
    return dict(size=size, case=case, sha256=digests.pop(), bytes=len(payload), first_ms=first,
                cpu_ms=cpu[1:], warm_ms=warm, **{f"p{p}_ms": ordered[math.ceil(repetitions*p/100)-1] for p in (50, 95, 99)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=20)
    parser.add_argument("--sizes", type=int, nargs="+", default=[1000, 10000, 100000])
    args = parser.parse_args()
    print(json.dumps(dict(python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                          arch=platform.machine(), runs=args.runs)))
    for n in args.sizes:
        if n < 1000 or n % 40 or args.runs <= 0:
            parser.error("sizes must be multiples of 40 >= 1000, runs must be positive")
        with tempfile.TemporaryDirectory() as temp, patch.object(db, "DB_PATH", Path(temp) / "perf.db"), \
             patch.dict(os.environ, MERIDIAN_DB_READ_ONLY="0", MERIDIAN_EVENT_READ_SOURCE="legacy"):
            seed(n)
            for case in ("company", "list"):
                print(json.dumps(run(case, n, args.runs)), flush=True)
