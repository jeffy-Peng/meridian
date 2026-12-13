"""Read persisted decisions; never re-run category/score thresholds for display."""
import html
import json

from .policy import TAXONOMY


def inspect_event(store, event_id):
    event = store.one("SELECT * FROM events WHERE id=?", (event_id,))
    if not event:
        raise ValueError("event_not_found")
    result = {"event": event}
    tables = ("event_fact_versions", "event_classifications", "event_importance_assessments",
              "event_evidence_assessments", "event_content_versions", "publication_decisions", "event_relations", "event_observation_reviews", "event_subject_reviews")
    for table in tables:
        records = store.all(f"SELECT * FROM {table} WHERE event_id=? ORDER BY id", (event_id,))
        for row in records:
            for key in ("payload_json", "facts_json"):
                if key in row:
                    row[key.removesuffix("_json")] = json.loads(row.pop(key))
        result[table] = records
    result["observations"] = store.all("SELECT o.* FROM observations o JOIN event_observations eo ON eo.observation_id=o.id WHERE eo.event_id=? ORDER BY o.id", (event_id,))
    return result


def public_items(store):
    items = []
    for event in store.all("SELECT * FROM events WHERE current_publication_decision_id IS NOT NULL ORDER BY id DESC"):
        latest = store.current(event["id"], "publication")
        payload = latest["payload"]
        published = latest
        warning = None
        if event["current_fact_version_id"] != latest["fact_version_id"]:
            newer = store.one("SELECT facts_json FROM event_fact_versions WHERE id=?", (event["current_fact_version_id"],))
            stage = json.loads(newer["facts_json"])["stage"]
            warning = "事件事实已更新，当前展示上一个完整发布版本。"
            if stage in {"denied", "withdrawn"}:
                warning = "更正提示：新材料涉及否认或撤回，正在核对。"
        if payload["state"] == "hidden":
            continue
        if payload["state"] == "pending":
            previous = store.one("""SELECT * FROM publication_decisions WHERE event_id=?
                AND json_extract(payload_json,'$.state') IN ('important_confirmed','important_unverified','normal')
                ORDER BY id DESC LIMIT 1""", (event["id"],))
            if not previous:
                continue
            published = {**previous, "payload": json.loads(previous["payload_json"])}
            warning = warning or "事件有更新，正在核对；当前显示上一个完整发布版本。"
        if payload.get("correction_required"):
            warning = "更正提示：事件出现否认、撤回或实质冲突，请以最新核对结果为准。"
        content = store.one("SELECT payload_json FROM event_content_versions WHERE id=?", (published["content_version_id"],))
        importance = store.one("SELECT payload_json FROM event_importance_assessments WHERE id=?", (published["importance_assessment_id"],))
        evidence = store.one("SELECT payload_json FROM event_evidence_assessments WHERE id=?", (published["evidence_assessment_id"],))
        items.append({"event_id": event["id"], "decision_id": published["id"], "fact_version_id": published["fact_version_id"],
                      **published["payload"], "content": json.loads(content["payload_json"]),
                      "importance": json.loads(importance["payload_json"]), "evidence": json.loads(evidence["payload_json"]),
                      "update_notice": warning})
    return {"mode": "shadow", "items": items}


def status(store):
    return {"mode": "shadow", "observations": store.one("SELECT COUNT(*) AS n FROM observations")["n"],
            "events": store.one("SELECT COUNT(*) AS n FROM events")["n"],
            "jobs": store.all("SELECT status,COUNT(*) AS count FROM jobs GROUP BY status"),
            "decisions": store.all("SELECT json_extract(payload_json,'$.state') AS state,COUNT(*) AS count FROM publication_decisions WHERE id IN (SELECT current_publication_decision_id FROM events) GROUP BY state"),
            "model_runs": store.all("SELECT task,status,COUNT(*) AS count,SUM(elapsed_ms) AS elapsed_ms FROM model_runs GROUP BY task,status"),
            "article_fetches": store.all("SELECT status,COUNT(*) AS count FROM article_fetch_attempts GROUP BY status"),
            "usage": store.one("SELECT COALESCE(SUM(json_extract(usage_json,'$.prompt_tokens')),0) AS prompt_tokens,COALESCE(SUM(json_extract(usage_json,'$.completion_tokens')),0) AS completion_tokens FROM model_runs"),
            "context_candidates": store.one("SELECT COUNT(*) AS n FROM context_facts")["n"]}


