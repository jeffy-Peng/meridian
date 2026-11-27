from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import html
import json
import sys
import urllib.parse
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meridian import classification as meridian_classification
from meridian import domain as meridian_domain
from meridian import feeds as meridian_feeds
from meridian import network as meridian_network
from meridian import pipeline as meridian_pipeline
from meridian import text as meridian_text


LANES = {
    "fact_anchor": (10, "事实锚点", "公司官网、官方产品站和官方账号"),
    "behavior_signal": (20, "行为观察", "招聘、产品文档和产品表面变化"),
    "media_direct": (30, "媒体直连", "直接访问媒体站点或其 RSS"),
    "aggregator_discovery": (40, "聚合补漏", "仅用于发现，原文必须另行解析"),
    "weak_signal": (50, "弱信号", "只进入线索池，不直接支撑事实"),
}


BYTEDANCE_PILOT_ADDITIONS = [
    {
        "company_id": "bytedance",
        "name": "TikTok Newsroom（试跑补充）",
        "url": "https://newsroom.tiktok.com/",
        "type": "official_html",
        "tier": "A",
        "category": "official",
        "credibility": 90,
        "enabled": True,
        "max_items": 5,
        "scope": "pilot_addition",
    },
    {
        "company_id": "bytedance",
        "name": "ByteDance Seed（试跑补充）",
        "url": "https://seed.bytedance.com/",
        "type": "official_html",
        "tier": "A",
        "category": "official",
        "credibility": 90,
        "enabled": True,
        "max_items": 5,
        "scope": "pilot_addition",
    },
]


def lane_for(source: dict[str, Any]) -> str:
    host = urllib.parse.urlsplit(str(source.get("url") or "")).hostname or ""
    if str(source.get("tier") or "").upper() == "D":
        return "weak_signal"
    if host.lower() == "news.google.com":
        return "aggregator_discovery"
    if str(source.get("tier") or "").upper() == "A":
        return "fact_anchor"
    if str(source.get("category") or "") in {
        "hiring", "developer", "developer_docs", "product_surface", "pricing",
    }:
        return "behavior_signal"
    return "media_direct"


def load_plan(company_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    config = meridian_domain.load_config()
    company = next((item for item in config["companies"] if item["id"] == company_id), None)
    if company is None:
        raise ValueError("company_not_found")

    plan: list[dict[str, Any]] = []
    for raw in company.get("sources", []):
        source = {**raw, "company_id": company_id}
        direct_behavior_reference = (
            not raw.get("enabled", True)
            and raw.get("tier") == "B"
            and raw.get("type") == "reference"
            and urllib.parse.urlsplit(raw.get("url", "")).scheme in {"http", "https"}
        )
        if raw.get("enabled", True) or direct_behavior_reference:
            plan.append(source)

    for raw in config.get("public_sources", []):
        if raw.get("enabled", True) and raw.get("type") in {"public_media_rss", "public_media_html"}:
            plan.append({**raw, "company_id": meridian_domain.PUBLIC_SOURCE_COMPANY_ID})

    if company_id == "bytedance":
        existing = {source["url"] for source in plan}
        plan.extend(source for source in BYTEDANCE_PILOT_ADDITIONS if source["url"] not in existing)

    for source in plan:
        lane = lane_for(source)
        source["lane"] = lane
        source["priority"] = LANES[lane][0]
    plan.sort(key=lambda source: (source["priority"], source["company_id"] == meridian_domain.PUBLIC_SOURCE_COMPANY_ID, source["name"]))
    return company, plan


def fetch_source(source: dict[str, Any], company: dict[str, Any], per_source: int) -> dict[str, Any]:
    result = {
        "name": source["name"],
        "url": source["url"],
        "company_id": source["company_id"],
        "lane": source["lane"],
        "tier": source.get("tier", ""),
        "category": source.get("category", ""),
        "scope": source.get("scope", ""),
        "status": "error",
        "error": None,
        "items_found": 0,
        "relevant_items": 0,
        "candidates": [],
    }
    try:
        if urllib.parse.urlsplit(source["url"]).scheme not in {"http", "https"}:
            items, _page_hash, collection_status = meridian_pipeline.adapter_source_items(source, per_source)
            if collection_status != "ok":
                result.update(status="unavailable", error=collection_status)
                return result
        else:
            _, _, body, final_url = meridian_network.fetch_public_resource(
                source["url"], timeout=15, max_bytes=meridian_domain.MAX_FEED_BYTES,
            )
            items = meridian_feeds.parse_source_items(body, final_url)

        items = items[: max(per_source * 4, per_source)]
        result["items_found"] = len(items)
        aliases_json = json.dumps(company.get("aliases", []), ensure_ascii=False)
        relevant = []
        for item in items:
            text = f"{item.get('title', '')} {item.get('summary', '')}"
            owned_source = source["company_id"] == company["id"]
            if owned_source or meridian_classification.company_alias_hit(text, company["name"], aliases_json):
                relevant.append(item)
            if len(relevant) >= per_source:
                break
        result["relevant_items"] = len(relevant)
        result["candidates"] = [
            {
                "title": str(item.get("title") or "").strip(),
                "url": str(item.get("url") or "").strip(),
                "published_at": str(item.get("published_at") or ""),
                "summary": str(item.get("summary") or "").strip(),
                "source_name": source["name"],
                "source_url": source["url"],
                "lane": source["lane"],
                "tier": source.get("tier", ""),
            }
            for item in relevant
            if item.get("title") and item.get("url")
        ]
        result["status"] = "ok"
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"[:240]
    return result


def run_lane(sources: list[dict[str, Any]], company: dict[str, Any], per_source: int) -> list[dict[str, Any]]:
    if not sources:
        return []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(sources))) as executor:
        futures = [executor.submit(fetch_source, source, company, per_source) for source in sources]
        return [future.result() for future in futures]


