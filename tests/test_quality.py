from __future__ import annotations

import asyncio
import json
import re
import socket
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import app
import main as web_app
from fastapi import HTTPException
from meridian import db as meridian_db
from meridian import dedup as meridian_dedup
from meridian import domain as meridian_domain
from meridian import filings as meridian_filings
from meridian import llm as meridian_llm
from meridian import network as meridian_network
from meridian import pipeline as meridian_pipeline
from meridian import wechat as meridian_wechat
from starlette.requests import Request


ROOT = Path(__file__).resolve().parents[1]


def public_resolver(host: str, port: int, type: int):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


def private_resolver(host: str, port: int, type: int):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]


def synthetic_resolver(host: str, port: int, type: int):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.18.0.42", port))]


class ClassificationTests(unittest.TestCase):
    def test_ascii_keywords_require_token_boundaries(self):
        self.assertEqual(app.classify_event("the company said results")[0], "general")
        self.assertEqual(app.classify_event("marketplace update")[0], "commerce")
        self.assertEqual(app.classify_event("AI agent launch")[0], "ai")

    def test_negated_ai_mentions_do_not_override_strategy_signals(self):
        self.assertEqual(
            app.classify_event("拼多多一个月内连购两栋楼，押注供应链而非AI入口")[0],
            "strategy",
        )
        self.assertEqual(app.classify_event("拼多多囤楼而非囤算力，不追AI风口")[0], "strategy")
        self.assertEqual(app.classify_event("网易有道全线产品完成DeepSeek-V4-Flash升级")[0], "ai")

    def test_explicit_subject_precedes_a_mentioned_model_brand(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "radar.db"
            with patch.object(meridian_db, "DB_PATH", db_path):
                app.init_db()
                with app.connect() as connection:
                    connection.execute(
                        "INSERT INTO companies(id, name, aliases_json, themes_json) VALUES (?, ?, ?, '[]')",
                        ("deepseek", "DeepSeek", json.dumps(["DeepSeek", "深度求索", "DeepSeek-V4"], ensure_ascii=False)),
                    )
                    connection.execute(
                        "INSERT INTO companies(id, name, aliases_json, themes_json) VALUES (?, ?, ?, '[]')",
                        ("netease", "NetEase", json.dumps(["NetEase", "网易有道", "有道", "网易"], ensure_ascii=False)),
                    )
                    matched = app.explicit_subject_company_match(
                        connection,
                        "网易有道全线产品完成DeepSeek-V4-Flash升级",
                    )
                    self.assertEqual(matched["id"], "netease")
                    matched = app.explicit_subject_company_match(connection, "DeepSeek发布V4模型")
                    self.assertEqual(matched["id"], "deepseek")
                    matched = app.explicit_subject_company_match(
                        connection,
                        "TikTok AI内容治理升级 - 手机网易网",
                    )
                    self.assertIsNone(matched)
                    connection.execute(
                        "INSERT INTO companies(id, name, aliases_json, themes_json) VALUES (?, ?, ?, '[]')",
                        ("alibaba", "Alibaba", json.dumps(["Alibaba", "阿里巴巴", "Qwen", "Qwen3"], ensure_ascii=False)),
                    )
                    connection.execute(
                        "INSERT INTO companies(id, name, aliases_json, themes_json) VALUES (?, ?, ?, '[]')",
                        ("anthropic", "Anthropic", json.dumps(["Anthropic", "Claude"], ensure_ascii=False)),
                    )
                    matched = app.public_source_company_match(
                        connection,
                        "阿里发布Qwen3.8-Max，性能比肩Claude",
                    )
                    self.assertEqual(matched["id"], "alibaba")

    def test_ambiguous_aliases_do_not_attribute_companies(self):
        config = json.loads((ROOT / "config" / "sources.json").read_text(encoding="utf-8"))
        companies = {item["id"]: item for item in config["companies"]}
        xhs = companies["xiaohongshu"]
        didi = companies["didi"]
        self.assertFalse(
            app.company_alias_hit(
                "Red Velvet album poster controversy",
                xhs["name"],
                json.dumps(xhs["aliases"], ensure_ascii=False),
            )
        )
        self.assertFalse(
            app.company_alias_hit(
                "Momenta autonomous driving IPO",
                didi["name"],
                json.dumps(didi["aliases"], ensure_ascii=False),
            )
        )

    def test_importance_is_independent_from_source_tier(self):
        item = {
            "title": "Company announces AI model launch",
            "summary": "A new model is available.",
            "credibility": 90,
            "source_type": "official_rss",
            "source_category": "official",
        }
        a_score = app.score_event({**item, "source_tier": "A"})
        c_score = app.score_event({**item, "source_tier": "C"})
        self.assertEqual(a_score[0], c_score[0])
        self.assertEqual(a_score[2], "高")
        self.assertEqual(c_score[2], "低")

    def test_authoritative_launches_are_not_hidden_by_the_quality_gate(self):
        cases = [
            {
                "title": "美团发布全场景AI平台CatPaw，助力商家数字化经营",
                "summary": "美团宣布CatPaw全新上线，已覆盖9万名员工并搭建超过3万个Agent。",
                "source_name": "美团新闻中心",
                "source_type": "official_html",
                "source_tier": "A",
                "source_category": "official",
                "event_type": "local_services",
                "score": 68,
                "url": "https://www.meituan.com/news/catpaw",
            },
            {
                "title": "NVIDIA发布Spectrum-6以太网交换机系统",
                "summary": "该系统面向千兆级AI工厂。",
                "source_name": "NVIDIA Newsroom RSS",
                "source_type": "official_rss",
                "source_tier": "A",
                "source_category": "official",
                "event_type": "ai",
                "score": 78,
                "url": "https://nvidianews.nvidia.com/news/spectrum-6",
            },
        ]
        for item in cases:
            with self.subTest(title=item["title"]):
                self.assertEqual(app.event_quality_ok_sql(**item), 1)

        self.assertEqual(
            app.event_quality_ok_sql(
                "公司发布优惠券活动",
                "本周促销提供折扣。",
                "Company Newsroom",
                "official_html",
                "A",
                "official",
                "commerce",
                68,
                "https://example.com/news/coupon",
            ),
            0,
        )

    def test_authoritative_launch_guarantee_applies_to_every_company(self):
        config = json.loads((ROOT / "config" / "sources.json").read_text(encoding="utf-8"))
        self.assertEqual(len(config["companies"]), 32)
        for company in config["companies"]:
            with self.subTest(company=company["id"]):
                self.assertEqual(
                    app.event_quality_ok_sql(
                        f"{company['name']} announces AI platform launch",
                        "The company officially released the product and made it generally available.",
                        f"{company['name']} Newsroom",
                        "official_rss",
                        "A",
                        "official",
                        "ai",
                        68,
                        f"https://example.com/{company['id']}/launch",
                    ),
                    1,
                )

    def test_meituan_catpaw_alias_and_lightweight_tech_feed_are_configured(self):
        config = json.loads((ROOT / "config" / "sources.json").read_text(encoding="utf-8"))
        meituan = next(company for company in config["companies"] if company["id"] == "meituan")
        self.assertIn("CatPaw", meituan["aliases"])
        tech_source = next(source for source in meituan["sources"] if source["name"] == "美团技术团队")
        self.assertEqual(tech_source["url"], "https://tech.meituan.com/rss.xml")
        self.assertEqual(tech_source["replaces_url"], "https://tech.meituan.com/")
        self.assertEqual(tech_source["type"], "official_rss")

    def test_company_roster_removes_requested_companies_and_adds_ai_leaders(self):
        config = json.loads((ROOT / "config" / "sources.json").read_text(encoding="utf-8"))
        companies = {item["id"]: item for item in config["companies"]}
        removed = {
            "baichuan", "one_ai", "antgroup", "lenovo", "kingsoft", "bilibili", "iqiyi", "360",
            "weibo", "oracle", "netflix", "uber", "salesforce", "adobe",
            "mistral", "perplexity", "cohere", "huggingface", "sensetime",
        }
        added = {
            "openai", "anthropic", "xai", "deepseek", "moonshot", "zhipu", "minimax",
            "netease", "stepfun",
        }
        self.assertTrue(removed.isdisjoint(companies))
        self.assertTrue(added.issubset(companies))
        for company_id in added:
            active_sources = [source for source in companies[company_id]["sources"] if source.get("enabled", True)]
            self.assertTrue(active_sources, company_id)
            self.assertTrue(any(source.get("tier") in {"A", "B"} for source in active_sources), company_id)

    def test_company_classification_uses_region_only(self):
        config = json.loads((ROOT / "config" / "sources.json").read_text(encoding="utf-8"))
        self.assertEqual(config["company_segments"], [])
        self.assertTrue(all("segment" not in company for company in config["companies"]))
        counts = {
            region: sum(company["region"] == region for company in config["companies"])
            for region in ("china", "global")
        }
        self.assertEqual(counts, {"china": 21, "global": 11})

    def test_frontend_has_two_modes_region_columns_and_bottom_pagination(self):
        source = (ROOT / "public" / "app.js").read_text(encoding="utf-8")
        html = (ROOT / "public" / "index.html").read_text(encoding="utf-8")
        self.assertEqual(set(app.EVENT_STREAM_MODES), {"selected", "all"})
        self.assertIn('["china", "中国企业"]', source)
        self.assertIn('["global", "国外企业"]', source)
        self.assertNotIn('data-mode="signals"', html)
        self.assertNotIn('id="topPagination"', html)
        self.assertNotIn('id="eventStats"', html)
        self.assertNotIn("TIMELINE", html)
        self.assertNotIn("情报时间线", html)
        self.assertNotIn("eventStats", source)
        self.assertNotIn("nav-overview", source)
        self.assertIn("${favoriteButtonMarkup(item, true)}", source)
        self.assertIn('mode: "all"', source)
        self.assertIn('data-mode="all" class="active"', html)
        self.assertIn(">全部事件</button>", html)
        self.assertIn(">重点事件</button>", html)
        self.assertIn("event-compact event-all", source)
        self.assertIn('state.mode === "selected" || isSelectedEvent', source)
        self.assertIn('state.mode === "all" && isSelectedEvent', source)
        self.assertIn('event-selected${isHighlighted ? " event-highlighted" : ""}', source)
        self.assertIn('class="company-logo"', source)
        self.assertNotIn("today_event_count || 0", source)
        self.assertIn('class="timeline-event-time"', source)
        self.assertIn('data-event-tag="${escapeHtml(tag.id)}"', source)

    def test_sidebar_workspace_and_aihot_source_are_configured(self):
        html = (ROOT / "public" / "index.html").read_text(encoding="utf-8")
        frontend = (ROOT / "public" / "app.js").read_text(encoding="utf-8")
        config = json.loads((ROOT / "config" / "sources.json").read_text(encoding="utf-8"))
        for tab in ("companies", "favorites", "feedback", "method", "version"):
            self.assertIn(f'data-side-tab="{tab}"', html)
            self.assertIn(f'data-side-panel="{tab}"', html)
        tab_positions = [
            html.index(f'data-side-tab="{tab}"')
            for tab in ("companies", "favorites", "version", "method", "feedback")
        ]
        self.assertEqual(tab_positions, sorted(tab_positions))
        self.assertIn('<meta name="app-version" content="1.15.1">', html)
        self.assertIn('class="release-entry current" data-version="1.15.1"', html)
        self.assertIn("公司筛选支持多选", html)
        self.assertIn("企业清单移除百川智能、零一万物", html)
        self.assertIn("20261128-1", html)
        self.assertNotIn("language-switch", html)
        self.assertNotIn("data-content-language", html)
        self.assertIn('id="activeCompanyFilters"', html)
        self.assertIn("activeCompanies: []", frontend)
        self.assertIn('params.set("company", state.activeCompanies.join(","))', frontend)
        self.assertIn('window.addEventListener("popstate"', frontend)
        self.assertNotIn("generatedAt", html)
        self.assertIn("搜索公司、事件或关键词", html)
        aihot = [source for source in config["public_sources"] if source["url"] == "https://aihot.virxact.com/feed.xml"]
        self.assertEqual(len(aihot), 1)
        self.assertEqual(aihot[0]["type"], "public_media_rss")
        self.assertEqual(aihot[0]["tier"], "C")
        ftc = [source for source in config["public_sources"] if source["url"] == "https://www.ftc.gov/news-events/news/press-releases"]
        self.assertEqual(len(ftc), 1)
        self.assertEqual(ftc[0]["type"], "official_html")
        self.assertEqual(ftc[0]["tier"], "A")
        self.assertEqual(ftc[0]["category"], "regulatory")
        backend = (ROOT / "meridian" / "pipeline.py").read_text(encoding="utf-8")
        self.assertIn("f\"{item['title']} {item.get('summary', '')}\"", backend)

    def test_wechat_signals_are_folded_into_all_and_selected(self):
        all_sql, all_params, all_mode = app.event_mode_filter("all", 50)
        selected_sql, selected_params, selected_mode = app.event_mode_filter("signals", 50)
        self.assertEqual(all_mode, "all")
        self.assertEqual(selected_mode, "selected")
        self.assertNotIn("NOT IN", all_sql)
        self.assertNotIn("event_quality_ok", all_sql)
        self.assertIn("event_quality_ok", selected_sql)
        self.assertNotIn("content_origin", all_sql)
        self.assertIn("content_origin", selected_sql)
        self.assertEqual(all_params[0], app.WECHAT_SIGNAL_TYPES[0])
        self.assertEqual(selected_params[0], app.WECHAT_SIGNAL_TYPES[0])

    def test_visibility_health_reports_the_unfiltered_review_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "visibility.db"
            with patch.object(meridian_db, "DB_PATH", database):
                app.init_db()
                now = app.iso_now()
                with app.connect() as conn:
                    conn.executemany(
                        "INSERT INTO companies(id, name, aliases_json, themes_json) VALUES (?, ?, '[]', '[]')",
                        [("meituan", "美团"), ("google", "Google")],
                    )
                    conn.executemany(
                        """
                        INSERT INTO sources(
                            company_id, name, url, type, credibility, tier, category, enabled
                        )
                        VALUES (?, ?, ?, 'official_rss', 95, 'A', 'official', 1)
                        """,
                        [
                            ("meituan", "Meituan Newsroom", "https://example.com/meituan/feed"),
                            ("google", "Google Newsroom", "https://example.com/google/feed"),
                        ],
                    )
                    rows = [
                        (
                            "meituan", "美团", "Meituan announces CatPaw launch",
                            "The company officially released its AI platform.",
                            "https://example.com/meituan/catpaw", "Meituan Newsroom",
                            "official_html", "A", "official", 95, "ai", 68, "高",
                            "进入日报", "Official product launch.", now, now, "meituan-corp-launch",
                        ),
                        (
                            "google", "Google", "Developer tutorial roundup",
                            "A collection of introductory tutorials.",
                            "https://example.com/google/tutorials", "Technology Media",
                            "media_rss", "C", "top_media", 80, "general", 60, "中",
                            "仅入库", "Background reading.", now, now, "google-tutorial-roundup",
                        ),
                    ]
                    conn.executemany(
                        """
                        INSERT INTO events(
                            company_id, company_name, title, summary, url, source_name,
                            source_type, source_tier, source_category, credibility,
                            event_type, score, confidence, push_level, why_it_matters,
                            published_at, discovered_at, event_key
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        rows,
                    )
                    health = app.visibility_health(conn)
                all_stream = app.api_events({
                    "mode": ["all"],
                    "page": ["1"],
                    "page_size": ["5"],
                })
                selected_by_url = {
                    item["url"]: item
                    for item in all_stream["items"]
                }
                self.assertEqual(health["all_events"], 2)
                self.assertEqual(health["selected_events"], 1)
                self.assertEqual(health["non_selected_events"], 1)
                self.assertEqual(health["guaranteed_action_visibility_violations"], 0)
                self.assertEqual(health["monitored_companies"], 2)
                self.assertEqual(health["companies_without_active_sources"], 0)
                self.assertEqual(health["status"], "ok")
                catpaw = selected_by_url["https://example.com/meituan/catpaw"]
                tutorial = selected_by_url["https://example.com/google/tutorials"]
                self.assertEqual(catpaw["is_selected"], 1)
                self.assertEqual(catpaw["selection_status"], "priority_review")
                self.assertEqual(catpaw["selection_label"], "优先待审")
                self.assertIsNone(catpaw["importance_score"])
                self.assertIsNone(catpaw["evidence_score"])
                self.assertIn("official_action_protection", catpaw["selection_reason_codes"])
                self.assertEqual(tutorial["is_selected"], 0)
                self.assertEqual(tutorial["selection_status"], "review")
                self.assertIsNone(tutorial["importance_score"])
                self.assertIsNone(tutorial["evidence_score"])

    def test_selected_stream_applies_claim_specific_evidence_thresholds(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "claims.db"
            with patch.object(meridian_db, "DB_PATH", database):
                app.init_db()
                now = app.iso_now()
                with app.connect() as conn:
                    conn.execute(
                        "INSERT INTO companies(id, name, aliases_json, themes_json) "
                        "VALUES ('example', 'Example', '[]', '[]')"
                    )
                    common = (
                        "example", "Example", "Technology Media", "public_media_rss",
                        "C", "top_media", 88, "capital", 78, "中", "进入日报",
                        "Material corporate action.", now, now, "llm", app.PRESENTATION_LLM_MODEL,
                        1, app.PRESENTATION_LLM_MODEL, app.AI_ASSESSMENT_VERSION,
                    )
                    cases = [
                        ("Fact acquisition announcement", "fact", 75, 0, "fact"),
                        ("Causal acquisition impact", "causal", 85, 0, "causal-unverified"),
                        ("Causal acquisition impact corroborated", "causal", 85, 10, "causal-corroborated"),
                    ]
                    for title, claim_type, evidence_score, independence, slug in cases:
                        conn.execute(
                            """
                            INSERT INTO events(
                                company_id, company_name, title, summary, url, source_name,
                                source_type, source_tier, source_category, credibility,
                                event_type, score, confidence, push_level, why_it_matters,
                                published_at, discovered_at, content_origin, llm_model, llm_required,
                                assessment_model, assessment_version, evidence_score, claim_type,
                                evidence_independence
                            )
                            VALUES (?, ?, ?, 'Company announces an acquisition with material strategic scope.',
                                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                common[0], common[1], title, f"https://example.com/{slug}",
                                *common[2:], evidence_score, claim_type, independence,
                            ),
                        )
                    selected_sql, params, _ = app.event_mode_filter("selected", 50)
                    selected = {
                        row["title"]
                        for row in conn.execute(
                            f"SELECT e.title FROM events e WHERE {selected_sql}",
                            params,
                        ).fetchall()
                    }
                self.assertIn("Fact acquisition announcement", selected)
                self.assertNotIn("Causal acquisition impact", selected)
                self.assertIn("Causal acquisition impact corroborated", selected)


class SecurityTests(unittest.TestCase):
    def test_outbound_url_validation_blocks_private_networks(self):
        self.assertTrue(app.public_http_url("https://example.com/news", public_resolver))
        self.assertFalse(app.public_http_url("http://127.0.0.1/admin", private_resolver))
        self.assertFalse(app.public_http_url("file:///etc/passwd", public_resolver))
        self.assertFalse(app.public_http_url("https://user:pass@example.com", public_resolver))

    def test_fake_ip_dns_requires_public_dns_verification(self):
        self.assertTrue(
            app.public_http_url(
                "https://example.com/news",
                synthetic_resolver,
                lambda host: ("93.184.216.34",),
            )
        )
        self.assertFalse(
            app.public_http_url(
                "https://example.com/news",
                synthetic_resolver,
                lambda host: ("127.0.0.1",),
            )
        )
        self.assertFalse(app.public_http_url("https://198.18.0.42/news", synthetic_resolver))

    def test_refresh_health_rejects_systemic_source_failures(self):
        self.assertTrue(app.refresh_result_is_healthy({"checked": 200, "errors": [{}] * 20}))
        self.assertFalse(app.refresh_result_is_healthy({"checked": 200, "errors": [{}] * 112}))
        self.assertFalse(app.refresh_result_is_healthy({"checked": 0, "errors": []}))
        self.assertFalse(
            app.refresh_result_is_healthy(
                {"checked": 0, "errors": [{"source": "scheduler", "error": "refresh_already_running"}]}
            )
        )

    def test_refresh_cli_exits_nonzero_on_systemic_source_failures(self):
        failed_result = {"checked": 200, "errors": [{}] * 112}
        with patch("sys.argv", ["app.py", "--refresh"]), patch.object(app, "init_db"), patch.object(
            app, "sync_config"
        ), patch.object(app, "refresh_sources", return_value=failed_result), patch("builtins.print"):
            with self.assertRaisesRegex(SystemExit, "1"):
                app.main()

    def test_security_headers_and_refresh_contract_exist(self):
        self.assertIn("frame-ancestors 'none'", app.SECURITY_HEADERS["Content-Security-Policy"])
        self.assertEqual(app.SECURITY_HEADERS["Strict-Transport-Security"], "max-age=63072000")
        self.assertEqual(app.SECURITY_HEADERS["Cross-Origin-Opener-Policy"], "same-origin")
        main_source = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertNotIn('@api.get("/api/refresh")', main_source)
        self.assertIn('@api.post("/api/refresh")', main_source)
        self.assertIsNone(web_app.api.docs_url)
        self.assertIsNone(web_app.api.redoc_url)
        self.assertIsNone(web_app.api.openapi_url)

    def test_refresh_token_is_required_and_compared_safely(self):
        with patch.dict("os.environ", {"MERIDIAN_REFRESH_TOKEN": ""}):
            self.assertFalse(app.refresh_token_valid("anything"))
        with patch.dict("os.environ", {"MERIDIAN_REFRESH_TOKEN": "correct-token"}):
            self.assertTrue(app.refresh_token_valid("correct-token"))
            self.assertFalse(app.refresh_token_valid("wrong-token"))

    def test_frontend_escapes_untrusted_event_content(self):
        source = (ROOT / "public" / "app.js").read_text(encoding="utf-8")
        styles = (ROOT / "public" / "styles.css").read_text(encoding="utf-8")
        self.assertIn("const title = escapeHtml(contentTitle(item))", source)
        self.assertIn("escapeHtml(contentSummary(item)", source)
        self.assertNotIn('href="${item.url}"', source)
        self.assertNotIn('"规则评分"', source)
        self.assertIn('class="event-score importance-score', source)
        self.assertNotIn('class="event-score evidence-score', source)
        self.assertIn('aria-label="重要性 ${importance} 分"', source)
        self.assertNotIn('aria-label="证据置信 ${evidenceScore} 分"', source)
        self.assertNotIn('importance === null ? "待评审"', source)
        self.assertIn('class="event-company-row"', source)
        self.assertIn('const isExpanded = state.mode === "selected"', source)
        self.assertIn('<small>重要性</small><strong>${importance}</strong>', source)
        self.assertNotIn('<small>证据置信</small><strong>${evidenceScore}</strong>', source)
        self.assertIn('importance > 85 ? " is-critical" : ""', source)
        self.assertIn('data-event-read-key="${escapeHtml(readKey)}"', source)
        self.assertIn('localStorage.setItem(READ_EVENTS_KEY', source)
        self.assertIn('class="day-sort${importanceSorted', source)
        self.assertIn('eventImportance(right) - eventImportance(left)', source)
        self.assertIn('data-day-sort="${escapeHtml(group.key)}"', source)
        self.assertIn("eventCompaniesMarkup(item)", source)
        self.assertIn("related_companies", source)
        self.assertIn("--read-text:", styles)
        self.assertIn("--critical:", styles)
        self.assertNotIn("const impactLabel", source)
        self.assertNotIn("const evidenceLabel", source)
        self.assertNotIn('class="compact-pending"', source)
        self.assertNotIn('class="score-pending"', source)
        self.assertNotIn('class="event-time', source)
        self.assertIn('class="timeline-event-marker"', source)
        self.assertIn('content: " ↗"', styles)
        self.assertNotIn("证据链与判断依据", source)
        self.assertNotIn('class="evidence-panel"', source)
        self.assertNotIn('class="compact-detail"', source)
        self.assertNotIn("<span>处理</span>", source)
        self.assertNotIn('class="event-source-link"', source)
        self.assertNotIn('class="compact-summary"', source)
        self.assertNotIn('class="origin-label"', source)
        self.assertNotIn('class="stream-tier', source)
        self.assertNotIn("发现时间（原文未标注）", source)
        self.assertNotIn("新闻日期", source)
        self.assertNotIn("新闻时间", source)
        self.assertNotIn(".evidence-panel", styles)
        self.assertNotIn(".compact-detail", styles)
        self.assertNotIn(".decision-axis", styles)
        self.assertNotIn(".event-source-link", styles)
        self.assertNotIn(".compact-summary", styles)
        self.assertNotIn(".origin-label", styles)
        self.assertNotIn(".stream-tier", styles)

    def test_company_logos_cover_every_configured_company(self):
        config = json.loads((ROOT / "config" / "sources.json").read_text(encoding="utf-8"))
        sources = json.loads((ROOT / "public" / "company-logos" / "sources.json").read_text(encoding="utf-8"))
        company_ids = {company["id"] for company in config["companies"]}
        logo_ids = {path.stem for path in (ROOT / "public" / "company-logos").glob("*.svg")}
        frontend = (ROOT / "public" / "app.js").read_text(encoding="utf-8")
        styles = (ROOT / "public" / "styles.css").read_text(encoding="utf-8")
        self.assertEqual(logo_ids, company_ids)
        self.assertEqual(set(sources), company_ids)
        self.assertIn('/company-logos/${encodeURIComponent(id)}.svg?v=20261128-1', frontend)
        self.assertNotIn("COMPANY_LOGO_MARKS", frontend)
        self.assertIn(".company-logo img", styles)

    def test_timeline_markers_are_plain_dots_without_rings(self):
        styles = (ROOT / "public" / "styles.css").read_text(encoding="utf-8")
        day_marker = styles.split(".day-marker {", 1)[1].split("}", 1)[0]
        event_marker = styles.split(".timeline-event-marker {", 1)[1].split("}", 1)[0]
        for marker in (day_marker, event_marker):
            self.assertIn("border: 0;", marker)
            self.assertIn("box-shadow: none;", marker)

    def test_all_mode_distinguishes_selected_cards_but_selected_mode_does_not(self):
        frontend = (ROOT / "public" / "app.js").read_text(encoding="utf-8")
        styles = (ROOT / "public" / "styles.css").read_text(encoding="utf-8")
        self.assertIn('state.mode === "all" && Number(item.is_selected ?? 0) === 1', frontend)
        self.assertNotIn(".event-highlighted::before", styles)
        self.assertNotIn(".event-all::before", styles)
        self.assertNotIn(".event-selected::before", styles)

    def test_event_stream_defaults_to_time_and_can_sort_a_day_by_importance(self):
        backend = (ROOT / "meridian" / "queries.py").read_text(encoding="utf-8")
        frontend = (ROOT / "public" / "app.js").read_text(encoding="utf-8")
        self.assertIn("event_day DESC, published_at DESC, id DESC", backend)
        self.assertNotIn("event_day DESC, display_importance DESC", backend)
        self.assertIn("state.importanceSortedDays.has(group.key)", frontend)
        self.assertIn("eventImportance(right) - eventImportance(left)", frontend)
        self.assertIn("eventPublishedTime(right) - eventPublishedTime(left)", frontend)
        self.assertIn("当天事件按重要性从高到低排列", frontend)

    def test_related_event_companies_keep_primary_first_and_add_explicit_mentions(self):
        companies = app.load_config()["companies"]
        related = app.related_event_companies({
            "company_id": "netease",
            "company_name": "NetEase",
            "title": "网易有道全线产品完成DeepSeek-V4-Flash升级",
            "summary": "网易有道将 DeepSeek-V4-Flash 接入词典和学习工具。",
        }, companies)
        self.assertEqual([company["id"] for company in related], ["netease", "deepseek"])

        unrelated = app.related_event_companies({
            "company_id": "pdd",
            "company_name": "PDD",
            "title": "拼多多一个月内连购两栋楼",
            "summary": "公司押注供应链能力，而非 AI 入口。",
        }, companies)
        self.assertEqual([company["id"] for company in unrelated], ["pdd"])

    def test_release_history_is_complete_and_newest_first(self):
        html = (ROOT / "public" / "index.html").read_text(encoding="utf-8")
        matches = list(re.finditer(r'<li class="release-entry(?: current)?" data-version="([^"]+)">', html))
        versions = [match.group(1) for match in matches]
        self.assertEqual(versions[0], "1.15.1")
        parsed = [tuple(int(part) for part in version.split(".")) for version in versions]
        self.assertEqual(parsed, sorted(parsed, reverse=True))
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else html.index("</ol>", match.end())
            release = html[match.end():end]
            self.assertRegex(release, r'<time datetime="\d{4}-\d{2}-\d{2}">')
            self.assertRegex(release, r"<h3>[^<]+</h3>")
            self.assertGreaterEqual(release.count("<li>"), 2)
            self.assertLessEqual(release.count("<li>"), 5)

    def test_feedback_validation_and_recipient_privacy(self):
        email, message, is_bot = web_app.validate_feedback_payload({
            "email": "reader@example.com",
            "message": "The source filter is difficult to understand.",
            "company": "",
        })
        self.assertEqual(email, "reader@example.com")
        self.assertFalse(is_bot)
        self.assertTrue(message)
        with self.assertRaises(ValueError):
            web_app.validate_feedback_payload({"email": "invalid", "message": "long enough", "company": ""})
        with self.assertRaises(ValueError):
            web_app.validate_feedback_payload({"email": "a\x00@example.com", "message": "long enough", "company": ""})
        with self.assertRaises(ValueError):
            web_app.validate_feedback_payload({"email": "a@example.com", "message": "unsafe\x00message", "company": ""})
        server_source = (ROOT / "main.py").read_text(encoding="utf-8")
        frontend_source = (ROOT / "public" / "app.js").read_text(encoding="utf-8")
        self.assertIn("FEEDBACK_TO_EMAIL", server_source)
        self.assertNotIn("jeffy7@163.com", server_source)
        self.assertNotIn("jeffy7@163.com", frontend_source)

    def test_gmail_app_password_ignores_displayed_spaces(self):
        with patch.dict(
            "os.environ",
            {
                "FEEDBACK_SMTP_HOST": "smtp.gmail.com",
                "FEEDBACK_SMTP_PASSWORD": "abcd efgh ijkl mnop",
            },
            clear=False,
        ):
            self.assertEqual(web_app.feedback_smtp_password(), "abcdefghijklmnop")

    def test_html_shell_is_not_cached_between_releases(self):
        server_source = (ROOT / "main.py").read_text(encoding="utf-8")
        html = (ROOT / "public" / "index.html").read_text(encoding="utf-8")
        caddyfile = (ROOT / "deploy" / "cloud" / "Caddyfile").read_text(encoding="utf-8")
        self.assertNotIn("StaticFiles", server_source)
        self.assertIn('header @html Cache-Control "public, max-age=0, must-revalidate"', caddyfile)
        self.assertIn("20261128-1", html)

    def test_first_load_fetches_live_data_in_parallel(self):
        source = (ROOT / "public" / "app.js").read_text(encoding="utf-8")
        html = (ROOT / "public" / "index.html").read_text(encoding="utf-8")
        deploy_source = (ROOT / "scripts" / "deploy-cloud.ps1").read_text(encoding="utf-8")
        self.assertNotIn('fetchJson("/bootstrap.json', source)
        self.assertIn("Promise.all([loadOverview(), loadHotTopics(), loadEvents()])", source)
        self.assertIn("security-check.ps1", deploy_source)
        self.assertIn("publish-release.sh", deploy_source)
        self.assertIn("正在加载今日关键动态", html)
        self.assertIn("正在加载最新事件", html)
        fallback = web_app.root()
        self.assertEqual(fallback.status_code, 307)
        self.assertEqual(fallback.headers["location"], "/index.html")

    def test_read_only_database_mode_blocks_writes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "radar.db"
            with patch.object(meridian_db, "DB_PATH", db_path):
                app.init_db()
                with patch.dict("os.environ", {"MERIDIAN_DB_READ_ONLY": "1"}, clear=False):
                    with app.connect() as connection:
                        self.assertEqual(connection.execute("SELECT COUNT(*) FROM events").fetchone()[0], 0)
                        with self.assertRaises(sqlite3.OperationalError):
                            connection.execute(
                                "INSERT INTO companies(id, name, aliases_json, themes_json) "
                                "VALUES ('blocked', 'Blocked', '[]', '[]')"
                            )

    def test_feedback_requires_a_valid_same_origin_request(self):
        request = SimpleNamespace(
            headers={"origin": "https://meridian.jeffy.cc", "host": "meridian.jeffy.cc"},
            client=SimpleNamespace(host="203.0.113.10"),
        )
        with patch.dict("os.environ", {"MERIDIAN_CLOUD_MODE": "1"}, clear=False):
            self.assertTrue(web_app.same_origin_request(request))
            request.headers["origin"] = "http://meridian.jeffy.cc"
            self.assertFalse(web_app.same_origin_request(request))
            request.headers.pop("origin")
            self.assertFalse(web_app.same_origin_request(request))

    def test_feedback_body_limit_applies_without_content_length(self):
        sent = False

        async def receive():
            nonlocal sent
            if sent:
                return {"type": "http.request", "body": b"", "more_body": False}
            sent = True
            return {"type": "http.request", "body": b"x" * (web_app.MAX_FEEDBACK_BODY_BYTES + 1), "more_body": False}

        request = Request({
            "type": "http",
            "method": "POST",
            "path": "/api/feedback",
            "headers": [(b"content-type", b"application/json")],
        }, receive)
        with self.assertRaises(HTTPException) as raised:
            asyncio.run(web_app.read_json_body_limited(request))
        self.assertEqual(raised.exception.status_code, 413)

    def test_rate_limits_refresh_and_duplicate_buckets(self):
        web_app._request_attempts.clear()
        self.assertTrue(web_app.rate_limit_allowed("test", 1, 60))
        self.assertFalse(web_app.rate_limit_allowed("test", 1, 60))
        with patch.dict("os.environ", {"MERIDIAN_ENABLE_HTTP_REFRESH": ""}, clear=False):
            self.assertFalse(web_app.http_refresh_enabled())

    def test_unknown_or_oversized_queries_are_rejected(self):
        request = Request({
            "type": "http",
            "method": "GET",
            "path": "/api/overview",
            "query_string": b"unexpected=1",
            "headers": [],
        })
        with self.assertRaises(HTTPException) as raised:
            web_app.reject_unknown_query(request, set())
        self.assertEqual(raised.exception.status_code, 400)

    def test_static_paths_cannot_escape_the_public_directory(self):
        valid = app.safe_static_path("/app.js")
        invalid = app.safe_static_path("/%2e%2e/main.py")
        self.assertEqual(valid, (app.STATIC_DIR / "app.js").resolve())
        self.assertEqual(invalid.name, "__invalid_path__")

    def test_public_fetch_revalidates_redirect_targets(self):
        response = SimpleNamespace(
            status_code=302,
            is_redirect=True,
            is_permanent_redirect=False,
            headers={"Location": "http://127.0.0.1/admin"},
            close=lambda: None,
        )
        with patch.object(meridian_network, "public_http_url", side_effect=[True, False]), patch.object(
            app.requests, "get", return_value=response
        ):
            with self.assertRaisesRegex(ValueError, "unsafe_outbound_url"):
                app.fetch_public_resource("https://example.com/feed.xml")

    def test_google_news_article_url_resolves_to_validated_publisher(self):
        page = '<c-wiz><div jscontroller="x" data-n-a-sg="signature" data-n-a-ts="1789452841"></div></c-wiz>'
        decoded = json.dumps(["garturlres", "https://www.jiemian.com/article/1.html"])
        response = SimpleNamespace(
            text=")]}'\n\n" + json.dumps([["wrb.fr", "Fbv4je", decoded], ["di", 1], ["af.httprm", 1]]),
            raise_for_status=lambda: None,
            close=lambda: None,
        )
        resolved = app.resolve_google_news_url(
            "https://news.google.com/rss/articles/token?oc=5",
            page_fetcher=lambda *args, **kwargs: (200, {}, page, args[0]),
            poster=lambda *args, **kwargs: response,
            url_validator=lambda value: value.startswith("https://"),
        )
        self.assertEqual(resolved, "https://www.jiemian.com/article/1.html")

    def test_google_news_decoder_rejects_unsafe_destination(self):
        page = '<div data-n-a-sg="signature" data-n-a-ts="1789452841"></div>'
        decoded = json.dumps(["garturlres", "http://127.0.0.1/admin"])
        response = SimpleNamespace(
            text=")]}'\n\n" + json.dumps([["wrb.fr", "Fbv4je", decoded]]),
            raise_for_status=lambda: None,
            close=lambda: None,
        )
        with self.assertRaisesRegex(ValueError, "google_news_decoded_url_invalid"):
            app.resolve_google_news_url(
                "https://news.google.com/rss/articles/token?oc=5",
                page_fetcher=lambda *args, **kwargs: (200, {}, page, args[0]),
                poster=lambda *args, **kwargs: response,
                url_validator=lambda value: value.startswith("https://"),
            )

    def test_search_wildcards_are_treated_as_text(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(meridian_db, "DB_PATH", Path(directory) / "radar.db"):
            app.init_db()
            result = app.api_events({"q": ["%"], "page": ["1"], "page_size": ["5"]})
            baseline = app.api_events({"page": ["1"], "page_size": ["5"]})
        self.assertLessEqual(result["pagination"]["total"], baseline["pagination"]["total"])
        self.assertEqual(app.escape_like_term("%_\\"), "\\%\\_\\\\")

    def test_public_status_never_returns_internal_probe_errors(self):
        meridian_wechat.WECHAT_WERSS_CAPABILITY_CACHE.update({"checked_at": 0.0, "data": None})
        with patch.dict(
            "os.environ",
            {"WECHAT_WERSS_BASE_URL": "http://127.0.0.1:8001", "WECHAT_WERSS_USERNAME": "", "WECHAT_WERSS_PASSWORD": ""},
            clear=False,
        ), patch.object(app.requests, "get", side_effect=RuntimeError("secret-internal-detail")):
            status = app.werss_capability_status(force=True)
        self.assertEqual(status["code"], "probe_error")
        self.assertNotIn("secret-internal-detail", status["message"])

    def test_deployment_excludes_local_credentials_and_runtime_files(self):
        dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
        for pattern in (".env*", "*.db", "tests/", "evaluation/"):
            self.assertIn(pattern, dockerignore)
        packager = (ROOT / "scripts" / "cloud" / "package_release.py").read_text(encoding="utf-8")
        self.assertIn("'.db'", packager)
        self.assertIn("'.env'", packager)
        for excluded_dir in ("'data'", "'logs'", "'outputs'"):
            self.assertNotIn(excluded_dir, packager)


class RobustnessTests(unittest.TestCase):
    def test_ftc_gap_recovery_uses_official_listing_until_previous_cursor(self):
        old_url = "https://www.ftc.gov/news-events/news/press-releases/2026/09/old-release"
        rss_items = [{
            "title": "Newest release",
            "summary": "Amazon is named here.",
            "url": "https://www.ftc.gov/news-events/news/press-releases/2026/09/newest-release",
            "published_at": "2026-09-22T12:00:00Z",
        }]
        page_html = f"""
        <article class="node node--type-press-release node--view-mode-search-result">
          <h3 class="node-title"><a href="/news-events/news/press-releases/2026/09/middle-release">Middle release</a></h3>
          <time datetime="2026-09-21T12:00:00Z">September 21, 2026</time>
          <div class="field field--name-body"><div class="field__item">Meta is named here.</div></div>
        </article>
        <article class="node node--type-press-release node--view-mode-search-result">
          <h3 class="node-title"><a href="{old_url}">Old release</a></h3>
          <time datetime="2026-09-20T12:00:00Z">September 20, 2026</time>
        </article>
        """
        response = (200, {"content-type": "text/html"}, page_html, app.FTC_PRESS_RELEASE_LIST_URL)
        fetcher = unittest.mock.Mock(return_value=response)

        items, status = app.ftc_items_with_gap_recovery(rss_items, old_url, page_fetcher=fetcher)

        self.assertEqual(status, "recovered_gap")
        self.assertEqual([item["title"] for item in items], ["Newest release", "Middle release"])
        self.assertEqual(items[1]["summary"], "Meta is named here.")
        self.assertEqual(fetcher.call_count, 1)

        direct_items = app.parse_source_items(page_html, app.FTC_PRESS_RELEASE_LIST_URL)
        self.assertEqual([item["title"] for item in direct_items], ["Middle release", "Old release"])

    def test_ftc_unresolved_gap_is_explicit(self):
        rss_items = [{
            "title": "Newest release",
            "summary": "",
            "url": "https://www.ftc.gov/news-events/news/press-releases/2026/09/newest-release",
            "published_at": "2026-09-22T12:00:00Z",
        }]
        page_html = """
        <article class="node node--type-press-release node--view-mode-search-result">
          <h3 class="node-title"><a href="/news-events/news/press-releases/2026/09/middle-release">Middle release</a></h3>
          <time datetime="2026-09-21T12:00:00Z">September 21, 2026</time>
        </article>
        """
        fetcher = unittest.mock.Mock(return_value=(200, {}, page_html, app.FTC_PRESS_RELEASE_LIST_URL))

        items, status = app.ftc_items_with_gap_recovery(
            rss_items,
            "https://www.ftc.gov/news-events/news/press-releases/2026/01/missing-release",
            page_fetcher=fetcher,
        )

        self.assertEqual(status, "coverage_gap")
        self.assertEqual(len(items), 2)
        self.assertEqual(fetcher.call_count, app.FTC_BACKFILL_MAX_PAGES)

    def test_public_source_matches_company_mentioned_only_in_summary(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "radar.db"
            with patch.object(meridian_db, "DB_PATH", db_path):
                app.init_db()
                with app.connect() as connection:
                    connection.executemany(
                        "INSERT INTO companies(id, name, aliases_json, themes_json) VALUES (?, ?, ?, '[]')",
                        [
                            (app.PUBLIC_SOURCE_COMPANY_ID, "公共平台", "[]"),
                            ("amazon", "Amazon", json.dumps(["Amazon", "亚马逊"], ensure_ascii=False)),
                        ],
                    )
                    source_id = connection.execute(
                        """
                        INSERT INTO sources(
                            company_id, name, url, type, credibility, tier, category,
                            enabled, max_items, date_strategy
                        )
                        VALUES (?, 'FTC Press Releases', ?, 'official_rss', 98, 'A',
                                'regulatory', 1, 10, 'feed')
                        """,
                        (app.PUBLIC_SOURCE_COMPANY_ID, "https://www.ftc.gov/feeds/press-release.xml"),
                    ).lastrowid
                    source = connection.execute(
                        """
                        SELECT s.*, c.name AS company_name, c.aliases_json AS company_aliases_json
                        FROM sources s JOIN companies c ON c.id = s.company_id
                        WHERE s.id = ?
                        """,
                        (source_id,),
                    ).fetchone()
                    captured: dict[str, object] = {}

                    def fake_insert_raw_item(conn, source_id, candidate):
                        captured.update(candidate)
                        return 1, candidate

                    result = {"skipped": 0, "new_raw": 0, "inserted": 0, "merged": 0}
                    with patch.object(meridian_pipeline, "insert_raw_item", side_effect=fake_insert_raw_item), patch.object(
                        meridian_pipeline, "persist_event", return_value="inserted"
                    ):
                        app.process_source_items(
                            connection,
                            source,
                            int(source_id),
                            [{
                                "title": "FTC Announces Additional Consumer Payments",
                                "summary": "The payments stem from the FTC's Amazon Prime settlement.",
                                "url": "https://www.ftc.gov/example",
                                "published_at": "2026-09-17T12:00:00Z",
                            }],
                            result,
                        )

        self.assertEqual(captured["company_id"], "amazon")
        self.assertEqual(result["inserted"], 1)
        self.assertEqual(result["skipped"], 0)

    def test_sec_filings_use_declared_identity_and_skip_malformed_rows(self):
        response = SimpleNamespace(
            status_code=200,
            json=lambda: {
                "filings": {
                    "recent": {
                        "form": ["144", "8-K", "10-Q/A"],
                        "accessionNumber": ["0000000000-26-000001", "", "0000320193-26-000020"],
                        "filingDate": ["2026-09-22", "2026-09-21", "2026-07-31"],
                        "reportDate": ["2026-09-22", "2026-09-21", "2026-06-27"],
                        "primaryDocument": ["primary.xml", "missing.htm", "aapl-20260627.htm"],
                        "primaryDocDescription": ["Form 144", "Current report", "Quarterly report amendment"],
                    }
                }
            },
            raise_for_status=lambda: None,
        )
        with patch.dict("os.environ", {"SEC_CONTACT_EMAIL": "ops@example.com"}, clear=False), patch.object(
            app.requests, "get", return_value=response
        ) as get, patch.object(app.time, "sleep"):
            meridian_filings.SEC_LAST_REQUEST_AT = 0.0
            items = app.sec_company_items("sec://0000320193", 2)

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "SEC 10-Q/A: Quarterly report amendment")
        self.assertEqual(items[0]["published_at"], "2026-07-31T00:00:00Z")
        self.assertEqual(
            items[0]["url"],
            "https://www.sec.gov/Archives/edgar/data/320193/000032019326000020/aapl-20260627.htm",
        )
        self.assertEqual(get.call_args.kwargs["headers"]["User-Agent"], "Meridian/1.0 ops@example.com")

    def test_sec_filings_retry_transient_failure_and_reject_malformed_response(self):
        transient = SimpleNamespace(status_code=503, raise_for_status=lambda: None)
        malformed = SimpleNamespace(status_code=200, json=lambda: {"filings": {}}, raise_for_status=lambda: None)
        with patch.object(app.requests, "get", side_effect=[transient, malformed]) as get, patch.object(
            app.time, "sleep"
        ):
            meridian_filings.SEC_LAST_REQUEST_AT = 0.0
            with self.assertRaisesRegex(ValueError, "sec_submissions_invalid_response"):
                app.sec_company_items("sec://0000320193", 1)
        self.assertEqual(get.call_count, 2)

    def test_sec_contact_email_must_be_valid(self):
        with patch.dict("os.environ", {"SEC_CONTACT_EMAIL": "not-an-email", "SEC_USER_AGENT": ""}, clear=False):
            with self.assertRaisesRegex(ValueError, "sec_contact_email_invalid"):
                app.sec_request_headers()

    def test_hkex_announcements_use_official_json_and_count_valid_rows(self):
        stock_response = SimpleNamespace(
            json=lambda: [{"i": 7609, "c": "00700", "n": "TENCENT"}],
            raise_for_status=lambda: None,
        )
        announcement_response = SimpleNamespace(
            json=lambda: {
                "result": json.dumps(
                    [
                        {"TITLE": "Incomplete row", "DATE_TIME": "22/09/2026 17:00"},
                        {
                            "NEWS_ID": "12341271",
                            "TITLE": "Next Day Disclosure Return",
                            "LONG_TEXT": "Share Buyback &#x2f; Changes in issued shares",
                            "DATE_TIME": "22/09/2026 17:19",
                            "FILE_LINK": "/listedco/listconews/sehk/2026/0922/2026092200647.pdf",
                        },
                    ]
                )
            },
            raise_for_status=lambda: None,
        )
        meridian_filings.HKEX_ACTIVE_STOCK_CACHE = None
        try:
            with patch.object(app.requests, "get", side_effect=[stock_response, announcement_response]) as get:
                items = app.hkex_announcement_items("hkex://00700?days=7", 1)
        finally:
            meridian_filings.HKEX_ACTIVE_STOCK_CACHE = None

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "Next Day Disclosure Return")
        self.assertEqual(items[0]["published_at"], "2026-09-22T09:19:00Z")
        self.assertEqual(
            items[0]["url"],
            "https://www1.hkexnews.hk/listedco/listconews/sehk/2026/0922/2026092200647.pdf",
        )
        self.assertIn("Share Buyback / Changes", items[0]["summary"])
        self.assertEqual(get.call_count, 2)
        query_call = get.call_args_list[1]
        self.assertEqual(query_call.kwargs["params"]["stockId"], "7609")
        self.assertEqual(query_call.kwargs["params"]["market"], "SEHK")

    def test_hkex_announcements_reject_malformed_response(self):
        malformed_response = SimpleNamespace(json=lambda: {"loadedRecord": 0}, raise_for_status=lambda: None)
        with patch.object(app.requests, "get", return_value=malformed_response):
            with self.assertRaisesRegex(ValueError, "hkex_announcements_invalid_response"):
                app.hkex_announcement_items("hkex://00700?stockId=7609&days=7", 1)

    def test_event_filter_combines_multiple_companies(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "radar.db"
            with patch.object(meridian_db, "DB_PATH", db_path):
                app.init_db()
                now = app.iso_now()
                with app.connect() as connection:
                    connection.executemany(
                        """
                        INSERT INTO companies(id, name, aliases_json, themes_json)
                        VALUES (?, ?, '[]', '[]')
                        """,
                        [("alpha", "Alpha"), ("beta", "Beta"), ("gamma", "Gamma")],
                    )
                    connection.executemany(
                        """
                        INSERT INTO events(
                            company_id, company_name, title, summary, url, source_name,
                            source_type, credibility, event_type, score, confidence,
                            push_level, why_it_matters, published_at, discovered_at, event_key
                        )
                        VALUES (?, ?, ?, ?, ?, 'Official', 'official_rss', 90, ?, 70,
                                '高', '进入日报', 'Relevant update.', ?, ?, ?)
                        """,
                        [
                            ("alpha", "Alpha", "Alpha update", "Alpha summary",
                             "https://example.com/alpha", "ai", now, now, "alpha-event"),
                            ("beta", "Beta", "Beta update", "Beta summary",
                             "https://example.com/beta", "ai", now, now, "beta-event"),
                            ("gamma", "Gamma", "Gamma update", "Gamma summary",
                             "https://example.com/gamma", "strategy", now, now, "gamma-event"),
                        ],
                    )

                combined = app.api_events({
                    "company": ["alpha,beta"],
                    "mode": ["all"],
                    "page": ["1"],
                    "page_size": ["5"],
                })
                self.assertEqual(combined["pagination"]["total"], 2)
                self.assertEqual(
                    {item["company_id"] for item in combined["items"]},
                    {"alpha", "beta"},
                )

                single = app.api_events({
                    "company": ["gamma"],
                    "mode": ["all"],
                    "page": ["1"],
                    "page_size": ["5"],
                })
                self.assertEqual(single["pagination"]["total"], 1)
                self.assertEqual(single["items"][0]["company_id"], "gamma")

                ai_tagged = app.api_events({
                    "tag": ["type:ai"],
                    "mode": ["all"],
                    "page": ["1"],
                    "page_size": ["5"],
                })
                self.assertEqual(ai_tagged["pagination"]["total"], 2)
                self.assertTrue(all(
                    {"id": "type:ai", "label": "AI"} in item["tags"]
                    for item in ai_tagged["items"]
                ))

                company_tagged = app.api_events({
                    "tag": ["group:company"],
                    "mode": ["all"],
                    "page": ["1"],
                    "page_size": ["5"],
                })
                self.assertEqual(company_tagged["pagination"]["total"], 1)
                self.assertEqual(company_tagged["items"][0]["company_id"], "gamma")

    def test_cross_type_event_deduplication_keeps_distinct_same_company_news(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "radar.db"
            with patch.object(meridian_db, "DB_PATH", db_path):
                app.init_db()
                now = app.iso_now()
                aliases = ["ByteDance", "字节跳动", "飞书", "豆包", "火山引擎"]
                with app.connect() as connection:
                    connection.execute(
                        "INSERT INTO companies(id, name, aliases_json, themes_json) VALUES (?, ?, ?, '[]')",
                        ("bytedance", "ByteDance", json.dumps(aliases, ensure_ascii=False)),
                    )
                    source_id = connection.execute(
                        """
                        INSERT INTO sources(
                            company_id, name, url, type, credibility, tier, category
                        )
                        VALUES ('bytedance', 'Media feed', 'https://example.com/feed',
                                'media_rss', 80, 'C', 'top_media')
                        """
                    ).lastrowid
                    items = [
                        {
                            "company_id": "bytedance",
                            "company_name": "ByteDance",
                            "title": "字节跳动启动AI业务组织调整，飞书与豆包产品团队合并",
                            "summary": "飞书产品团队并入豆包，销售团队与火山引擎整合。",
                            "url": "https://example.com/reorganization",
                            "source_name": "Media A",
                            "source_type": "media_rss",
                            "source_tier": "C",
                            "source_category": "top_media",
                            "credibility": 80,
                            "published_at": now,
                        },
                        {
                            "company_id": "bytedance",
                            "company_name": "ByteDance",
                            "title": "飞书豆包合体内测，AI可自动生成周报",
                            "summary": "字节跳动将飞书与豆包整合，相关能力正在内测。",
                            "url": "https://example.com/ai-office",
                            "source_name": "Media B",
                            "source_type": "media_rss",
                            "source_tier": "C",
                            "source_category": "top_media",
                            "credibility": 78,
                            "published_at": now,
                        },
                        {
                            "company_id": "bytedance",
                            "company_name": "ByteDance",
                            "title": "字节跳动AI业务年收入达40亿美元",
                            "summary": "报道披露其AI业务年度经常性收入，但没有提及飞书组织调整。",
                            "url": "https://example.com/ai-revenue",
                            "source_name": "Media C",
                            "source_type": "media_rss",
                            "source_tier": "C",
                            "source_category": "top_media",
                            "credibility": 80,
                            "published_at": now,
                        },
                    ]
                    event_types = ["organization", "ai", "ai"]

                    def source_content(item, _event_type):
                        return {
                            "title": item["title"],
                            "summary": item["summary"],
                            "content_origin": "source",
                            "llm_model": "",
                        }

                    statuses = []
                    with patch.object(meridian_llm, "localize_event_content", side_effect=source_content):
                        for item, event_type in zip(items, event_types):
                            raw_item_id, prepared = app.insert_raw_item(connection, source_id, item)
                            prepared["_event_type"] = event_type
                            statuses.append(app.persist_event(connection, prepared, raw_item_id))

                    self.assertEqual(statuses, ["inserted", "merged", "inserted"])
                    self.assertEqual(connection.execute("SELECT COUNT(*) FROM events").fetchone()[0], 2)
                    merged_event_id = connection.execute(
                        "SELECT event_id FROM raw_items WHERE url = ?",
                        ("https://example.com/reorganization",),
                    ).fetchone()[0]
                    self.assertEqual(
                        connection.execute(
                            "SELECT event_id FROM raw_items WHERE url = ?",
                            ("https://example.com/ai-office",),
                        ).fetchone()[0],
                        merged_event_id,
                    )
                    self.assertNotEqual(
                        connection.execute(
                            "SELECT event_id FROM raw_items WHERE url = ?",
                            ("https://example.com/ai-revenue",),
                        ).fetchone()[0],
                        merged_event_id,
                    )
                    self.assertEqual(
                        connection.execute(
                            "SELECT COUNT(*) FROM event_sources WHERE event_id = ?",
                            (merged_event_id,),
                        ).fetchone()[0],
                        2,
                    )

    def test_single_product_partnership_requires_the_same_counterparty(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "radar.db"
            with patch.object(meridian_db, "DB_PATH", db_path):
                app.init_db()
                with app.connect() as connection:
                    aliases = ["ByteDance", "字节跳动", "飞书", "豆包", "火山引擎"]
                    connection.execute(
                        "INSERT INTO companies(id, name, aliases_json, themes_json) VALUES (?, ?, ?, '[]')",
                        ("bytedance", "ByteDance", json.dumps(aliases, ensure_ascii=False)),
                    )
                    topic_aliases, ignored_bigrams = app.company_match_profile(
                        connection,
                        "bytedance",
                    )
                    saic = {
                        "title": "上汽集团与飞书达成集团层面战略合作",
                        "summary": "双方将合作推动人工智能应用。",
                    }
                    saic_rewrite = {
                        "title": "上汽联手飞书推动AI组织变革",
                        "summary": "上汽集团采用飞书平台推动组织升级。",
                    }
                    xiaomi = {
                        "title": "小米与飞书达成战略合作",
                        "summary": "双方将在企业协作领域展开合作。",
                    }
                    self.assertTrue(
                        app.same_event_content(
                            saic,
                            saic_rewrite,
                            topic_aliases,
                            ignored_bigrams,
                        )
                    )
                    self.assertFalse(
                        app.same_event_content(
                            saic,
                            xiaomi,
                            topic_aliases,
                            ignored_bigrams,
                        )
                    )

    def test_recent_duplicate_consolidation_migrates_existing_evidence(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "radar.db"
            with patch.object(meridian_db, "DB_PATH", db_path):
                app.init_db()
                now = app.iso_now()
                aliases = ["ByteDance", "字节跳动", "飞书", "豆包", "火山引擎"]
                with app.connect() as connection:
                    connection.execute(
                        "INSERT INTO companies(id, name, aliases_json, themes_json) VALUES (?, ?, ?, '[]')",
                        ("bytedance", "ByteDance", json.dumps(aliases, ensure_ascii=False)),
                    )
                    source_id = connection.execute(
                        """
                        INSERT INTO sources(
                            company_id, name, url, type, credibility, tier, category
                        )
                        VALUES ('bytedance', 'Media feed', 'https://example.com/feed',
                                'media_rss', 80, 'C', 'top_media')
                        """
                    ).lastrowid
                    items = [
                        {
                            "company_id": "bytedance",
                            "company_name": "ByteDance",
                            "title": "字节AI业务大调整：飞书、豆包、火山引擎全面整合",
                            "summary": "字节跳动对飞书、豆包和火山引擎进行组织整合。",
                            "url": "https://example.com/first",
                            "source_name": "Media A",
                            "source_type": "media_rss",
                            "source_tier": "C",
                            "source_category": "top_media",
                            "credibility": 80,
                            "published_at": now,
                        },
                        {
                            "company_id": "bytedance",
                            "company_name": "ByteDance",
                            "title": "豆包收编飞书，字节重组AI办公业务",
                            "summary": "飞书产品线并入豆包，火山引擎承接相关销售团队。",
                            "url": "https://example.com/second",
                            "source_name": "Media B",
                            "source_type": "media_rss",
                            "source_tier": "C",
                            "source_category": "top_media",
                            "credibility": 78,
                            "published_at": now,
                        },
                    ]

                    def source_content(item, _event_type):
                        return {
                            "title": item["title"],
                            "summary": item["summary"],
                            "content_origin": "source",
                            "llm_model": "",
                        }

                    with (
                        patch.object(meridian_dedup, "find_duplicate_event", return_value=None),
                        patch.object(meridian_llm, "localize_event_content", side_effect=source_content),
                    ):
                        for item in items:
                            raw_item_id, prepared = app.insert_raw_item(connection, source_id, item)
                            prepared["_event_type"] = "organization"
                            self.assertEqual(app.persist_event(connection, prepared, raw_item_id), "inserted")

                    self.assertEqual(connection.execute("SELECT COUNT(*) FROM events").fetchone()[0], 2)
                    result = app.consolidate_duplicate_events(connection, reassess_ai=False)
                    self.assertEqual(result, {"clusters": 1, "events_removed": 1})
                    self.assertEqual(connection.execute("SELECT COUNT(*) FROM events").fetchone()[0], 1)
                    event_id = connection.execute("SELECT id FROM events").fetchone()[0]
                    self.assertEqual(
                        connection.execute(
                            "SELECT COUNT(*) FROM event_sources WHERE event_id = ?",
                            (event_id,),
                        ).fetchone()[0],
                        2,
                    )
                    self.assertEqual(
                        connection.execute(
                            "SELECT COUNT(*) FROM raw_items WHERE event_id = ? AND status = 'linked'",
                            (event_id,),
                        ).fetchone()[0],
                        2,
                    )
                    connection.execute(
                        """
                        UPDATE events
                        SET assessment_model = ?, assessment_version = ?, evidence_score = 70,
                            content_origin = 'llm', llm_required = 1
                        WHERE id = ?
                        """,
                        (app.configured_llm_model(), app.AI_ASSESSMENT_VERSION, event_id),
                    )
                    with patch.object(meridian_llm, "llm_localize_event", return_value=None):
                        app.update_event_evidence(connection, event_id, reassess_ai=True)
                    evidence_reason = connection.execute(
                        "SELECT evidence_reason FROM events WHERE id = ?",
                        (event_id,),
                    ).fetchone()[0]
                    self.assertIn("2 条可追溯材料", evidence_reason)

    def test_html_source_parser_falls_back_after_empty_feed_parse(self):
        page = '<html><body><a href="/news/model-launch">Company launches a new AI model</a></body></html>'
        items = app.parse_source_items(page, "https://example.com/news")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["url"], "https://example.com/news/model-launch")

    def test_html_source_parser_reads_english_dates_and_skips_author_pages(self):
        page = (
            '<a href="/blog/model-launch">New model launch July 15, 2026</a>'
            '<a href="/blog/authors/example">Example Author</a>'
        )
        items = app.parse_source_items(page, "https://example.com/blog")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["published_at"], "2026-07-15T00:00:00Z")
        self.assertEqual(
            app.date_from_url_or_text("https://example.com/blog/update", "Update Jul 9, 2026"),
            "2026-07-09T00:00:00Z",
        )

    def test_source_url_migration_preserves_source_history(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "radar.db"
            config = {
                "companies": [{
                    "id": "meituan",
                    "name": "Meituan",
                    "aliases": ["Meituan", "美团"],
                    "themes": ["ai"],
                    "sources": [{
                        "name": "美团技术团队",
                        "url": "https://tech.meituan.com/rss.xml",
                        "replaces_url": "https://tech.meituan.com/",
                        "type": "official_rss",
                        "tier": "B",
                        "category": "engineering_blog",
                        "credibility": 88,
                        "enabled": True,
                    }],
                }],
                "public_sources": [],
            }
            with patch.object(meridian_db, "DB_PATH", db_path), patch.object(meridian_domain, "load_config", return_value=config):
                app.init_db()
                with app.connect() as connection:
                    connection.execute(
                        "INSERT INTO companies(id, name, aliases_json, themes_json) VALUES ('meituan', 'Meituan', '[]', '[]')"
                    )
                    source_id = connection.execute(
                        "INSERT INTO sources(company_id, name, url, type, credibility) "
                        "VALUES ('meituan', '美团技术团队', 'https://tech.meituan.com/', 'official_html', 88)"
                    ).lastrowid
                    connection.execute(
                        "INSERT INTO source_checks(source_id, last_status, updated_at) VALUES (?, 'error', ?)",
                        (source_id, app.iso_now()),
                    )

                app.sync_config()

                with app.connect() as connection:
                    source = connection.execute(
                        "SELECT id, url, type FROM sources WHERE company_id = 'meituan'"
                    ).fetchone()
                    check = connection.execute(
                        "SELECT last_status FROM source_checks WHERE source_id = ?",
                        (source_id,),
                    ).fetchone()
                self.assertEqual(source["id"], source_id)
                self.assertEqual(source["url"], "https://tech.meituan.com/rss.xml")
                self.assertEqual(source["type"], "official_rss")
                self.assertEqual(check["last_status"], "error")

    def test_wechat_account_registry_deduplicates_configured_accounts(self):
        config = json.loads((ROOT / "config" / "sources.json").read_text(encoding="utf-8"))
        configured_count = sum(
            1
            for company in config["companies"]
            for source in company.get("sources", [])
            if source.get("type") == "wechat_account_feed"
        ) + sum(
            1
            for source in config.get("public_sources", [])
            if source.get("type") == "public_wechat_account_feed"
        )
        accounts = app.configured_wechat_accounts(config)
        expected_public_accounts = {
            "财新", "第一财经", "界面新闻", "经济观察报", "财经十一人",
            "极客公园", "InfoQ", "Founder Park", "硅星人", "甲子光年",
            "投资界", "IT桔子", "暗涌Waves", "东四十条资本",
            "PaperWeekly", "夕小瑶科技说", "智东西", "AI科技评论",
            "白鲸出海", "霞光社", "窄播", "增长黑盒",
            "晚点Auto", "汽车商业评论", "半导体行业观察",
        }
        self.assertEqual(configured_count, 91)
        self.assertEqual(len(accounts), 91)
        self.assertEqual(len({item["account_key"] for item in accounts}), 91)
        self.assertEqual(sum(1 for item in accounts if item["enabled"] == 1), 15)
        self.assertTrue(all(item["account_name"] for item in accounts))
        self.assertTrue(any(item["role"] == "public_media" for item in accounts))
        public_account_names = {
            item["account_name"]
            for item in accounts
            if item["owner_company_id"] == app.PUBLIC_SOURCE_COMPANY_ID
        }
        self.assertTrue(expected_public_accounts.issubset(public_account_names))

    def test_wechat_cooldown_skips_recently_checked_sources_but_retries_logged_out(self):
        now = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        recent_ok = {"last_status": "ok", "last_checked_at": "2026-11-28T10:30:00Z"}
        stale_ok = {"last_status": "ok", "last_checked_at": "2026-11-28T06:00:00Z"}
        logged_out = {"last_status": "wechat_not_logged_in", "last_checked_at": "2026-11-28T11:30:00Z"}
        with patch.dict("os.environ", {"MERIDIAN_WECHAT_REFRESH_INTERVAL_SECONDS": "14400"}, clear=False):
            self.assertTrue(meridian_pipeline.wechat_source_in_cooldown(recent_ok, now=now))
            self.assertFalse(meridian_pipeline.wechat_source_in_cooldown(stale_ok, now=now))
            self.assertFalse(meridian_pipeline.wechat_source_in_cooldown(logged_out, now=now))

    def test_sync_config_builds_wechat_account_registry(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "radar.db"
            config = {
                "companies": [{
                    "id": "example",
                    "name": "Example",
                    "aliases": ["Example"],
                    "themes": ["ai"],
                    "sources": [{
                        "name": "Example 微信公众号",
                        "url": "wechat-account://registry?account=ExampleTech&role=company_official&verified=1&days=7",
                        "type": "wechat_account_feed",
                        "tier": "A",
                        "category": "wechat_account",
                        "credibility": 92,
                        "enabled": True,
                    }],
                }],
                "public_sources": [],
            }
            with patch.object(meridian_db, "DB_PATH", db_path), patch.object(meridian_domain, "load_config", return_value=config):
                app.init_db()
                app.sync_config()
                with app.connect() as connection:
                    account = connection.execute(
                        "SELECT * FROM wechat_accounts WHERE account_name = 'ExampleTech'"
                    ).fetchone()
                    source = connection.execute(
                        "SELECT * FROM sources WHERE company_id = 'example'"
                    ).fetchone()
                self.assertEqual(account["role"], "company_official")
                self.assertEqual(account["verified"], 1)
                self.assertEqual(account["tier"], "A")
                self.assertEqual(account["source_id"], source["id"])
                self.assertEqual(json.loads(account["topics_json"]), ["ai"])

    def test_wechat_adapter_reports_precise_collection_states(self):
        source = {
            "type": "wechat_account_feed",
            "url": "wechat-account://registry?account=ExampleTech&role=company_official&verified=1",
        }
        with patch.object(meridian_wechat, "wechat_ingestion_status", return_value="wechat_not_logged_in"):
            items, page_hash, status = app.adapter_source_items(source, 10)
        self.assertEqual(items, [])
        self.assertEqual(page_hash, "")
        self.assertEqual(status, "wechat_not_logged_in")

        with patch.object(meridian_wechat, "wechat_ingestion_status", return_value="ready"), patch.object(
            meridian_wechat, "wechat_account_items", return_value=[]
        ):
            items, page_hash, status = app.adapter_source_items(source, 10)
        self.assertEqual(items, [])
        self.assertTrue(page_hash)
        self.assertEqual(status, "no_recent_articles")

        with patch.object(meridian_wechat, "wechat_ingestion_status", return_value="ready"), patch.object(
            meridian_wechat, "wechat_account_items", side_effect=app.WechatAccountNotFoundError("ExampleTech")
        ):
            items, page_hash, status = app.adapter_source_items(source, 10)
        self.assertEqual(items, [])
        self.assertEqual(page_hash, "")
        self.assertEqual(status, "account_not_found")

        covered_source = {
            "type": "wechat_account_feed",
            "url": "wechat-account://registry?account=App+Store&wechat_name=Apple&collection_policy=covered_by_parent",
        }
        items, page_hash, status = app.adapter_source_items(covered_source, 10)
        self.assertEqual(items, [])
        self.assertEqual(page_hash, "")
        self.assertEqual(status, "covered_by_parent")

    def test_werss_discovers_and_adds_an_exact_account_before_reading_its_feed(self):
        local_list = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"data": {"list": []}},
        )
        global_search = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"data": {"list": [{
                "fakeid": "TWpZMk56Z3dNalUwTUE9PQ==",
                "nickname": "财经新商业",
                "round_head_img": "https://example.com/avatar.png",
                "signature": "财经新闻",
            }]}},
        )
        feed = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"items": [{
                "title": "测试文章",
                "url": "https://mp.weixin.qq.com/s/example",
                "published_at": "2026-09-24T00:00:00Z",
                "digest": "测试摘要",
            }]},
            text="",
            url="http://127.0.0.1:8001/feed/MP_WXS_1.xml",
        )
        added = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"data": {"id": "MP_WXS_1"}},
        )

        with patch.dict("os.environ", {"WECHAT_WERSS_BASE_URL": "http://127.0.0.1:8001"}), patch.object(
            meridian_wechat, "werss_headers", return_value={"Authorization": "Bearer test"}
        ), patch.object(app.requests, "get", side_effect=[local_list, global_search, feed]) as get_mock, patch.object(
            app.requests, "post", return_value=added
        ) as post_mock:
            items = app.werss_account_items(
                {"account": "财经十一人", "wechat_name": "财经新商业", "id": "caijing-eleven"}, 3
            )

        self.assertEqual([item["title"] for item in items], ["测试文章"])
        self.assertIn("/api/v1/wx/mps/search/", get_mock.call_args_list[1].args[0])
        self.assertIn("%E8%B4%A2%E7%BB%8F%E6%96%B0%E5%95%86%E4%B8%9A", get_mock.call_args_list[1].args[0])
        self.assertEqual(post_mock.call_args.kwargs["json"]["mp_name"], "财经新商业")
        self.assertIn("/feed/MP_WXS_1.xml", get_mock.call_args_list[2].args[0])

    def test_werss_does_not_subscribe_a_partial_name_match(self):
        empty_local_list = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"data": {"list": []}},
        )
        partial_search = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"data": {"list": [{"fakeid": "abc", "nickname": "财新我闻"}]}},
        )
        with patch.dict("os.environ", {"WECHAT_WERSS_BASE_URL": "http://127.0.0.1:8001"}), patch.object(
            meridian_wechat, "werss_headers", return_value={"Authorization": "Bearer test"}
        ), patch.object(app.requests, "get", side_effect=[empty_local_list, partial_search]), patch.object(
            app.requests, "post"
        ) as post_mock:
            with self.assertRaises(app.WechatAccountNotFoundError):
                app.werss_account_items({"account": "财新", "id": "caixin"}, 3)

        post_mock.assert_not_called()

    def test_unconfigured_company_cleanup_removes_sources_and_checks(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "radar.db"
            with patch.object(meridian_db, "DB_PATH", db_path):
                app.init_db()
                with app.connect() as connection:
                    connection.execute(
                        "INSERT INTO companies(id, name, aliases_json, themes_json) VALUES ('stale', 'Stale', '[]', '[]')"
                    )
                    source_id = connection.execute(
                        "INSERT INTO sources(company_id, name, url, type, credibility) "
                        "VALUES ('stale', 'Stale source', 'https://example.com/news', 'official_html', 90)"
                    ).lastrowid
                    connection.execute(
                        "INSERT INTO source_checks(source_id, last_status, updated_at) VALUES (?, 'ok', ?)",
                        (source_id, app.iso_now()),
                    )
                    app.remove_unconfigured_companies(connection, set())
                    self.assertEqual(connection.execute("SELECT COUNT(*) FROM companies").fetchone()[0], 0)
                    self.assertEqual(connection.execute("SELECT COUNT(*) FROM sources").fetchone()[0], 0)
                    self.assertEqual(connection.execute("SELECT COUNT(*) FROM source_checks").fetchone()[0], 0)

    def test_llm_circuit_breaker_skips_repeated_requests(self):
        with patch.object(meridian_llm, "LLM_CIRCUIT_OPEN", True):
            result = app.llm_localize_event({}, "general", "")
            self.assertIsNone(result)
            self.assertEqual(meridian_llm.LLM_LAST_ERROR, "llm_circuit_open")

    def test_deepseek_flash_generates_structured_compressed_summary(self):
        response = SimpleNamespace(
            status_code=200,
            raise_for_status=lambda: None,
            json=lambda: {"choices": [{"message": {"content": json.dumps({
                "request_id": "fixed-request-id",
                "title_zh": "DeepSeek 发布新模型",
                "summary_zh": "DeepSeek 发布新一代模型并开放 API，面向开发者提供新的推理与调用能力，同时公布可核验的功能范围、发布时间和使用方式。此次更新改变了既有模型能力与开发接入路径，具体性能、成本和市场影响仍需结合官方材料与后续使用数据确认。",
                "claim_type": "fact",
                "impact_components": {
                    "change_magnitude": 24,
                    "impact_scope": 19,
                    "commitment": 15,
                    "persistence": 12,
                    "novelty": 8,
                },
                "evidence_components": {
                    "directness": 32,
                    "verifiability": 24,
                    "source_reliability": 20,
                    "independence": 10,
                },
                "importance_score": 78,
                "evidence_score": 86,
                "importance_reason_zh": "模型能力和接口效率变化会直接影响开发者采用与调用成本。",
                "evidence_reason_zh": "信息来自官方发布，包含明确产品动作与可核验的接口信息。",
            }, ensure_ascii=False)}}]},
        )
        with patch.dict("os.environ", {
            "BIGTECH_LLM_API_KEY": "test-key",
            "BIGTECH_LLM_API_STYLE": "openai",
            "BIGTECH_LLM_BASE_URL": "https://api.deepseek.com",
            "BIGTECH_LLM_MODEL": "deepseek-v4-flash",
        }, clear=False), patch.object(app.secrets, "token_hex", return_value="fixed-request-id"), patch.object(app.requests, "post", return_value=response) as post:
            result = app.llm_localize_event({"company_name": "DeepSeek", "title": "New model"}, "ai", "full article")
        self.assertIn("发布", result["summary"])
        self.assertEqual(result["importance_score"], 78)
        self.assertEqual(result["evidence_score"], 86)
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["model"], "deepseek-v4-flash")
        self.assertEqual(payload["user_id"], "meridian-intelligence")
        self.assertEqual(payload["thinking"], {"type": "disabled"})
        self.assertEqual(payload["response_format"], {"type": "json_object"})

    def test_ai_assessment_rejects_invalid_scores(self):
        content = json.dumps({
            "title_zh": "公司发布新模型",
            "summary_zh": "公司发布新模型并公开接口信息，面向开发者提供新的推理与调用能力，同时公布可核验的功能范围、发布时间和使用方式。此次更新改变了既有产品能力与开发接入路径，具体性能、成本和市场影响仍需结合官方材料与后续使用数据确认。",
            "importance_score": 101,
            "evidence_score": 80,
            "importance_reason_zh": "影响开发者采用。",
            "evidence_reason_zh": "来自官方公告。",
        }, ensure_ascii=False)
        self.assertIsNone(app.parse_ai_assessment_json(content))

    def test_ai_assessment_rejects_component_totals_that_do_not_match(self):
        content = json.dumps({
            "title_zh": "公司发布新模型",
            "summary_zh": "公司发布新模型并公开接口信息，面向开发者提供新的推理与调用能力，同时公布可核验的功能范围、发布时间和使用方式。此次更新改变了既有产品能力与开发接入路径，具体性能、成本和市场影响仍需结合官方材料与后续使用数据确认。",
            "claim_type": "fact",
            "impact_components": {
                "change_magnitude": 20,
                "impact_scope": 20,
                "commitment": 15,
                "persistence": 10,
                "novelty": 5,
            },
            "evidence_components": {
                "directness": 30,
                "verifiability": 20,
                "source_reliability": 20,
                "independence": 10,
            },
            "importance_score": 71,
            "evidence_score": 80,
            "importance_reason_zh": "该动作会影响开发者采用。",
            "evidence_reason_zh": "信息来自可核验的一手公告。",
        }, ensure_ascii=False)
        self.assertIsNone(app.parse_ai_assessment_json(content))

    def test_ai_assessment_does_not_count_same_source_rewrites_as_independent(self):
        content = json.dumps({
            "title_zh": "字节跳动整合飞书与豆包",
            "summary_zh": "字节跳动调整企业服务业务，将飞书产品团队与豆包团队整合，并同步改变相关团队的协作边界与产品衔接方式。此次调整显示企业协同与 AI 产品正在形成更紧密的组织联系，但具体汇报线、资源投入和后续商业影响仍需更多材料确认。",
            "claim_type": "fact",
            "impact_components": {
                "change_magnitude": 20,
                "impact_scope": 20,
                "commitment": 15,
                "persistence": 10,
                "novelty": 5,
            },
            "evidence_components": {
                "directness": 30,
                "verifiability": 20,
                "source_reliability": 20,
                "independence": 10,
            },
            "importance_score": 70,
            "evidence_score": 80,
            "importance_reason_zh": "该调整涉及核心产品团队与企业服务资源配置。",
            "evidence_reason_zh": "多家媒体报道但均为同源改写，缺乏独立交叉验证。",
        }, ensure_ascii=False)
        parsed = app.parse_ai_assessment_json(content)
        self.assertEqual(parsed["evidence_components"]["independence"], 0)
        self.assertEqual(parsed["evidence_score"], 70)

    def test_ai_assessment_rejects_cross_request_response(self):
        content = json.dumps({
            "request_id": "another-request",
            "title_zh": "公司发布新模型",
            "summary_zh": "公司发布新模型并公开接口信息，面向开发者提供新的推理与调用能力，同时公布可核验的功能范围、发布时间和使用方式。此次更新改变了既有产品能力与开发接入路径，具体性能、成本和市场影响仍需结合官方材料与后续使用数据确认。",
            "importance_score": 70,
            "evidence_score": 80,
            "importance_reason_zh": "该产品变化可能影响开发者采用。",
            "evidence_reason_zh": "来自官方公告且包含可核验事实。",
        }, ensure_ascii=False)
        self.assertIsNone(app.parse_ai_assessment_json(content, expected_request_id="expected-request"))

    def test_ai_assessment_grounding_rejects_invented_numbers(self):
        item = {"company_name": "Example", "title": "Example launches a model", "summary": "The company opens an API."}
        assessed = {"title": "Example 发布模型", "summary": "Example 发布模型并宣称性能提升 40%。"}
        self.assertFalse(app.ai_assessment_is_grounded(item, "", assessed))

    def test_selected_event_stream_requires_current_ai_compression(self):
        selected_sql, _, _ = app.event_mode_filter("selected", 50)
        all_sql, _, _ = app.event_mode_filter("all", 0)
        self.assertIn("llm_required, 0) = 0", selected_sql)
        self.assertIn("content_origin = 'llm'", selected_sql)
        self.assertIn("llm_model = 'deepseek-v4-flash'", selected_sql)
        self.assertIn("assessment_version", selected_sql)
        self.assertIn("evidence_independence", selected_sql)
        self.assertIn("authoritative_action_ok", selected_sql)
        self.assertNotIn("content_origin", all_sql)
        self.assertTrue(app.needs_llm_enrichment({"content_origin": "rule", "llm_model": ""}))
        self.assertFalse(app.needs_llm_enrichment({
            "content_origin": "llm",
            "llm_model": "deepseek-v4-flash",
            "assessment_version": app.AI_ASSESSMENT_VERSION,
        }))
        self.assertTrue(app.needs_llm_enrichment({
            "content_origin": "llm",
            "llm_model": "deepseek-v4-flash",
            "assessment_version": app.AI_ASSESSMENT_VERSION - 1,
        }))

    def test_generated_summary_is_shortened_only_at_sentence_boundaries(self):
        source = (ROOT / "meridian" / "llm.py").read_text(encoding="utf-8")
        self.assertEqual(app.AI_ASSESSMENT_VERSION, 3)
        self.assertIn("120-220 个中文字符、2-3 个完整句子", source)
        self.assertIn("never above 240", source)
        long_summary = "第一句说明企业发布了新模型并开放接口，保留了关键事实和对象。第二句说明接口面向开发者并降低调用延迟，补充了直接影响。第三句继续添加不必要的背景信息，导致整体摘要超过产品允许的长度，因此不应进入最终结果。"
        compressed = app.normalize_generated_summary(long_summary, max_chars=70, min_chars=50)
        self.assertEqual(compressed, "第一句说明企业发布了新模型并开放接口，保留了关键事实和对象。第二句说明接口面向开发者并降低调用延迟，补充了直接影响。")
        self.assertTrue(compressed.endswith("。"))

    def test_every_new_event_requires_ai_compression_even_at_low_score(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "radar.db"
            with patch.object(meridian_db, "DB_PATH", db_path):
                app.init_db()
                with app.connect() as connection:
                    connection.execute(
                        "INSERT INTO companies(id, name, aliases_json, themes_json) VALUES ('example', 'Example', '[]', '[]')"
                    )
                    item = {
                        "company_id": "example",
                        "company_name": "Example",
                        "title": "Routine product note",
                        "summary": "A minor update that would previously have used a rule summary.",
                        "url": "https://example.com/product-note",
                        "source_name": "Example Newsroom",
                        "source_type": "official_rss",
                        "source_tier": "A",
                        "source_category": "official",
                        "credibility": 90,
                        "published_at": "2026-07-16T00:00:00Z",
                        "_score": 20,
                        "_event_type": "general",
                        "_confidence": "高",
                        "_push_level": "观察池",
                        "_why_it_matters": "低分回归样本",
                    }
                    localized = {
                        "title": "示例公司发布产品更新",
                        "summary": "示例公司发布一项常规产品更新，调整现有功能的使用方式并向用户开放。该事件信息量有限，但仍经过模型压缩后才进入数据层。",
                        "content_origin": "llm",
                        "llm_model": "deepseek-v4-flash",
                        "claim_type": "fact",
                        "impact_components": {
                            "change_magnitude": 12,
                            "impact_scope": 10,
                            "commitment": 8,
                            "persistence": 7,
                            "novelty": 5,
                        },
                        "evidence_components": {
                            "directness": 34,
                            "verifiability": 24,
                            "source_reliability": 20,
                            "independence": 10,
                        },
                        "importance_score": 42,
                        "evidence_score": 88,
                        "importance_reason": "仅调整现有功能，影响范围和资源承诺有限。",
                        "evidence_reason": "来自公司官方公告，动作和发布时间均可核验。",
                    }
                    with patch.object(meridian_llm, "localize_event_content", return_value=localized) as localize:
                        self.assertEqual(app.persist_event(connection, item), "inserted")
                    localize.assert_called_once()
                    row = connection.execute(
                        "SELECT score, evidence_score, importance_reason, evidence_reason, assessment_model, assessment_version, content_origin, llm_model, llm_required FROM events"
                    ).fetchone()
                    self.assertEqual(row["score"], 42)
                    self.assertEqual(row["evidence_score"], 88)
                    self.assertEqual(row["assessment_model"], "deepseek-v4-flash")
                    self.assertEqual(row["assessment_version"], app.AI_ASSESSMENT_VERSION)
                    self.assertEqual(row["content_origin"], "llm")
                    self.assertEqual(row["llm_model"], "deepseek-v4-flash")
                    self.assertEqual(row["llm_required"], 1)

    def test_data_freshness_marks_missed_refreshes_stale(self):
        now = datetime(2026, 7, 13, 8, 0, tzinfo=timezone.utc)
        fresh = app.data_freshness("2026-07-13T06:30:00Z", now)
        stale = app.data_freshness("2026-07-13T05:00:00Z", now)
        self.assertEqual(app.DATA_STALE_AFTER_HOURS, 2)
        self.assertFalse(fresh["is_stale"])
        self.assertTrue(stale["is_stale"])
        self.assertEqual(stale["age_hours"], 3.0)

    def test_query_integers_are_bounded_and_invalid_values_fall_back(self):
        self.assertEqual(app.query_int({"page": ["not-a-number"]}, "page", 1, 1, 100), 1)
        self.assertEqual(app.query_int({"page": ["9999"]}, "page", 1, 1, 100), 100)

    def test_missing_dates_are_marked_unknown(self):
        _, precision = app.parse_date_metadata(None)
        self.assertEqual(precision, "unknown")

    def test_evidence_confidence_requires_strong_or_corrobated_sources(self):
        self.assertEqual(app.confidence_for_evidence(app.evidence_score_for("C", 70, 1)), "低")
        self.assertEqual(app.confidence_for_evidence(app.evidence_score_for("C", 70, 4)), "中")
        self.assertEqual(app.confidence_for_evidence(app.evidence_score_for("A", 90, 1)), "高")

    def test_bundled_database_has_no_foreign_key_violations(self):
        with app.connect() as connection:
            self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])


if __name__ == "__main__":
    unittest.main()
