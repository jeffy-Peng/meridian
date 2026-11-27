from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import articles, context, read_model, review
from .legacy import import_raw
from .llm_client import ModelClient
from .pipeline import Pipeline
from .store import Store, dump, now

ROOT = Path(__file__).resolve().parents[1]


def positive(value):
    result = int(value)
    if result < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return result


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Meridian shadow event pipeline; never deploys or changes the legacy database.")
    parser.add_argument("--db", type=Path, default=ROOT / "data" / "meridian-decisions.db")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init")
    imp = sub.add_parser("import")
    imp.add_argument("--legacy-db", type=Path, default=ROOT / "radar.db")
    imp.add_argument("--legacy-event-id", type=positive)
    imp.add_argument("--limit", type=positive, default=20)
    imp.add_argument("--fetch-articles", action="store_true")
    work = sub.add_parser("work")
    work.add_argument("--limit", type=positive, default=20)
    work.add_argument("--max-calls", type=positive, default=30)
    enrich = sub.add_parser("enrich-articles")
    enrich.add_argument("--limit", type=positive, default=20)
    sub.add_parser("status")
    sub.add_parser("queue")
    inspect = sub.add_parser("inspect")
    inspect.add_argument("--event", type=positive, required=True)
    for name in ("export", "report"):
        output = sub.add_parser(name)
        output.add_argument("--output", type=Path, required=True)
    retry = sub.add_parser("retry")
    retry.add_argument("--job", type=positive, required=True)
    reassess = sub.add_parser("reassess")
    reassess.add_argument("--event", type=positive, required=True)
    reassess.add_argument("--reason", required=True)
    for name in ("adopt", "edit-assessment"):
        action = sub.add_parser(name)
        action.add_argument("--kind", choices=["classification", "importance"], required=True)
        action.add_argument("--actor", required=True)
        action.add_argument("--reason", required=True)
        if name == "adopt":
            action.add_argument("--record", type=positive, required=True)
        else:
            action.add_argument("--event", type=positive, required=True)
            action.add_argument("--fact-version", type=positive, required=True)
            action.add_argument("--input", type=Path, required=True)
    ctx = sub.add_parser("review-context")
    ctx.add_argument("--context", type=positive, required=True)
    ctx.add_argument("--status", choices=["confirmed", "disputed", "rejected", "outdated"], required=True)
    ctx.add_argument("--actor", required=True)
    ctx.add_argument("--reason", required=True)
    obs = sub.add_parser("review-observation")
    obs.add_argument("--event", type=positive, required=True)
    obs.add_argument("--observation", type=positive, required=True)
    obs.add_argument("--status", choices=["included", "excluded"], required=True)
    obs.add_argument("--actor", required=True)
    obs.add_argument("--reason", required=True)
    source = sub.add_parser("review-source")
    source.add_argument("--observation", type=positive, required=True)
    source.add_argument("--input", type=Path, required=True)
    source.add_argument("--actor", required=True)
    source.add_argument("--reason", required=True)
    subject = sub.add_parser("review-subject")
    subject.add_argument("--event", type=positive, required=True)
    subject.add_argument("--fact-version", type=positive, required=True)
    subject.add_argument("--company", required=True)
    subject.add_argument("--actor", required=True)
    subject.add_argument("--reason", required=True)
    facts = sub.add_parser("revise-facts")
    facts.add_argument("--event", type=positive, required=True)
    facts.add_argument("--fact-version", type=positive, required=True)
    facts.add_argument("--observation", type=positive, required=True)
    facts.add_argument("--input", type=Path, required=True)
    facts.add_argument("--actor", required=True)
    facts.add_argument("--reason", required=True)
    args = parser.parse_args()
    # A typo must never initialize new tables inside either known legacy DB.
    forbidden = {ROOT / "radar.db", ROOT / "bigtech_radar.db"}
    if args.command == "import":
        forbidden.add(args.legacy_db.resolve())
    if args.db.resolve() in {p.resolve() for p in forbidden}:
        parser.error("shadow database must not be a legacy database")
    store = Store(args.db)
    try:
        result = {"database": str(store.path), "mode": "shadow"}
        if args.command == "import":
            result = import_raw(store, args.legacy_db, limit=args.limit, event_id=args.legacy_event_id)
            if args.fetch_articles:
                from meridian.network import fetch_article_document
                result["article_enrichment"] = articles.enrich_articles(
                    store, fetch_article_document, limit=args.limit,
                )
        elif args.command == "work":
            result = Pipeline(store, ModelClient(store, args.max_calls)).work(args.limit)
        elif args.command == "enrich-articles":
            from meridian.network import fetch_article_document
            result = articles.enrich_articles(store, fetch_article_document, limit=args.limit)
        elif args.command == "status":
            result = read_model.status(store)
        elif args.command == "queue":
            result = read_model.review_queue(store)
        elif args.command == "inspect":
            result = read_model.inspect_event(store, args.event)
        elif args.command in {"export", "report"}:
            destination = args.output.resolve()
            if destination.suffix.lower() != (".html" if args.command == "report" else ".json"):
                raise ValueError("output_extension_invalid")
            if destination.exists():
                raise ValueError("output_exists_choose_new_path")
            destination.parent.mkdir(parents=True, exist_ok=True)
            payload = read_model.report_html(store) if args.command == "report" else dump(read_model.public_items(store))
            destination.write_text(payload, encoding="utf-8")
            result = {"output": str(destination), "mode": "shadow"}
        elif args.command == "retry":
            cursor = store.conn.execute("UPDATE jobs SET status='pending',attempts=0,error_code=NULL,updated_at=? WHERE id=? AND status='failed'", (now(), args.job))
            if cursor.rowcount != 1:
                raise ValueError("failed_job_not_found")
            result = {"queued_job": args.job}
        elif args.command == "reassess":
            if not args.reason.strip() or not store.one("SELECT id FROM events WHERE id=?", (args.event,)):
                raise ValueError("event_and_reason_required")
            store.enqueue("assess", args.event, "manual:" + args.reason + ":" + now())
            result = {"queued_event": args.event, "reason": args.reason}
        elif args.command == "adopt":
            result = {"record_id": review.adopt(store, args.kind, args.record, args.actor, args.reason)}
        elif args.command == "edit-assessment":
            payload = json.loads(args.input.read_text(encoding="utf-8-sig"))
            result = {"record_id": review.edit_assessment(store, args.kind, args.event, args.fact_version, payload, args.actor, args.reason)}
        elif args.command == "review-context":
            context.review_context(store, args.context, args.status, args.actor, args.reason)
            result = {"context_id": args.context, "status": args.status}
        elif args.command == "review-observation":
            result = {"review_id": review.review_observation(store, args.event, args.observation, args.status, args.actor, args.reason)}
        elif args.command == "review-source":
            profile = json.loads(args.input.read_text(encoding="utf-8-sig"))
            result = {"review_id": review.review_source(store, args.observation, profile, args.actor, args.reason)}
        elif args.command == "review-subject":
            result = {"review_id": review.review_subject(store, args.event, args.fact_version, args.company, args.actor, args.reason)}
        elif args.command == "revise-facts":
            payload = json.loads(args.input.read_text(encoding="utf-8-sig"))
            result = {"fact_version_id": review.revise_facts(store, args.event, args.fact_version, args.observation, payload, args.actor, args.reason)}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result.get("failed"):
            return 1
        return 0
    except (ValueError, OSError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