def deduplicate(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    candidates: list[dict[str, Any]] = []
    for result in results:
        for item in result["candidates"]:
            key = meridian_text.canonicalize_url(item["url"])
            if not key or key in seen:
                continue
            seen.add(key)
            candidates.append({**item, "canonical_url": key})
    return candidates


def enrich_candidates(candidates: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    aggregator_count = 0
    for candidate in candidates:
        if candidate["lane"] == "weak_signal":
            continue
        if candidate["lane"] == "aggregator_discovery":
            if aggregator_count >= 3:
                continue
            aggregator_count += 1
        selected.append(candidate)
        if len(selected) >= limit:
            break

    def enrich(candidate: dict[str, Any]) -> dict[str, Any]:
        article = meridian_network.fetch_article_document(candidate["url"])
        resolved = str(article.get("resolved_url") or candidate["url"])
        original_host = urllib.parse.urlsplit(candidate["url"]).hostname or ""
        resolved_host = urllib.parse.urlsplit(resolved).hostname or ""
        return {
            **candidate,
            "article_status": article.get("status"),
            "resolved_url": resolved,
            "resolved_host": resolved_host,
            "left_aggregator": original_host != "news.google.com" or resolved_host != "news.google.com",
            "article_chars": len(str(article.get("text") or "")),
            "error_code": article.get("error_code"),
        }

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(selected) or 1)) as executor:
        return list(executor.map(enrich, selected))


def summarize(plan: list[dict[str, Any]], results: list[dict[str, Any]], candidates: list[dict[str, Any]], enriched: list[dict[str, Any]]) -> dict[str, Any]:
    lanes = {}
    for key, (_, label, purpose) in LANES.items():
        lane_results = [result for result in results if result["lane"] == key]
        lane_candidates = [candidate for candidate in candidates if candidate["lane"] == key]
        lane_enriched = [candidate for candidate in enriched if candidate["lane"] == key]
        lanes[key] = {
            "label": label,
            "purpose": purpose,
            "sources": len([source for source in plan if source["lane"] == key]),
            "sources_ok": sum(result["status"] == "ok" for result in lane_results),
            "sources_unavailable": sum(result["status"] == "unavailable" for result in lane_results),
            "items_found": sum(result["items_found"] for result in lane_results),
            "unique_candidates": len(lane_candidates),
            "articles_sampled": len(lane_enriched),
            "articles_success": sum(item["article_status"] == "success" for item in lane_enriched),
        }
    direct = [item for item in enriched if item["lane"] != "aggregator_discovery"]
    aggregate = [item for item in enriched if item["lane"] == "aggregator_discovery"]
    return {
        "source_count": len(plan),
        "source_ok": sum(result["status"] == "ok" for result in results),
        "unique_candidates": len(candidates),
        "articles_sampled": len(enriched),
        "articles_success": sum(item["article_status"] == "success" for item in enriched),
        "direct_article_success": sum(item["article_status"] == "success" for item in direct),
        "direct_article_sampled": len(direct),
        "aggregator_article_success": sum(item["article_status"] == "success" for item in aggregate),
        "aggregator_article_sampled": len(aggregate),
        "lanes": lanes,
    }


