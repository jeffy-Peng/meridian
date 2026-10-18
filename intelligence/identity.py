import json


def subject_resolved(store, event, version):
    review = store.one("SELECT company_id FROM event_subject_reviews WHERE event_id=? AND fact_version_id=? ORDER BY id DESC LIMIT 1", (event["id"], version["id"]))
    if review:
        return review["company_id"] == event["company_id"]
    registry = store.one("SELECT names_json FROM company_identities WHERE id=?", (event["company_id"],))
    subject = json.loads(version["facts_json"])["subject"].strip().casefold()
    # Exact registry aliases establish identity; an incidental mention or model-brand keyword does not.
    return bool(registry and subject in {name.strip().casefold() for name in json.loads(registry["names_json"])})
