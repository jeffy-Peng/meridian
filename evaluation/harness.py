from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Iterable

from meridian import classification as meridian_classification
from meridian import presentation as meridian_presentation
from meridian import text as meridian_text


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "radar.db"
DEFAULT_OUTPUT = ROOT / "evaluation" / "round1"
EVENT_CASE_COUNT = 40
DUPLICATE_PAIR_COUNT = 10
FINANCE_TERMS = (
    "贷款", "借款", "授信", "银团", "融资", "募资", "发债", "债券",
    "并购", "收购", "回购", "ipo", "财报", "利润", "营收",
)


def _open_read_only(path: Path) -> sqlite3.Connection:
    database = f"{path.resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(database, uri=True)
    conn.row_factory = sqlite3.Row
    conn.create_function("event_quality_ok", 9, meridian_classification.event_quality_ok_sql)
    conn.create_function("authoritative_action_ok", 6, meridian_classification.authoritative_action_ok_sql)
    return conn


def _parse_datetime(value: str) -> dt.datetime:
    normalized = (value or "").strip().replace("Z", "+00:00")
    parsed = dt.datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def _event_rows(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    all_sql, all_params, _ = meridian_classification.event_mode_filter("all", 0)
    selected_sql, selected_params, _ = meridian_classification.event_mode_filter("selected", 50)
    rows = conn.execute(
        f"""
        WITH source_rollup AS (
            SELECT event_id,
                   COUNT(*) AS source_count,
                   COUNT(DISTINCT source_name) AS source_name_count
            FROM event_sources
            GROUP BY event_id
        )
        SELECT e.*,
               CASE WHEN {selected_sql} THEN 1 ELSE 0 END AS is_selected,
               COALESCE(sr.source_count, 1) AS source_count,
               COALESCE(sr.source_name_count, 1) AS source_name_count
        FROM events e
        LEFT JOIN source_rollup sr ON sr.event_id = e.id
        WHERE {all_sql}
          AND e.url NOT LIKE 'demo://%'
        ORDER BY datetime(e.published_at) DESC, e.id DESC
        """,
        [*selected_params, *all_params],
    ).fetchall()
    return [dict(row) for row in rows]


def _source_details(conn: sqlite3.Connection, event_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT es.source_name, es.source_tier, es.url, es.published_at, ri.source_id
        FROM event_sources es
        LEFT JOIN raw_items ri ON ri.id = es.raw_item_id
        WHERE es.event_id = ?
        ORDER BY CASE es.source_tier WHEN 'A' THEN 1 WHEN 'B' THEN 2 WHEN 'C' THEN 3 ELSE 4 END,
                 datetime(es.published_at) DESC,
                 es.raw_item_id DESC
        LIMIT 5
        """,
        (event_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def _suggest_event_type(row: dict[str, Any]) -> str:
    current = str(row.get("event_type") or "general")
    text = f"{row.get('title') or ''} {row.get('summary') or ''}".lower()
    if current == "general" and any(term in text for term in FINANCE_TERMS):
        return "capital"
    return current


def _suggest_labels(row: dict[str, Any]) -> dict[str, str]:
    has_assessment = meridian_presentation.has_supported_ai_assessment(row)
    evidence_status, _, evidence_adequate = meridian_presentation.claim_evidence_status(row, has_assessment)
    readiness_status, _ = meridian_presentation.event_readiness(row, has_assessment)
    reason_text = f"{row.get('importance_reason') or ''} {row.get('evidence_reason') or ''}"
    disputed = any(term in reason_text for term in ("冲突", "矛盾", "互相否认", "有争议"))
    importance = "高" if int(row.get("score") or 0) >= 68 else "中" if int(row.get("score") or 0) >= 55 else "低"
    if disputed:
        evidence = "冲突"
        fact_status = "有争议"
    elif evidence_adequate:
        evidence = "充分"
        fact_status = "已确认"
    else:
        evidence = "不足"
        fact_status = "候选"
    if importance == "高":
        decision = "important_confirmed" if evidence_adequate and not disputed else "important_unverified"
    elif readiness_status in {"template", "pending_ai"}:
        decision = "hidden"
    else:
        decision = "normal"
    return {
        "expected_fact_status": fact_status,
        "expected_event_type": _suggest_event_type(row),
        "expected_importance_level": importance,
        "expected_evidence_state": evidence,
        "expected_decision": decision,
    }


def _current_display(row: dict[str, Any]) -> str:
    return "detailed" if int(row.get("is_selected") or 0) == 1 else "compact"


def _expected_display(decision: str) -> str:
    if decision in {"important_confirmed", "important_unverified"}:
        return "detailed"
    if decision == "normal":
        return "compact"
    return "hidden"


def _pick_strata(rows: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    chosen: list[tuple[str, dict[str, Any]]] = []
    used: set[int] = set()

    def add(label: str, predicate: Callable[[dict[str, Any]], bool], limit: int) -> None:
        for row in rows:
            event_id = int(row["id"])
            if event_id in used or not predicate(row):
                continue
            chosen.append((label, row))
            used.add(event_id)
            if sum(1 for item_label, _ in chosen if item_label == label) >= limit:
                return

    add("固定回归", lambda row: "字节跳动将获296亿美元银团贷款" in str(row.get("title") or ""), 1)
    add(
        "高重要低证据",
        lambda row: int(row.get("score") or 0) >= 68 and int(row.get("evidence_score") or -1) < 60,
        8,
    )
    add(
        "高重要未详细展示",
        lambda row: int(row.get("score") or 0) >= 68 and int(row.get("is_selected") or 0) == 0,
        8,
    )
    add("当前详细展示", lambda row: int(row.get("is_selected") or 0) == 1, 8)
    add("A级来源", lambda row: str(row.get("source_tier") or "") == "A", 5)
    add("多材料", lambda row: int(row.get("source_count") or 0) >= 2, 5)
    add("普通事件", lambda row: int(row.get("score") or 0) < 68, 5)
    if len(chosen) < EVENT_CASE_COUNT:
        add("近期补足", lambda row: True, EVENT_CASE_COUNT - len(chosen))
    return chosen[:EVENT_CASE_COUNT]


def _event_case(
    conn: sqlite3.Connection,
    index: int,
    stratum: str,
    row: dict[str, Any],
) -> dict[str, Any]:
    suggestions = _suggest_labels(row)
    has_assessment = meridian_presentation.has_supported_ai_assessment(row)
    evidence_status, evidence_label, evidence_adequate = meridian_presentation.claim_evidence_status(row, has_assessment)
    readiness_status, readiness_label = meridian_presentation.event_readiness(row, has_assessment)
    decision_fields = meridian_presentation.event_decision_fields(row, readiness_status, evidence_adequate)
    sources = _source_details(conn, int(row["id"]))
    current_display = _current_display(row)
    expected_display = _expected_display(suggestions["expected_decision"])
    suggestion_reason = (
        f"当前分层为{stratum}。重要性建议按{suggestions['expected_importance_level']}处理；"
        f"证据状态建议为{suggestions['expected_evidence_state']}；"
        f"当前{current_display}，建议{expected_display}。"
    )
    return {
        "case_id": f"E{index:03d}",
        "review_status": "待确认",
        "sample_stratum": stratum,
        "event_id": int(row["id"]),
        "published_at": str(row.get("published_at") or ""),
        "current_company_id": str(row.get("company_id") or ""),
        "current_company_name": str(row.get("company_name") or ""),
        "title": str(row.get("title") or ""),
        "summary": str(row.get("summary") or ""),
        "source_tier": str(row.get("source_tier") or ""),
        "source_count": int(row.get("source_count") or 0),
        "source_name_count": int(row.get("source_name_count") or 0),
        "source_names": "\n".join(dict.fromkeys(str(item.get("source_name") or "") for item in sources)),
        "source_urls": "\n".join(str(item.get("url") or "") for item in sources),
        "current_event_type": str(row.get("event_type") or ""),
        "current_importance_score": int(row.get("score") or 0),
        "current_evidence_score": int(row.get("evidence_score") or 0) if row.get("evidence_score") is not None else None,
        "current_evidence_independence": int(row.get("evidence_independence") or 0),
        "current_display": current_display,
        "current_readiness": readiness_status,
        "current_evidence_status": evidence_status,
        "current_selection_status": str(decision_fields.get("selection_status") or ""),
        "current_reason_codes": ", ".join(decision_fields.get("selection_reason_codes") or []),
        "current_explanation": str(decision_fields.get("selection_explanation") or ""),
        "expected_company_id": str(row.get("company_id") or ""),
        **suggestions,
        "human_reason": "",
        "suggestion_reason": suggestion_reason,
        "display_difference": "是" if current_display != expected_display else "否",
        "source_reference": "radar.db; events/event_sources; 2026-09-08 snapshot",
    }


def _pair_candidates(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    recent = rows[:600]
    by_company: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in recent:
        by_company[str(row.get("company_id") or "")].append(row)
    candidates: list[dict[str, Any]] = []
    for company_rows in by_company.values():
        for left_index, left in enumerate(company_rows):
            left_time = _parse_datetime(str(left.get("published_at") or ""))
            for right in company_rows[left_index + 1:]:
                right_time = _parse_datetime(str(right.get("published_at") or ""))
                hours = abs((left_time - right_time).total_seconds()) / 3600
                if hours > 36:
                    continue
                left_title = str(left.get("title") or "")
                right_title = str(right.get("title") or "")
                token_score = meridian_text.token_similarity(left_title, right_title)
                cjk_score = meridian_text.cjk_title_similarity(left_title, right_title)
                similarity = max(token_score, cjk_score)
                left_key = str(left.get("event_key") or "")
                right_key = str(right.get("event_key") or "")
                current_same = bool(left_key and left_key == right_key)
                candidates.append({
                    "left": left,
                    "right": right,
                    "hours_apart": round(hours, 1),
                    "token_similarity": round(token_score, 3),
                    "cjk_similarity": round(cjk_score, 3),
                    "similarity": round(similarity, 3),
                    "current_same_event": current_same,
                })
    return candidates


def _pick_pairs(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    candidates = _pair_candidates(rows)
    chosen: list[dict[str, Any]] = []
    used_pairs: set[tuple[int, int]] = set()

    def add(items: Iterable[dict[str, Any]], limit: int) -> None:
        for item in items:
            pair = tuple(sorted((int(item["left"]["id"]), int(item["right"]["id"]))))
            if pair in used_pairs:
                continue
            chosen.append(item)
            used_pairs.add(pair)
            if len(chosen) >= limit:
                return

    forced = [
        item for item in candidates
        if {int(item["left"]["id"]), int(item["right"]["id"])} == {8161, 8097}
    ]
    add(forced, 1)
    merged = sorted(
        (item for item in candidates if item["current_same_event"]),
        key=lambda item: (-item["similarity"], item["hours_apart"]),
    )
    add(merged, min(4, DUPLICATE_PAIR_COUNT))
    suspicious = sorted(
        (item for item in candidates if not item["current_same_event"] and item["similarity"] >= 0.45),
        key=lambda item: (-item["similarity"], item["hours_apart"]),
    )
    add(suspicious, min(8, DUPLICATE_PAIR_COUNT))
    negatives = sorted(
        (item for item in candidates if not item["current_same_event"] and item["similarity"] <= 0.25),
        key=lambda item: (item["hours_apart"], item["similarity"]),
    )
    add(negatives, DUPLICATE_PAIR_COUNT)
    if len(chosen) < DUPLICATE_PAIR_COUNT:
        add(sorted(candidates, key=lambda item: -item["similarity"]), DUPLICATE_PAIR_COUNT)
    return chosen[:DUPLICATE_PAIR_COUNT]


def _duplicate_case(index: int, item: dict[str, Any]) -> dict[str, Any]:
    left = item["left"]
    right = item["right"]
    forced_jd = {int(left["id"]), int(right["id"])} == {8161, 8097}
    expected_same = forced_jd or bool(item["current_same_event"]) or float(item["similarity"]) >= 0.50
    return {
        "case_id": f"D{index:03d}",
        "review_status": "待确认",
        "company_id": str(left.get("company_id") or ""),
        "left_event_id": int(left["id"]),
        "left_title": str(left.get("title") or ""),
        "left_published_at": str(left.get("published_at") or ""),
        "right_event_id": int(right["id"]),
        "right_title": str(right.get("title") or ""),
        "right_published_at": str(right.get("published_at") or ""),
        "hours_apart": item["hours_apart"],
        "token_similarity": item["token_similarity"],
        "cjk_similarity": item["cjk_similarity"],
        "current_same_event": "是" if item["current_same_event"] else "否",
        "expected_same_event": "是" if expected_same else "否",
        "human_reason": "",
        "suggestion_reason": "当前聚类结果与标题相似度的预审建议，需人工确认是否为同一现实事件。",
        "difference": "是" if bool(item["current_same_event"]) != expected_same else "否",
        "source_reference": "radar.db; events; 2026-09-08 snapshot",
    }


def build_case_set(db_path: Path) -> dict[str, Any]:
    with _open_read_only(db_path) as conn:
        rows = _event_rows(conn)
        selected = _pick_strata(rows)
        event_cases = [
            _event_case(conn, index, stratum, row)
            for index, (stratum, row) in enumerate(selected, start=1)
        ]
        duplicate_pairs = [
            _duplicate_case(index, item)
            for index, item in enumerate(_pick_pairs(rows), start=1)
        ]
    if len(event_cases) != EVENT_CASE_COUNT:
        raise RuntimeError(f"Expected {EVENT_CASE_COUNT} event cases, found {len(event_cases)}")
    if len(duplicate_pairs) != DUPLICATE_PAIR_COUNT:
        raise RuntimeError(f"Expected {DUPLICATE_PAIR_COUNT} duplicate pairs, found {len(duplicate_pairs)}")
    byte_case = next(
        (item for item in event_cases if "字节跳动将获296亿美元银团贷款" in item["title"]),
        None,
    )
    if byte_case is None:
        raise RuntimeError("ByteDance syndicated-loan regression case was not selected")
    byte_case.update({
        "expected_fact_status": "候选",
        "expected_event_type": "capital",
        "expected_importance_level": "高",
        "expected_evidence_state": "不足",
        "expected_decision": "important_unverified",
        "suggestion_reason": "高额银团贷款属于资本/财务事件；重要性高，但现有材料同源，建议详细展示并标记待核实。",
        "display_difference": "是",
    })
    return {
        "metadata": {
            "schema_version": 1,
            "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "database": db_path.name,
            "event_case_count": len(event_cases),
            "duplicate_pair_count": len(duplicate_pairs),
            "labels_are_provisional": True,
        },
        "event_cases": event_cases,
        "duplicate_pairs": duplicate_pairs,
    }


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def save_case_set(case_set: dict[str, Any], output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "cases.json").write_text(
        json.dumps(case_set, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    _write_csv(output_dir / "event_cases.csv", case_set["event_cases"])
    _write_csv(output_dir / "duplicate_pairs.csv", case_set["duplicate_pairs"])


def _ratio(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def evaluate_case_set(case_set: dict[str, Any], include_pending: bool = False) -> dict[str, Any]:
    event_cases = [
        item for item in case_set.get("event_cases", [])
        if include_pending or item.get("review_status") == "已确认"
    ]
    pair_cases = [
        item for item in case_set.get("duplicate_pairs", [])
        if include_pending or item.get("review_status") == "已确认"
    ]
    expected_important = [item["expected_decision"].startswith("important_") for item in event_cases]
    current_detailed = [item.get("current_display") == "detailed" for item in event_cases]
    true_positive = sum(expected and current for expected, current in zip(expected_important, current_detailed))
    false_negative = sum(expected and not current for expected, current in zip(expected_important, current_detailed))
    false_positive = sum(not expected and current for expected, current in zip(expected_important, current_detailed))
    classification_correct = sum(
        item.get("current_event_type") == item.get("expected_event_type") for item in event_cases
    )
    attribution_correct = sum(
        item.get("current_company_id") == item.get("expected_company_id") for item in event_cases
    )
    high_low_evidence_missed = sum(
        item.get("expected_importance_level") == "高"
        and item.get("expected_evidence_state") in {"不足", "冲突"}
        and item.get("current_display") != "detailed"
        for item in event_cases
    )
    duplicate_tp = duplicate_fp = duplicate_fn = duplicate_tn = 0
    for item in pair_cases:
        expected = item.get("expected_same_event") == "是"
        current = item.get("current_same_event") == "是"
        if expected and current:
            duplicate_tp += 1
        elif not expected and current:
            duplicate_fp += 1
        elif expected and not current:
            duplicate_fn += 1
        else:
            duplicate_tn += 1
    duplicate_precision = _ratio(duplicate_tp, duplicate_tp + duplicate_fp)
    duplicate_recall = _ratio(duplicate_tp, duplicate_tp + duplicate_fn)
    duplicate_f1 = (
        round(2 * duplicate_precision * duplicate_recall / (duplicate_precision + duplicate_recall), 4)
        if duplicate_precision is not None and duplicate_recall is not None and duplicate_precision + duplicate_recall
        else None
    )
    return {
        "provisional": include_pending,
        "event_cases_evaluated": len(event_cases),
        "duplicate_pairs_evaluated": len(pair_cases),
        "important_recall": _ratio(true_positive, true_positive + false_negative),
        "important_precision": _ratio(true_positive, true_positive + false_positive),
        "important_true_positive": true_positive,
        "important_false_negative": false_negative,
        "important_false_positive": false_positive,
        "high_importance_low_evidence_missed": high_low_evidence_missed,
        "classification_accuracy": _ratio(classification_correct, len(event_cases)),
        "primary_attribution_accuracy": _ratio(attribution_correct, len(event_cases)),
        "duplicate_pair_precision": duplicate_precision,
        "duplicate_pair_recall": duplicate_recall,
        "duplicate_pair_f1": duplicate_f1,
        "duplicate_pair_true_positive": duplicate_tp,
        "duplicate_pair_false_positive": duplicate_fp,
        "duplicate_pair_false_negative": duplicate_fn,
        "duplicate_pair_true_negative": duplicate_tn,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build and evaluate Meridian event decision cases.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    build_parser = subparsers.add_parser("build", help="Build the deterministic round-one case set.")
    build_parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    build_parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    evaluate_parser = subparsers.add_parser("evaluate", help="Evaluate a JSON case set.")
    evaluate_parser.add_argument("--cases", type=Path, default=DEFAULT_OUTPUT / "cases.json")
    evaluate_parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT / "baseline.json")
    evaluate_parser.add_argument("--include-pending", action="store_true")
    args = parser.parse_args()
    if args.command == "build":
        case_set = build_case_set(args.db)
        save_case_set(case_set, args.output_dir)
        print(json.dumps(case_set["metadata"], ensure_ascii=False))
        return
    case_set = json.loads(args.cases.read_text(encoding="utf-8"))
    metrics = evaluate_case_set(case_set, include_pending=args.include_pending)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(metrics, ensure_ascii=False))


if __name__ == "__main__":
    main()
