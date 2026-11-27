from __future__ import annotations

import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app
from meridian import db as meridian_db
from intelligence import articles, context, evidence, read_model, review, validation
from intelligence.api_adapter import DecisionSnapshotUnavailable, load_decision_items
from intelligence.classification import classify
from intelligence.legacy import import_raw, source_profile
from intelligence.llm_client import CallBudgetExceeded, ModelClient, ModelError
from intelligence.pipeline import Pipeline, public_facts
from intelligence.policy import IMPORTANCE_LIMITS, POLICY_VERSION
from intelligence.publication import decide
from intelligence.store import Store, digest, dump, now


TEXT = "字节跳动将获得296亿美元银团贷款。"
SUMMARY = "据报道，字节跳动计划获得296亿美元银团贷款，该交易目前仍处于计划阶段，具体贷款方、期限及资金用途尚未由现有材料确认。"
FACTS = {"subject": "字节跳动", "action": "borrow", "object": "银团贷款", "counterparty": None,
         "amount": "296亿美元", "event_time": None, "stage": "planned", "canonical_fact": TEXT,
         "claims": [{"claim_id": "C1", "text": TEXT, "role": "essential", "kind": "action", "quote": TEXT}]}


def classified(category="capital_finance", confidence=92):
    return {"primary_category": category, "secondary_tags": [], "confidence": confidence,
            "alternative_category": None, "alternative_confidence": None,
            "reason": "核心动作是获得银团贷款。", "supporting_fact_ids": ["C1"]}


def scored():
    return {"components": {key: {"score": score, "reason": "根据承重事实评估潜在影响。", "fact_ids": ["C1"], "context_fact_ids": []}
                           for key, score in zip(IMPORTANCE_LIMITS, (25, 20, 15, 10, 7))},
            "overall_reason": "固定回归用的77分分项夹具，非真实模型准确率。", "missing_context": []}


def evidence_link(obs_id=1, relation="supports", origin=None, basis="unspecified"):
    return {"claim_id": "C1", "observation_id": obs_id, "relation": relation, "quote": TEXT,
            "modality_match": True, "conflict_fields": [], "direct_basis": basis,
            "origin_ref": origin, "origin_quote": TEXT if origin else None, "reason": "原文支持该主张及将要阶段。"}


class FakeTransport:
    def __init__(self):
        self.inputs = []
        self.category = "capital_finance"
        self.null_importance = False
        self.unsupported_dimensions = []
        self.empty_extraction = False

    def __call__(self, request):
        system = request["messages"][0]["content"]
        material = json.loads(request["messages"][1]["content"])["data"]
        self.inputs.append((system, material))
        if "正文补充事实提取器" in system:
            result = {"event": copy.deepcopy(FACTS), "reason": "正文支持并补充同一事件。"}
        elif "事实提取器" in system:
            result = {"events": [] if self.empty_extraction else [copy.deepcopy(FACTS)], "context_candidates": []}
        elif "遗漏事件复核员" in system:
            result = {"events": [copy.deepcopy(FACTS)], "context_candidates": []}
        elif "独立分类复核员" in system or "事件分类器" in system:
            result = classified(self.category)
        elif "重要性评估的依据审查员" in system:
            result = {"unsupported_dimensions": copy.deepcopy(self.unsupported_dimensions)}
        elif "重要性评估器" in system:
            result = scored()
            if self.null_importance:
                result["components"]["novelty"]["score"] = None
                result["missing_context"] = [{"dimension": "novelty", "description": "无历史基线。"}]
        elif "主张与材料关系" in system:
            result = {"links": [evidence_link(o["id"]) for o in material["observations"]]}
        elif "事件关系审查员" in system:
            result = {"relations": []}
        elif "事实内容编辑" in system:
            result = {"title": TEXT, "summary": SUMMARY, "title_claim_ids": ["C1"], "summary_claim_ids": ["C1"]}
        elif "内容核对员" in system:
            result = {"supported": True, "issues": []}
        else:
            raise AssertionError(system)
        return {"model": "deepseek-flash", "choices": [{"finish_reason": "stop", "message": {"content": dump(result)}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50}}


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "shadow.db")
        self.store.conn.execute("INSERT INTO company_identities VALUES(?,?)", ("bytedance", dump(["字节跳动", "ByteDance"])))
        self.fake = FakeTransport()
        self.client = ModelClient(self.store, 100, self.fake)
        self.pipeline = Pipeline(self.store, self.client)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def observation(self, key="one", publisher="jiemian.com", text=TEXT, role="newsroom"):
        with self.store.transaction():
            obs_id = self.store.record("observations", import_key=key, company_id="bytedance", text=text,
                                       url="https://" + publisher + "/" + key, published_at="2026-09-01T00:00:00.000000+00:00",
                                       available_at="2026-09-01T01:00:00.000000+00:00", source_json=dump({"role": role, "publisher_id": publisher,
                                       "company_id": "bytedance" if role == "company_official" else None}), legacy_event_id=7900,
                                       content_hash=digest(text))
            self.store.enqueue("extract", obs_id, key)
        return obs_id

    def run_event(self):
        self.observation()
        result = self.pipeline.work(10)
        self.assertEqual(result["failed"], [])
        return self.store.one("SELECT * FROM events")