def render_html(report: dict[str, Any]) -> str:
    esc = lambda value: html.escape(str(value or ""))
    metric = report["metrics"]
    lane_rows = "".join(
        "<tr>"
        f"<td>{esc(data['label'])}</td><td>{data['sources_ok']}/{data['sources']}</td>"
        f"<td>{data['items_found']}</td><td>{data['unique_candidates']}</td>"
        f"<td>{data['articles_success']}/{data['articles_sampled']}</td><td>{esc(data['purpose'])}</td>"
        "</tr>"
        for data in metric["lanes"].values()
    )
    source_rows = "".join(
        "<tr>"
        f"<td>{esc(LANES[item['lane']][1])}</td><td>{esc(item['tier'])}</td>"
        f"<td>{esc(item['name'])}</td><td>{esc(item['status'])}</td>"
        f"<td>{item['items_found']}</td><td>{item['relevant_items']}</td><td>{esc(item['error'])}</td>"
        "</tr>"
        for item in report["source_results"]
    )
    article_rows = "".join(
        "<tr>"
        f"<td>{esc(LANES[item['lane']][1])}</td><td>{esc(item['title'])}</td>"
        f"<td>{esc(item['source_name'])}</td><td>{esc(item['article_status'])}</td>"
        f"<td>{item['article_chars']}</td><td>{esc(item['resolved_host'])}</td>"
        f"<td>{esc(item['error_code'])}</td>"
        "</tr>"
        for item in report["article_samples"]
    )
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Meridian 信源顺序试跑</title><style>
body{{font:15px/1.65 system-ui,"Microsoft YaHei",sans-serif;max-width:1240px;margin:36px auto;padding:0 24px;color:#172033;background:#f5f7fb}}
h1{{margin-bottom:4px}}h2{{margin-top:30px}}.muted{{color:#687086}}.cards{{display:flex;gap:12px;flex-wrap:wrap}}.card{{background:white;border:1px solid #dfe4ee;border-radius:10px;padding:14px 18px;min-width:150px}}
.card strong{{display:block;font-size:24px}}table{{width:100%;border-collapse:collapse;background:white;border:1px solid #dfe4ee}}th,td{{padding:9px 10px;border-bottom:1px solid #e8ebf2;text-align:left;vertical-align:top}}th{{background:#eef2f8}}code{{font-size:12px}}
</style><body><h1>Meridian 信源顺序试跑</h1><p class="muted">{esc(report['company']['name'])} · {esc(report['generated_at'])} · 独立试跑，不写入生产数据库</p>
<div class="cards"><div class="card">可访问信源<strong>{metric['source_ok']}/{metric['source_count']}</strong></div><div class="card">去重候选<strong>{metric['unique_candidates']}</strong></div><div class="card">正文成功<strong>{metric['articles_success']}/{metric['articles_sampled']}</strong></div><div class="card">直连正文<strong>{metric['direct_article_success']}/{metric['direct_article_sampled']}</strong></div><div class="card">聚合正文<strong>{metric['aggregator_article_success']}/{metric['aggregator_article_sampled']}</strong></div></div>
<h2>按证据强度执行的顺序</h2><table><thead><tr><th>层级</th><th>可用源</th><th>发现条目</th><th>去重候选</th><th>正文成功</th><th>职责</th></tr></thead><tbody>{lane_rows}</tbody></table>
<h2>每个信源的实际结果</h2><table><thead><tr><th>层级</th><th>Tier</th><th>信源</th><th>状态</th><th>发现</th><th>相关</th><th>错误</th></tr></thead><tbody>{source_rows}</tbody></table>
<h2>正文抽样</h2><table><thead><tr><th>层级</th><th>标题</th><th>信源</th><th>状态</th><th>正文字符</th><th>最终域名</th><th>错误</th></tr></thead><tbody>{article_rows}</tbody></table>
<p class="muted">本页只验证抓取顺序和可核实性；不对候选执行事件成立、重要性或发布裁决。</p></body></html>"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a read-only, evidence-ordered source retrieval pilot.")
    parser.add_argument("--company", default="bytedance")
    parser.add_argument("--per-source", type=int, default=5)
    parser.add_argument("--article-samples", type=int, default=12)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "outputs")
    args = parser.parse_args()
    if args.per_source < 1 or args.article_samples < 1:
        parser.error("limits must be positive")

    company, plan = load_plan(args.company)
    results: list[dict[str, Any]] = []
    for lane in LANES:
        lane_sources = [source for source in plan if source["lane"] == lane]
        results.extend(run_lane(lane_sources, company, args.per_source))
    candidates = deduplicate(results)
    enriched = enrich_candidates(candidates, args.article_samples)
    generated_at = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    report = {
        "mode": "read_only_pilot",
        "company": {"id": company["id"], "name": company["name"]},
        "generated_at": generated_at,
        "metrics": summarize(plan, results, candidates, enriched),
        "source_plan": plan,
        "source_results": results,
        "candidates": candidates,
        "article_samples": enriched,
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = args.output_dir / f"meridian-source-retrieval-pilot-{args.company}-{stamp}"
    json_path = base.with_suffix(".json")
    html_path = base.with_suffix(".html")
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    html_path.write_text(render_html(report), encoding="utf-8")
    print(json.dumps({"html": str(html_path), "json": str(json_path), "metrics": report["metrics"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
