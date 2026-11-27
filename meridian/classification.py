"""Entity attribution, event classification, rule scoring, and SQL quality gates."""
from __future__ import annotations

import json
import re
import sqlite3
from functools import lru_cache
from typing import Any

from meridian.domain import (
    AMBIGUOUS_ENTITY_ALIASES,
    AUTHORITATIVE_ACTION_TERMS,
    AUTHORITATIVE_SOURCE_TYPES,
    EVENT_STREAM_MODES,
    EVENT_TYPE_LABELS,
    HARD_LOW_VALUE_TERMS,
    HIGH_VALUE_EVENT_TERMS,
    KEYWORDS,
    LOW_VALUE_EVENT_TERMS,
    LOW_VALUE_SOURCE_HINTS,
    NEGATED_AI_PATTERNS,
    PRESENTATION_LLM_MODEL,
    PUBLIC_SOURCE_COMPANY_ID,
    SELECTED_EVENT_TYPES,
    SOURCE_TIER_LABELS,
    SUPPORTED_AI_ASSESSMENT_VERSIONS,
    WEAK_HIGH_VALUE_TERMS,
    WECHAT_SIGNAL_TYPES,
)
from meridian.text import build_event_key, contains_any, contains_term, normalize_for_match


STRONG_HIGH_VALUE_TERMS = tuple(
    term for term in HIGH_VALUE_EVENT_TERMS if term not in WEAK_HIGH_VALUE_TERMS
)


@lru_cache(maxsize=8192)
def event_quality_ok_sql(
    title: str | None,
    summary: str | None,
    source_name: str | None,
    source_type: str | None,
    source_tier: str | None,
    source_category: str | None,
    event_type: str | None,
    score: int | float | None,
    url: str | None,
) -> int:
    title_text = str(title or "")
    summary_text = str(summary or "")
    source_text = str(source_name or "")
    url_text = str(url or "")
    text = " ".join([title_text, summary_text, source_text, url_text])
    evidence_text = text
    if "相关动态" in title_text or "配置 LLM 摘要后" in summary_text:
        evidence_text = " ".join([source_text, url_text])
    source_type = str(source_type or "")
    source_tier = str(source_tier or "")
    source_category = str(source_category or "")
    event_type = str(event_type or "")
    score_value = int(score or 0)

    if source_type == "demo":
        return 1

    has_high_value = contains_any(evidence_text, STRONG_HIGH_VALUE_TERMS)
    has_low_value = contains_any(text, LOW_VALUE_EVENT_TERMS)

    if contains_any(text, HARD_LOW_VALUE_TERMS) and not has_high_value:
        return 0

    is_authoritative = source_tier == "A" and source_type in AUTHORITATIVE_SOURCE_TYPES
    if is_authoritative and (
        score_value >= 72
        or (score_value >= 68 and contains_any(evidence_text, AUTHORITATIVE_ACTION_TERMS))
    ):
        return 1

    if contains_any(str(source_name or ""), LOW_VALUE_SOURCE_HINTS) and score_value < 76 and not has_high_value:
        return 0

    if has_low_value and not has_high_value:
        return 0

    if event_type == "general":
        return 1 if score_value >= 82 and has_high_value else 0

    if (
        not has_high_value
        and event_type in {"ai", "platform", "organization"}
        and source_category in {"official", "developer_docs", "product_surface"}
    ):
        return 0

    if score_value < 72 and not has_high_value:
        return 0

    if source_tier == "C" and score_value < 72 and not has_high_value:
        return 0

    if source_type in {"public_media_html", "public_wechat_account_feed", "media_rss"} and score_value < 70 and not has_high_value:
        return 0

    if source_category in {"developer_docs", "product_surface"} and contains_any(
        text,
        ["how to", "tutorial", "best practices", "case study", "customer story", "training", "certification", "教程", "指南", "最佳实践", "客户案例", "培训", "认证"],
    ) and not contains_any(
        text,
        ["launch", "release", "announce", "preview", "general availability", "pricing", "发布", "推出", "上线", "开源", "定价", "商业化"],
    ):
        return 0

    if event_type == "ai" and score_value < 70 and not has_high_value:
        return 0

    return 1