def review_queue(store):
    queue = {"events": [], "context": [], "relations": [], "failed_jobs": [], "unformed_observations": []}
    for event in store.all("SELECT id FROM events ORDER BY id"):
        items = []
        for kind in ("classification", "importance", "evidence", "publication"):
            record = store.current(event["id"], kind)
            if record and (record["payload"].get("status") in {"needs_context", "needs_review", "failed", "conflicted", "pending", "unsupported"}
                           or record["payload"].get("state") in {"pending", "important_unverified"}):
                items.append({"kind": kind, "record_id": record["id"], "detail": record["payload"]})
            if kind in {"classification", "importance"}:
                table = "event_classifications" if kind == "classification" else "event_importance_assessments"
                proposal = store.one(f"SELECT id,payload_json FROM {table} WHERE event_id=? ORDER BY id DESC LIMIT 1", (event["id"],))
                if proposal and (not record or proposal["id"] != record["id"]):
                    detail = json.loads(proposal["payload_json"])
                    if detail.get("status") == "needs_review":
                        items.append({"kind": kind + "_proposal", "record_id": proposal["id"], "detail": detail})
        if items:
            queue["events"].append({"event_id": event["id"], "items": items})
    queue["context"] = store.all("""SELECT c.*,COALESCE((SELECT status FROM context_reviews r WHERE r.context_fact_id=c.id
        ORDER BY r.id DESC LIMIT 1),'needs_review') AS status FROM context_facts c
        WHERE COALESCE((SELECT status FROM context_reviews r WHERE r.context_fact_id=c.id ORDER BY r.id DESC LIMIT 1),'needs_review') IN ('needs_review','disputed')""")
    queue["relations"] = store.all("SELECT * FROM event_relations WHERE status='needs_review'")
    queue["failed_jobs"] = store.all("SELECT id,kind,target_id,error_code FROM jobs WHERE status='failed'")
    queue["unformed_observations"] = store.all("""SELECT o.id,o.text,r.payload_json FROM observations o JOIN extraction_results r ON r.observation_id=o.id
        WHERE json_array_length(r.payload_json,'$.events')=0""")
    return queue


def report_html(store):
    def pretty(value):
        return html.escape(json.dumps(value, ensure_ascii=False, indent=2))
    sections = []
    labels = {"important_confirmed": "重要事件 · 已确认", "important_unverified": "重要线索 · 待核实",
              "normal": "普通事件", "pending": "待处理", "hidden": "未公开", "sufficient": "证据充分",
              "limited": "证据有限", "conflicted": "存在冲突", "unsupported": "缺少支持"}
    dimensions = {"change_magnitude": "变化幅度", "impact_scope": "影响范围", "persistence": "持续时间", "strategic_relevance": "战略关联", "novelty": "新颖程度"}
    for event in store.all("SELECT id FROM events ORDER BY id"):
        info = inspect_event(store, event["id"])
        fact = info["event_fact_versions"][-1]["facts"]
        decision = store.current(event["id"], "publication")
        label = decision["payload"]["state"] if decision else "待处理"
        reason = decision["payload"]["reason"] if decision else "等待评估任务"
        category = store.current(event["id"], "classification")
        importance = store.current(event["id"], "importance")
        evidence = store.current(event["id"], "evidence")
        category_label = TAXONOMY.get(category["payload"].get("primary_category"), "待分类").split("：")[0] if category else "待分类"
        assessment = importance["payload"] if importance else {}
        score = assessment.get("score")
        if score is not None:
            score_label = str(score)
        elif assessment.get("score_floor") is not None:
            score_label = f"未完整（已知{assessment['score_floor']}，可能至{assessment['score_ceiling']}）"
        else:
            score_label = "尚无完整分数"
        evidence_label = labels.get(evidence["payload"].get("status"), "待评估") if evidence else "待评估"
        rows = "".join(f"<tr><td>{dimensions[key]}</td><td>{value['score'] if value['score'] is not None else '未知'}</td><td>{html.escape(value['reason'])}</td></tr>" for key, value in assessment.get("components", {}).items())
        readable = f"<p>分类：{html.escape(category_label)}　｜　重要性：{score_label}　｜　{html.escape(evidence_label)}</p>"
        if rows:
            readable += "<table><thead><tr><th>评估维度</th><th>分数</th><th>依据或缺口</th></tr></thead><tbody>" + rows + "</tbody></table>"
        details = "".join(f"<details><summary>{html.escape(title)}</summary><pre>{pretty(info[key])}</pre></details>" for title, key in (
            ("事件事实与版本", "event_fact_versions"), ("分类及理由", "event_classifications"),
            ("重要性分项与缺失背景", "event_importance_assessments"), ("主张证据与来源关系", "event_evidence_assessments"),
            ("发布内容及核对", "event_content_versions"), ("发布决定历史", "publication_decisions"), ("原始材料", "observations")))
        sections.append(f"<article><small>事件 {event['id']} · {html.escape(labels.get(label, label))}</small><h2>{html.escape(fact['canonical_fact'])}</h2><p>{html.escape(reason)}</p>{readable}<details><summary>查看完整记录与版本</summary>{details}</details></article>")
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Meridian · 新决策流程审查</title><style>
body{margin:0;background:#f5f6f8;color:#1c2735;font:16px/1.65 system-ui,'Microsoft YaHei',sans-serif}main{max-width:1000px;margin:auto;padding:36px 24px}h1{font-size:28px}h2{font-size:20px}article{background:white;border:1px solid #dde3eb;border-radius:12px;padding:24px;margin:24px 0}small{color:#456388}details{border-top:1px solid #edf0f4;padding:12px 0}summary{cursor:pointer;font-weight:600}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:13px;background:#f5f7fa;padding:16px;border-radius:6px}table{width:100%;border-collapse:collapse;font-size:14px;margin:16px 0}th,td{text-align:left;border-bottom:1px solid #e6ebf1;padding:10px;vertical-align:top}th{background:#f1f4f8}td:first-child{white-space:nowrap}
</style><main><h1>Meridian · 新决策流程审查</h1><p>影子运行结果。旧页面未切换；工程校验通过不代表模型事实判断已经通过人工审定。</p><details><summary>运行状态与模型用量</summary><pre>""" + pretty(status(store)) + "</pre></details>" + "".join(sections) + "</main></html>"
