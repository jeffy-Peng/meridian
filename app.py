"""Meridian CLI entrypoint and public compatibility facade.

Core business logic lives in the layered ``meridian`` package:
domain -> text -> network / classification -> db / dedup / feeds / filings / wechat
-> llm -> pipeline / presentation -> queries -> server.
"""
from __future__ import annotations

import argparse
import json
import secrets
import time

import requests

from meridian.classification import (
    alias_match_position,
    authoritative_action_ok_sql,
    classify_event,
    company_alias_hit,
    company_aliases,
    company_identity_aliases,
    confidence_for_evidence,
    entity_alias_hit,
    event_mode_filter,
    event_quality_ok_sql,
    evidence_score_for,
    explicit_subject_company_match,
    explicit_subject_company_match_from_rows,
    prune_misattributed_media_events,
    public_source_company_match,
    push_level_for,
    repair_media_event_attribution,
    score_event,
    topic_company_match_from_rows,
)
from meridian import db as meridian_db
from meridian.db import (
    ClosingConnection,
    DB_PATH,
    add_column,
    configured_wechat_accounts,
    connect,
    init_db,
    remove_unconfigured_companies,
    rows_to_dicts,
    sync_config,
    sync_wechat_account_registry,
)
from meridian.dedup import (
    company_match_profile,
    company_topic_aliases,
    distinctive_title_bigrams,
    event_representative_rank,
    find_duplicate_event,
    same_event_action_families,
    same_event_content,
)
from meridian.domain import (
    AI_ASSESSMENT_VERSION,
    DATA_STALE_AFTER_HOURS,
    DECISION_DB_PATH_ENV,
    DECISION_READ_SOURCE_ENV,
    EVENT_STREAM_MODES,
    FTC_BACKFILL_MAX_PAGES,
    FTC_PRESS_RELEASE_LIST_URL,
    FTC_PRESS_RELEASE_RSS_URL,
    MAX_FEED_BYTES,
    PRESENTATION_LLM_MODEL,
    PUBLIC_SOURCE_COMPANY_ID,
    ROOT,
    SECURITY_HEADERS,
    STATIC_DIR,
    WECHAT_SIGNAL_TYPES,
    configured_llm_model,
    load_config,
)
from meridian.feeds import (
    date_from_url_or_text,
    ftc_items_with_gap_recovery,
    parse_ftc_press_release_page,
    parse_html_links,
    parse_rss,
    parse_source_items,
)
from meridian.filings import (
    hkex_announcement_items,
    sec_company_items,
    sec_request_headers,
)
from meridian.llm import (
    ai_assessment_is_grounded,
    enrich_visible_events,
    llm_localize_event,
    localize_event_content,
    needs_llm_enrichment,
    normalize_generated_summary,
    parse_ai_assessment_json,
)
from meridian.network import (
    fetch_article_document,
    fetch_article_text,
    fetch_public_resource,
    fetch_public_text,
    public_http_url,
    resolve_google_news_url,
)
from meridian.pipeline import (
    adapter_source_items,
    consolidate_duplicate_events,
    insert_event,
    insert_raw_item,
    merge_event_records,
    persist_event,
    process_source_items,
    refresh_result_is_healthy,
    refresh_sources,
    seed_demo_events,
    update_event_evidence,
)
from meridian.presentation import (
    attach_event_evidence,
    claim_evidence_status,
    decorate_event_items,
    event_decision_fields,
    event_readiness,
    has_supported_ai_assessment,
    related_event_companies,
)
from meridian.queries import (
    api_companies,
    api_dailies,
    api_daily,
    api_decision_events,
    api_events,
    api_overview,
    api_runtime_bootstrap,
    api_sources,
    api_status,
    api_wechat_accounts,
    deployment_refresh_status,
    refresh_status,
    visibility_health,
)
from meridian.server import (
    RadarHandler,
    configured_refresh_token,
    refresh_token_valid,
    run_server,
    safe_static_path,
)
from meridian.text import (
    canonicalize_url,
    cjk_title_similarity,
    data_freshness,
    escape_like_term,
    iso_now,
    parse_date_metadata,
    query_int,
    token_similarity,
)
from meridian.wechat import (
    WechatAccountNotFoundError,
    wechat_account_items,
    wechat_ingestion_status,
    werss_account_items,
    werss_capability_status,
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--seed", action="store_true")
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--enrich", action="store_true")
    parser.add_argument("--enrich-limit", type=int, default=40)
    parser.add_argument("--enrich-workers", type=int, default=4)
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--refresh-interval-minutes", type=int, default=0)
    args = parser.parse_args()

    if args.reset and meridian_db.DB_PATH.exists():
        meridian_db.DB_PATH.unlink()

    init_db()
    sync_config()

    if args.seed:
        inserted = seed_demo_events()
        print(f"Seeded demo events: {inserted}")

    if args.refresh:
        result = refresh_sources()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if not refresh_result_is_healthy(result):
            raise SystemExit(1)

    if args.enrich:
        result = enrich_visible_events(args.enrich_limit, workers=args.enrich_workers)
        print(json.dumps(result, ensure_ascii=False, indent=2))

    if args.serve or not (args.seed or args.refresh or args.enrich):
        run_server(args.port, args.refresh_interval_minutes)


if __name__ == "__main__":
    main()