def authoritative_action_ok_sql(
    title: str | None,
    summary: str | None,
    source_type: str | None,
    source_tier: str | None,
    score: int | float | None,
    url: str | None,
) -> int:
    if str(source_tier or "") != "A":
        return 0
    if str(source_type or "") not in AUTHORITATIVE_SOURCE_TYPES:
        return 0
    if int(score or 0) < 68:
        return 0
    evidence_text = " ".join((str(title or ""), str(summary or ""), str(url or "")))
    return int(contains_any(evidence_text, AUTHORITATIVE_ACTION_TERMS))


def classify_event(text: str) -> tuple[str, dict[str, int]]:
    scores: dict[str, int] = {}
    for event_type, words in KEYWORDS.items():
        classification_text = text
        if event_type == "ai":
            for pattern in NEGATED_AI_PATTERNS:
                classification_text = pattern.sub(" ", classification_text)
        hits = 0
        for word in words:
            if contains_term(classification_text, word):
                hits += 1
        if hits:
            scores[event_type] = hits
    if not scores:
        return "general", scores

    priority = [
        "strategy", "organization", "leadership", "capital", "regulation",
        "ai", "platform", "local_services", "commerce", "globalization",
        "market_competition", "risk_reputation",
    ]
    return max(priority, key=lambda key: (scores.get(key, 0), -priority.index(key))), scores