class PipelineTests(StoreCase):
    def test_article_enrichment_replaces_aggregator_material_for_same_event(self):
        event = self.run_event()
        article_text = TEXT + "这是用于测试的原始媒体正文。" * 30
        result = articles.enrich_articles(self.store, lambda _: {
            "status": "success", "resolved_url": "https://jiemian.com/article/1",
            "text": article_text, "error_code": None,
        })
        self.assertEqual(result["enriched"], 1)
        outcome = self.pipeline.work(10)
        self.assertEqual(outcome["failed"], [])
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM events")["n"], 1)
        active = self.store.event_observations(event["id"])
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["url"], "https://jiemian.com/article/1")
        self.assertEqual(json.loads(active[0]["source_json"])["role"], "newsroom")
        self.assertEqual(self.store.one("SELECT status FROM article_fetch_attempts")["status"], "success")
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM model_runs WHERE task='extraction_enrich'")["n"], 1)

    def test_article_fetch_failure_keeps_original_observation(self):
        self.observation()
        result = articles.enrich_articles(self.store, lambda _: {
            "status": "failed", "resolved_url": "https://jiemian.com/1",
            "text": "", "error_code": "http_503",
        })
        self.assertEqual((result["failed"], result["enriched"]), (1, 0))
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM observations")["n"], 1)
        self.assertEqual(self.store.one("SELECT status,error_code FROM article_fetch_attempts"),
                         {"status": "failed", "error_code": "http_503"})

    def test_current_decision_snapshot_drives_opt_in_api(self):
        self.run_event()
        snapshot = load_decision_items(self.store.path)
        self.assertEqual(snapshot[0]["decision_state"], "important_unverified")
        radar = Path(self.temp.name) / "radar.db"
        with patch.object(meridian_db, "DB_PATH", radar):
            app.init_db()
            with app.connect() as conn:
                conn.execute("INSERT INTO companies(id,name,aliases_json,themes_json) VALUES('bytedance','字节跳动','[]','[]')")
            with patch.dict("os.environ", {
                app.DECISION_READ_SOURCE_ENV: "decisions",
                app.DECISION_DB_PATH_ENV: str(self.store.path),
            }):
                result = app.api_events({"mode": ["selected"], "page": ["1"], "page_size": ["10"]})
                overview = app.api_overview()
                daily = app.api_daily("2026-09-01")
                dailies = app.api_dailies(14)
                bootstrap = app.api_runtime_bootstrap()
        self.assertEqual(result["decision_source"]["status"], "active")
        self.assertEqual(result["pagination"]["total"], 1)
        self.assertEqual(result["items"][0]["selection_label"], "重要线索 · 待核实")
        self.assertEqual(result["items"][0]["decision_reason_codes"], ["importance_high", "evidence_limited"])
        self.assertNotIn("impact_summary", result["items"][0])
        self.assertNotIn("verification_summary", result["items"][0])
        self.assertEqual((overview["total_events"], overview["all_events"]), (1, 1))
        self.assertEqual(overview["decision_source"]["status"], "active")
        self.assertEqual(daily["counts"]["selected"], 1)
        self.assertEqual(daily["decision_source"]["status"], "active")
        self.assertEqual(dailies["items"][0]["event_count"], 1)
        self.assertEqual(bootstrap["events"]["decision_source"]["status"], "active")
        self.assertEqual(bootstrap["events"]["pagination"]["total"], 1)

    def test_missing_decision_snapshot_falls_back_explicitly(self):
        radar = Path(self.temp.name) / "radar.db"
        with patch.object(meridian_db, "DB_PATH", radar):
            app.init_db()
            with patch.dict("os.environ", {
                app.DECISION_READ_SOURCE_ENV: "decisions",
                app.DECISION_DB_PATH_ENV: str(Path(self.temp.name) / "missing.db"),
            }):
                result = app.api_events({"mode": ["selected"]})
        self.assertEqual(result["decision_source"], {
            "requested": "publication_decisions",
            "actual": "legacy",
            "status": "fallback",
            "reason": "decision_database_missing",
        })

    def test_decision_adapter_does_not_create_missing_database(self):
        missing = Path(self.temp.name) / "never-created.db"
        with self.assertRaisesRegex(DecisionSnapshotUnavailable, "decision_database_missing"):
            load_decision_items(missing)
        self.assertFalse(missing.exists())

    def test_subject_correction_preserves_material_review_and_fact_revision(self):
        event = self.run_event()
        self.store.conn.execute("INSERT INTO company_identities VALUES(?,?)", ("corrected_company", dump(["已核实主体"])))
        review.review_subject(self.store, event["id"], event["current_fact_version_id"], "corrected_company", "editor", "修正采集归属。")
        review.review_observation(self.store, event["id"], 1, "excluded", "editor", "暂时排除原材料。")
        review.review_observation(self.store, event["id"], 1, "included", "editor", "恢复已核对材料。")
        revised_facts = copy.deepcopy(FACTS)
        revised_facts["object"] = "296亿美元银团贷款"
        revised = review.revise_facts(self.store, event["id"], event["current_fact_version_id"], 1, revised_facts, "editor", "基于原材料复核事实。")
        self.assertNotEqual(revised, event["current_fact_version_id"])
        self.assertEqual(self.store.one("SELECT company_id FROM observations WHERE id=1")["company_id"], "bytedance")
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM event_observation_reviews")["n"], 2)

    def test_unresolved_subject_cannot_inherit_watch_company(self):
        self.store.conn.execute("DELETE FROM company_identities")
        event = self.run_event()
        decision = self.store.current(event["id"], "publication")["payload"]
        self.assertEqual(decision["state"], "pending")
        self.assertIn("subject_unresolved", decision["reason_codes"])

    def test_empty_extraction_gets_an_independent_second_pass(self):
        self.fake.empty_extraction = True
        self.run_event()
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM model_runs WHERE task='extraction_empty_verify'")["n"], 1)
        self.assertEqual(len(read_model.public_items(self.store)["items"]), 1)

    def test_unstated_background_cannot_become_official_score(self):
        self.fake.unsupported_dimensions = [{"dimension": "impact_scope", "reason": "输入没有跨国业务事实。"}]
        event = self.run_event()
        result = self.store.current(event["id"], "importance")["payload"]
        self.assertIsNone(result["score"])
        self.assertIsNone(result["components"]["impact_scope"]["score"])
        raw = self.store.one("SELECT result_json FROM model_runs WHERE task='importance'")
        self.assertEqual(json.loads(raw["result_json"])["components"]["impact_scope"]["score"], 20)

    def test_excluding_and_restoring_source_is_reversible(self):
        event = self.run_event()
        review.review_observation(self.store, event["id"], 1, "excluded", "editor", "归属需要核对。")
        self.assertEqual(self.pipeline.work(5)["failed"], [])
        self.assertEqual(self.store.current(event["id"], "evidence")["payload"]["status"], "unsupported")
        self.assertTrue(read_model.public_items(self.store)["items"][0]["update_notice"])
        review.review_observation(self.store, event["id"], 1, "included", "editor", "已核对归属。")
        self.pipeline.work(5)
        self.assertEqual(self.store.current(event["id"], "evidence")["payload"]["status"], "limited")
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM observations")["n"], 1)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM event_observation_reviews")["n"], 2)

    def test_source_identity_review_does_not_rescore_importance(self):
        event = self.run_event()
        before = self.store.current(event["id"], "evidence")["input_hash"]
        review.review_source(self.store, 1, {"role": "specialist", "publisher_id": "jiemian.com", "company_id": None, "subject_names": []}, "editor", "来源身份更正。")
        self.pipeline.work(5)
        after = self.store.current(event["id"], "evidence")["input_hash"]
        self.assertNotEqual(before, after)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM model_runs WHERE task='importance'")["n"], 1)

    def test_lost_worker_lease_cannot_publish(self):
        self.run_event()
        self.store.enqueue("assess", 1, "lease-test")
        job = self.store.claim_job()
        self.store.conn.execute("UPDATE jobs SET owner='another-worker' WHERE id=?", (job["id"],))
        self.assertFalse(self.store.owns(job))

    def test_bytedance_77_single_source_is_detailed_unverified(self):
        event = self.run_event()
        item = read_model.public_items(self.store)["items"][0]
        self.assertEqual(item["state"], "important_unverified")
        self.assertEqual(item["display_mode"], "detailed")
        self.assertEqual(item["importance"]["score"], 77)
        self.assertEqual(self.store.current(event["id"], "classification")["payload"]["primary_category"], "capital_finance")
        self.assertTrue(item["reason_codes"])
        self.assertEqual(self.store.one("PRAGMA integrity_check")["integrity_check"], "ok")
        self.assertEqual(self.store.all("PRAGMA foreign_key_check"), [])

    def test_classification_failure_does_not_hide_event(self):
        self.fake.category = "pending_classification"
        self.run_event()
        self.assertEqual(read_model.public_items(self.store)["items"][0]["state"], "important_unverified")

    def test_missing_background_keeps_range_and_high_potential_visible(self):
        self.fake.null_importance = True
        event = self.run_event()
        result = self.store.current(event["id"], "importance")["payload"]
        self.assertIsNone(result["score"])
        self.assertEqual(result["score_floor"], 70)
        self.assertEqual(result["score_ceiling"], 80)
        self.assertEqual(result["status"], "needs_context")
        item = read_model.public_items(self.store)["items"][0]
        self.assertEqual(item["state"], "important_unverified")
        self.assertIn("importance_high_potential", item["reason_codes"])

    def test_duplicate_evidence_does_not_rescore_importance(self):
        event = self.run_event()
        self.observation("two", "other.com")
        self.pipeline.work(10)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM events")["n"], 1)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM event_fact_versions")["n"], 1)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM model_runs WHERE task='importance'")["n"], 1)
        result = self.store.current(event["id"], "evidence")["payload"]
        self.assertEqual(len(result["claims"][0]["provenance"]["clusters"]), 1)

    def test_repeat_job_has_no_new_decision(self):
        event = self.run_event()
        calls = self.client.calls
        self.store.enqueue("assess", event["id"], "repeat")
        self.pipeline.work(5)
        self.assertEqual(self.client.calls, calls)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM publication_decisions")["n"], 1)

    def test_model_budget_is_bounded_and_job_resumable(self):
        self.observation()
        limited = Pipeline(self.store, ModelClient(self.store, 1, self.fake))
        result = limited.work(10)
        self.assertEqual(result["stopped"], "call_budget_exhausted")
        self.assertEqual(result["calls"], 1)
        self.assertEqual(self.store.one("SELECT status FROM jobs WHERE kind='assess'")["status"], "pending")
        self.assertEqual(self.pipeline.work(10)["failed"], [])
        self.assertEqual(len(read_model.public_items(self.store)["items"]), 1)

    def test_importance_input_has_no_evidence_or_classification(self):
        self.run_event()
        material = next(m for system, m in self.fake.inputs if "重要性评估器" in system)
        self.assertEqual(set(material), {"facts", "context_facts"})
        for forbidden in ("source_tier", "credibility", "evidence_score", "primary_category", "is_selected"):
            self.assertNotIn(forbidden, dump(material))

    def test_manual_score_cannot_be_overwritten(self):
        event = self.run_event()
        current = self.store.current(event["id"], "importance")
        human_id = review.adopt(self.store, "importance", current["id"], "editor", "人工确认分项。")
        self.store.enqueue("assess", event["id"], "more-evidence")
        self.pipeline.work(10)
        self.assertEqual(self.store.current(event["id"], "importance")["id"], human_id)
        self.assertEqual(self.store.current(event["id"], "importance")["method"], "human")

    def test_fact_change_requires_reconfirmation_of_human_score(self):
        event = self.run_event()
        old = self.store.current(event["id"], "importance")
        human_id = review.adopt(self.store, "importance", old["id"], "editor", "确认。")
        revised = copy.deepcopy(FACTS)
        revised["object"] = "新的银团贷款表述"
        # Human proposal still needs an exact quote and is tied to expected version.
        review.revise_facts(self.store, event["id"], event["current_fact_version_id"], 1, revised, "editor", "修正对象。")
        self.pipeline.work(10)
        self.assertEqual(self.store.current(event["id"], "importance")["id"], human_id)
        decision = self.store.current(event["id"], "publication")["payload"]
        self.assertEqual(decision["state"], "pending")
        self.assertTrue(read_model.public_items(self.store)["items"][0]["update_notice"])

    def test_histories_cannot_be_updated_or_deleted(self):
        self.run_event()
        for query in ("UPDATE event_fact_versions SET fact_hash='tampered'", "DELETE FROM publication_decisions", "DELETE FROM observations"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.store.conn.execute(query)

    def test_human_editor_must_quote_current_fact_version(self):
        event = self.run_event()
        with self.assertRaisesRegex(ValueError, "fact_version_changed"):
            review.edit_assessment(self.store, "classification", event["id"], 999, classified(), "editor", "修改。")

    def test_read_model_does_not_recompute_score_threshold(self):
        event = self.run_event()
        # Read path is independent even if the policy's threshold implementation changes in memory.
        with patch("intelligence.publication.decide", side_effect=AssertionError("must not run")):
            self.assertEqual(read_model.public_items(self.store)["items"][0]["state"], "important_unverified")


class EvidenceTests(unittest.TestCase):
    def observation(self, id=1, publisher="jiemian.com", role="newsroom", content=None):
        return {"id": id, "company_id": "bytedance", "url": "https://" + publisher + "/x", "text": content or TEXT,
                "content_hash": digest(content or [TEXT, id]),
                "source_json": dump({"publisher_id": publisher, "role": role,
                                     "subject_names": ["字节跳动"],
                                     "company_id": "bytedance" if role == "company_official" else None})}

    def test_single_official_direct_claim_can_be_sufficient(self):
        result = evidence.aggregate_claim({**FACTS["claims"][0], "subject": "字节跳动"}, [self.observation(role="company_official")], [evidence_link(basis="own_record")])
        self.assertEqual(result["status"], "sufficient")
        self.assertEqual(result["score"], 75)

    def test_official_self_report_does_not_prove_effect(self):
        claim = {**FACTS["claims"][0], "kind": "effect"}
        result = evidence.aggregate_claim(claim, [self.observation(role="company_official")], [evidence_link(basis="own_record")])
        self.assertEqual(result["status"], "limited")

    def test_ten_anonymous_sources_do_not_become_independent(self):
        obs = [self.observation(i, f"media{i}.com") for i in range(1, 11)]
        links = [evidence_link(i, basis="anonymous") for i in range(1, 11)]
        result = evidence.aggregate_claim(FACTS["claims"][0], obs, links)
        self.assertEqual(result["components"]["independence"], 0)
        self.assertEqual(result["status"], "limited")

    def test_distinct_named_interviews_support_independence(self):
        obs = [self.observation(1, "a.com"), self.observation(2, "b.com")]
        links = [evidence_link(1, origin="A", basis="named_interview"), evidence_link(2, origin="B", basis="named_interview")]
        result = evidence.aggregate_claim(FACTS["claims"][0], obs, links)
        self.assertEqual(result["status"], "sufficient")
        self.assertEqual(result["components"]["independence"], 15)

    def test_common_named_source_is_one_origin(self):
        obs = [self.observation(1, "a.com"), self.observation(2, "b.com")]
        links = [evidence_link(1, origin="A", basis="named_interview"), evidence_link(2, origin="A", basis="named_interview")]
        result = evidence.aggregate_claim(FACTS["claims"][0], obs, links)
        self.assertEqual(result["components"]["independence"], 0)

    def test_conflict_overrides_positive_score(self):
        obs = [self.observation(1, role="company_official"), self.observation(2, "other.com")]
        result = evidence.aggregate_claim(FACTS["claims"][0], obs, [evidence_link(1, basis="own_record"), evidence_link(2, relation="contradicts")])
        self.assertEqual(result["status"], "conflicted")


class ValidationTests(unittest.TestCase):
    def test_quotes_must_exist_in_original(self):
        value = {"events": [copy.deepcopy(FACTS)], "context_candidates": []}
        value["events"][0]["claims"][0]["quote"] = "虚构原文"
        with self.assertRaises(ValueError):
            validation.extraction(value, TEXT)

    def test_unknown_category_and_extra_publish_field_rejected(self):
        for result in (classified("general"), {**classified(), "is_selected": True}):
            with self.assertRaises(ValueError):
                validation.classification(result, FACTS)

    def test_boolean_scores_rejected(self):
        result = scored()
        result["components"]["novelty"]["score"] = True
        with self.assertRaises(ValueError):
            validation.importance(result, FACTS, [])

    def test_unknown_fact_reference_rejected(self):
        result = scored()
        result["components"]["novelty"]["fact_ids"] = ["imaginary"]
        with self.assertRaises(ValueError):
            validation.importance(result, FACTS, [])

    def test_missing_evidence_pairs_rejected(self):
        obs = [{"id": 1, "text": TEXT}, {"id": 2, "text": TEXT}]
        with self.assertRaises(ValueError):
            validation.evidence({"links": [evidence_link()]}, FACTS, obs)

    def test_modality_mismatch_cannot_be_full_support(self):
        link = {**evidence_link(), "modality_match": False}
        with self.assertRaises(ValueError):
            validation.evidence({"links": [link]}, FACTS, [{"id": 1, "text": TEXT}])


class PublicationTests(unittest.TestCase):
    def test_all_score_boundaries(self):
        for score, expected in ((39, "hidden"), (40, "normal"), (69, "normal"), (70, "important_confirmed"), (100, "important_confirmed")):
            result = decide(FACTS, {"score": score, "status": "completed"}, {"status": "sufficient"}, {"status": "ready"})
            self.assertEqual(result["state"], expected)

    def test_high_impact_conflict_is_visible_with_warning(self):
        result = decide(FACTS, {"score": 77, "status": "completed"}, {"status": "conflicted"}, {"status": "ready"})
        self.assertEqual(result["state"], "important_unverified")
        self.assertTrue(result["requires_verification"])

    def test_incomplete_but_high_potential_is_detailed(self):
        result = decide(FACTS, {"score": None, "score_floor": 62, "score_ceiling": 72, "status": "needs_context"},
                        {"status": "limited"}, {"status": "ready"})
        self.assertEqual(result["state"], "important_unverified")
        self.assertEqual(result["display_mode"], "detailed")

        sufficiently_sourced = decide(FACTS, {"score": None, "score_floor": 62, "score_ceiling": 72, "status": "needs_context"},
                                     {"status": "sufficient"}, {"status": "ready"})
        self.assertTrue(sufficiently_sourced["requires_verification"])

    def test_broad_uncertainty_does_not_trigger_attention(self):
        result = decide(FACTS, {"score": None, "score_floor": 39, "score_ceiling": 79, "status": "needs_context"},
                        {"status": "limited"}, {"status": "ready"})
        self.assertEqual(result["state"], "pending")

    def test_published_retraction_keeps_correction(self):
        result = decide({**FACTS, "stage": "withdrawn"}, {"score": None, "status": "needs_context"}, {"status": "sufficient"}, {"status": "ready"}, previously_public=True)
        self.assertEqual(result["state"], "normal")
        self.assertTrue(result["correction_required"])


class ClientTests(StoreCase):
    def test_model_response_cached_and_config_recorded(self):
        self.run_event()
        record = self.store.one("SELECT * FROM model_runs WHERE task='classification'")
        self.assertEqual(record["model_requested"], "deepseek-flash")
        self.assertEqual(record["model_target"], "DeepSeek-V4.1-Flash")
        self.assertEqual(self.store.one("SELECT prompt_version FROM model_runs WHERE task='content'")["prompt_version"], "content_v5")
        self.assertEqual(self.store.one("SELECT prompt_version FROM model_runs WHERE task='content_verify'")["prompt_version"], "content_verify_v7")
        content_input = next(material for system, material in self.fake.inputs if "事实内容编辑" in system)
        self.assertNotIn("evidence_status", content_input)
        calls = self.client.calls
        classify(self.client, public_facts(FACTS))
        self.assertEqual(self.client.calls, calls)

    def test_semantic_invalid_output_not_rerolled(self):
        self.fake.category = "not-a-category"
        result = classify(self.client, FACTS)
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(self.client.calls, 1)

    def test_no_fallback_to_unrelated_provider_credential(self):
        with patch.dict("os.environ", {"OPENAI_API_KEY": "unrelated"}, clear=True):
            client = ModelClient(self.store, 2)
            result = classify(client, FACTS)
            self.assertEqual(result["reason_codes"], ["missing_llm_key"])


class ContextTests(StoreCase):
    def test_readonly_legacy_import_is_repeatable_and_does_not_mutate(self):
        source_path = Path(self.temp.name) / "legacy.db"
        conn = sqlite3.connect(source_path)
        conn.executescript("""CREATE TABLE sources(id INTEGER PRIMARY KEY,url TEXT,type TEXT);
            CREATE TABLE companies(id TEXT PRIMARY KEY,aliases_json TEXT);
            CREATE TABLE raw_items(id INTEGER PRIMARY KEY,source_id INTEGER,company_id TEXT,company_name TEXT,
             title TEXT,summary TEXT,canonical_url TEXT,url TEXT,source_name TEXT,published_at TEXT,discovered_at TEXT,event_id INTEGER);""")
        conn.execute("INSERT INTO sources VALUES(1,'https://jiemian.com/rss','media_rss')")
        conn.execute("INSERT INTO companies VALUES('bytedance','[]')")
        conn.execute("INSERT INTO raw_items VALUES(1,1,'bytedance','字节跳动',?,'','https://jiemian.com/1','https://jiemian.com/1','界面','2026-09-01T00:00:00Z','2026-09-02T00:00:00Z',7900)", (TEXT,))
        conn.commit()
        conn.close()
        original = source_path.read_bytes()
        self.assertEqual(import_raw(self.store, source_path, limit=10)["imported"], 1)
        self.assertEqual(import_raw(self.store, source_path, limit=10)["imported"], 0)
        self.assertEqual(original, source_path.read_bytes())

    def test_future_and_disputed_background_excluded(self):
        event = self.run_event()
        for date, state in (("2027-01-01T00:00:00.000000+00:00", "confirmed"), ("2026-01-01T00:00:00.000000+00:00", "disputed")):
            id_ = self.store.record("context_facts", company_id="bytedance", context_key="company_revenue",
                                    payload_json=dump({"value": "100" if state == "confirmed" else "200", "unit": "USD", "reporting_period": "2025"}),
                                    observation_id=1, available_at=date, as_of_date="2025-12-31")
            self.store.record("context_reviews", context_fact_id=id_, status=state, actor="editor", reason="审核。")
        version = self.store.one("SELECT * FROM event_fact_versions WHERE id=?", (event["current_fact_version_id"],))
        _, facts = context.snapshot(self.store, event, version)
        self.assertEqual(facts, [])

    def test_media_regulatory_label_does_not_become_regulator(self):
        profile = source_profile({"url": "https://news.google.com/x", "configured_source_url": "https://news.google.com/rss",
                                  "configured_source_type": "media_rss", "company_id": "bytedance", "source_name": "监管主题", "source_id": 1})
        self.assertEqual(profile["role"], "aggregator")

    def test_domain_suffix_spoof_is_not_newsroom(self):
        profile = source_profile({"url": "https://reuters.com.attacker.example/x", "configured_source_url": "https://news.google.com/rss",
                                  "configured_source_type": "media_rss", "company_id": "bytedance", "source_name": "Reuters", "source_id": 1})
        self.assertEqual(profile["role"], "unknown")


if __name__ == "__main__":
    unittest.main()