def evidence_score_for(source_tier: str, credibility: int, source_count: int = 1) -> int:
    base = {"A": 80, "B": 64, "C": 46, "D": 25}.get(source_tier, 35)
    credibility_adjustment = max(-10, min(10, (int(credibility or 50) - 70) // 2))
    corroboration = min(15, max(0, int(source_count or 1) - 1) * 5)
    return max(0, min(100, base + credibility_adjustment + corroboration))


def confidence_for_evidence(evidence_score: int) -> str:
    if evidence_score >= 85:
        return "高"
    if evidence_score >= 60:
        return "中"
    return "低"


def push_level_for(importance_score: int, evidence_score: int) -> str:
    if importance_score >= 80 and evidence_score >= 60:
        return "实时预警"
    if importance_score >= 55:
        return "进入日报"
    return "观察池"


def score_event(item: dict[str, Any]) -> tuple[int, str, str, str, str]:
    text = f"{item['title']} {item.get('summary', '')}"
    event_type, keyword_hits = classify_event(text)
    credibility = int(item.get("credibility", 50))
    source_tier = item.get("source_tier", "C")

    score = 25
    score += min(30, sum(keyword_hits.values()) * 5)
    if event_type in {"strategy", "organization", "leadership", "capital", "regulation"}:
        score += 25
    elif event_type in {"ai", "platform", "local_services", "commerce", "globalization", "market_competition", "risk_reputation"}:
        score += 15
    if contains_any(text, HIGH_VALUE_EVENT_TERMS):
        score += 15
    if contains_any(text, LOW_VALUE_EVENT_TERMS):
        score -= 25

    score = max(0, min(100, score))
    evidence_score = evidence_score_for(source_tier, credibility)
    confidence = confidence_for_evidence(evidence_score)
    push_level = push_level_for(score, evidence_score)

    label = EVENT_TYPE_LABELS.get(event_type, "综合动态")
    tier_label = SOURCE_TIER_LABELS.get(source_tier, source_tier)
    if score >= 80:
        base = "可能影响公司未来 6-24 个月资源分配、组织走向或竞争位置。"
    elif score >= 55:
        base = "值得进入每日简报，后续需要观察是否出现更多信源确认。"
    else:
        base = "相关性存在，但战略影响暂不明确，先进入观察池。"
    why = (
        f"{label}信号；{base}重要性 {score}/100，证据强度 {evidence_score}/100；"
        f"来源层级：{source_tier} 类「{tier_label}」，信源基准 {credibility}/100。"
    )

    return score, event_type, confidence, push_level, why


def entity_alias_hit(text: str, alias: str) -> bool:
    value = str(alias or "").strip()
    normalized = normalize_for_match(value)
    if len(normalized) < 2 or normalized in AMBIGUOUS_ENTITY_ALIASES:
        return False
    return contains_term(text, value)


def company_alias_hit(text: str, company_name: str, aliases_json: str = "") -> bool:
    candidates = [company_name]
    try:
        candidates.extend(json.loads(aliases_json or "[]"))
    except Exception:
        pass
    for alias in candidates:
        if entity_alias_hit(text, str(alias or "")):
            return True
    return False


def company_aliases(row: sqlite3.Row) -> list[str]:
    aliases: list[str] = []
    try:
        aliases = [str(alias).strip() for alias in json.loads(row["aliases_json"] or "[]")]
    except Exception:
        pass
    return [str(row["name"] or "").strip(), *aliases]


def company_identity_aliases(row: sqlite3.Row) -> list[str]:
    aliases = company_aliases(row)
    identity_aliases = aliases[:2]
    if not re.search(r"[\u4e00-\u9fff]", str(row["name"] or "")):
        chinese_alias = next((alias for alias in aliases[1:] if re.search(r"[\u4e00-\u9fff]", alias)), "")
        if chinese_alias:
            identity_aliases.append(chinese_alias)
    return list(dict.fromkeys(alias for alias in identity_aliases if alias))


def alias_match_position(text: str, alias: str) -> int | None:
    if not entity_alias_hit(text, alias):
        return None
    position = normalize_for_match(text).find(normalize_for_match(alias))
    return position if position >= 0 else None


def explicit_subject_company_match_from_rows(rows: list[sqlite3.Row], text: str) -> sqlite3.Row | None:
    best: tuple[tuple[int, int, str], sqlite3.Row] | None = None
    for row in rows:
        company_best: tuple[int, int] | None = None
        for alias in company_identity_aliases(row):
            position = alias_match_position(text, alias)
            if position is None:
                continue
            candidate = (-position, len(normalize_for_match(alias)))
            if company_best is None or candidate > company_best:
                company_best = candidate
        if company_best is None:
            continue
        candidate_key = (*company_best, str(row["id"]))
        if best is None or candidate_key > best[0]:
            best = (candidate_key, row)
    return best[1] if best else None


def _monitored_company_rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT id, name, aliases_json
        FROM companies
        WHERE id != ?
        ORDER BY id
        """,
        (PUBLIC_SOURCE_COMPANY_ID,),
    ).fetchall()


def explicit_subject_company_match(conn: sqlite3.Connection, text: str) -> sqlite3.Row | None:
    return explicit_subject_company_match_from_rows(_monitored_company_rows(conn), text)


def topic_company_match_from_rows(rows: list[sqlite3.Row], text: str) -> sqlite3.Row | None:
    best: tuple[tuple[int, int, str], sqlite3.Row] | None = None
    for row in rows:
        score = 0
        first_position = len(normalize_for_match(text)) + 1
        for alias in company_aliases(row):
            position = alias_match_position(text, alias)
            if position is None:
                continue
            score += max(2, min(12, len(normalize_for_match(alias))))
            first_position = min(first_position, position)
        candidate_key = (-first_position, score, str(row["id"]))
        if score and (best is None or candidate_key > best[0]):
            best = (candidate_key, row)
    return best[1] if best else None


def public_source_company_match(conn: sqlite3.Connection, text: str) -> sqlite3.Row | None:
    rows = _monitored_company_rows(conn)
    return (
        explicit_subject_company_match_from_rows(rows, text)
        or topic_company_match_from_rows(rows, text)
    )


def repair_media_event_attribution(conn: sqlite3.Connection) -> int:
    companies = _monitored_company_rows(conn)
    companies_by_id = {row["id"]: row for row in companies}
    rows = conn.execute(
        """
        SELECT id, company_id, title, summary, published_at, event_type
        FROM events
        WHERE source_type IN ('media_rss', 'public_media_html', 'public_media_rss')
        """
    ).fetchall()
    source_companies = {
        row["event_id"]: companies_by_id[row["company_id"]]
        for row in conn.execute(
            """
            SELECT e.id AS event_id, MIN(c.id) AS company_id
            FROM events e
            JOIN event_sources es ON es.event_id = e.id
            JOIN raw_items r ON r.id = es.raw_item_id
            JOIN sources s ON s.id = r.source_id
            JOIN companies c ON c.id = s.company_id
            WHERE c.id != ?
            GROUP BY e.id
            """,
            (PUBLIC_SOURCE_COMPANY_ID,),
        ).fetchall()
        if row["company_id"] in companies_by_id
    }
    repaired = 0
    for row in rows:
        matched = explicit_subject_company_match_from_rows(companies, str(row["title"] or ""))
        if matched is None:
            matched = source_companies.get(row["id"])
        if matched is None:
            matched = topic_company_match_from_rows(companies, str(row["title"] or ""))
        if matched is None or matched["id"] == row["company_id"]:
            continue
        event_key = build_event_key(
            str(matched["id"]),
            str(row["event_type"] or "general"),
            str(row["published_at"] or ""),
            str(row["title"] or ""),
            str(row["summary"] or ""),
        )
        conn.execute(
            "UPDATE events SET company_id = ?, company_name = ?, event_key = ? WHERE id = ?",
            (matched["id"], matched["name"], event_key, row["id"]),
        )
        raw_rows = conn.execute(
            "SELECT id, title, summary, published_at FROM raw_items WHERE event_id = ?",
            (row["id"],),
        ).fetchall()
        for raw in raw_rows:
            raw_event_key = build_event_key(
                str(matched["id"]),
                str(row["event_type"] or "general"),
                str(raw["published_at"] or ""),
                str(raw["title"] or ""),
                str(raw["summary"] or ""),
            )
            conn.execute(
                "UPDATE raw_items SET company_id = ?, company_name = ?, event_key = ? WHERE id = ?",
                (matched["id"], matched["name"], raw_event_key, raw["id"]),
            )
        repaired += 1
    return repaired


def prune_misattributed_media_events(conn: sqlite3.Connection) -> int:
    rows = conn.execute(
        """
        SELECT e.id, e.title, e.summary, c.name AS company_name, c.aliases_json,
               GROUP_CONCAT(COALESCE(r.title, '') || ' ' || COALESCE(r.summary, ''), ' ') AS raw_evidence
        FROM events e
        JOIN companies c ON c.id = e.company_id
        LEFT JOIN raw_items r ON r.event_id = e.id
        WHERE e.source_type IN ('media_rss', 'public_media_html')
        GROUP BY e.id, e.title, e.summary, c.name, c.aliases_json
        """
    ).fetchall()
    rejected: list[int] = []
    for row in rows:
        evidence_text = str(row["raw_evidence"] or "") or f"{row['title'] or ''} {row['summary'] or ''}"
        if not company_alias_hit(evidence_text, row["company_name"], row["aliases_json"]):
            rejected.append(int(row["id"]))
    if not rejected:
        return 0
    placeholders = ",".join("?" for _ in rejected)
    conn.execute(
        f"UPDATE raw_items SET status = 'rejected_misattribution', event_id = NULL WHERE event_id IN ({placeholders})",
        rejected,
    )
    conn.execute(f"DELETE FROM event_sources WHERE event_id IN ({placeholders})", rejected)
    conn.execute(f"DELETE FROM events WHERE id IN ({placeholders})", rejected)
    return len(rejected)


def event_mode_filter(
    mode: str,
    min_score: int,
    alias: str = "e",
    allow_templates: bool = False,
) -> tuple[str, list[Any], str]:
    normalized = mode if mode in EVENT_STREAM_MODES else "selected"
    source_type = f"COALESCE({alias}.source_type, '')"
    source_tier = f"COALESCE({alias}.source_tier, '')"
    source_category = f"COALESCE({alias}.source_category, '')"
    quality_gate = (
        f"event_quality_ok({alias}.title, {alias}.summary, {alias}.source_name, "
        f"{source_type}, {source_tier}, {source_category}, {alias}.event_type, {alias}.score, {alias}.url) = 1"
    )
    template_gate = "1 = 1" if allow_templates else (
        f"{alias}.summary NOT LIKE '%配置 LLM 摘要后%' "
        f"AND {alias}.summary NOT LIKE '%系统已抓取原文并纳入时间线%' "
        f"AND {alias}.title NOT LIKE '%相关动态%'"
    )
    llm_gate = "1 = 1" if allow_templates else (
        f"(COALESCE({alias}.llm_required, 0) = 0 OR "
        f"({alias}.content_origin = 'llm' AND {alias}.llm_model = '{PRESENTATION_LLM_MODEL}'))"
    )
    supported_versions = ",".join(str(version) for version in SUPPORTED_AI_ASSESSMENT_VERSIONS)
    assessment_gate = (
        f"{alias}.assessment_model = '{PRESENTATION_LLM_MODEL}' "
        f"AND COALESCE({alias}.assessment_version, 0) IN ({supported_versions}) "
        f"AND COALESCE({alias}.evidence_score, -1) >= 0"
    )
    evidence_gate = (
        f"((COALESCE({alias}.assessment_version, 0) = 1 AND {alias}.evidence_score >= 60) OR "
        f"(COALESCE({alias}.claim_type, 'fact') = 'fact' AND {alias}.evidence_score >= 60) OR "
        f"(COALESCE({alias}.claim_type, 'fact') IN ('causal', 'mechanism', 'market') "
        f"AND {alias}.evidence_score >= 70 AND COALESCE({alias}.evidence_independence, -1) >= 5) OR "
        f"(COALESCE({alias}.claim_type, 'fact') = 'forecast' "
        f"AND {alias}.evidence_score >= 75 AND COALESCE({alias}.evidence_independence, -1) >= 10))"
    )
    protected_action = (
        f"authoritative_action_ok({alias}.title, {alias}.summary, {source_type}, "
        f"{source_tier}, {alias}.score, {alias}.url) = 1"
    )
    converged_non_signal = (
        f"({source_type} IN ('official_rss', 'official_html', 'sec_filings', 'hkex_announcements') "
        f"OR {source_type} IN ('public_media_rss', 'public_media_html', 'public_wechat_account_feed') "
        f"OR ({source_type} = 'media_rss' AND {source_tier} = 'C' "
        f"AND {source_category} IN ('top_media', 'regulatory', 'filing')))"
    )
    wechat_placeholders = ",".join("?" for _ in WECHAT_SIGNAL_TYPES)
    converged_sources = f"({converged_non_signal} OR {source_type} IN ({wechat_placeholders}))"
    if normalized == "all":
        return (
            f"{converged_sources} AND {alias}.score >= ?",
            [*WECHAT_SIGNAL_TYPES, min_score],
            normalized,
        )

    selected_min_score = max(68, min_score)
    placeholders = ",".join("?" for _ in SELECTED_EVENT_TYPES)
    return (
        f"{converged_sources} AND (("
        f"{alias}.score >= ? "
        f"AND ({alias}.source_tier = ? OR {alias}.score >= ? OR {alias}.event_type IN ({placeholders})) "
        f"AND {quality_gate} AND {template_gate} AND {llm_gate} "
        f"AND {assessment_gate} AND {evidence_gate}"
        f") OR ({protected_action}))",
        [*WECHAT_SIGNAL_TYPES, selected_min_score, "A", 76, *SELECTED_EVENT_TYPES],
        normalized,
    )
