import re

from . import validation
from .llm_client import CallBudgetExceeded, ModelError


def generate(client, facts, evidence):
    states = {c["claim_id"]: c for c in evidence.get("claims", [])}
    allowed = [c for c in facts["claims"] if states.get(c["claim_id"], {}).get("status") == "sufficient"
               or (c["role"] == "essential" and states.get(c["claim_id"], {}).get("status") in {"limited", "conflicted"})]
    if not allowed or any(c["role"] == "essential" and c not in allowed for c in facts["claims"]):
        return {"status": "pending", "reason_codes": ["essential_content_unsupported"], "run_ids": []}
    material = {"allowed_claims": allowed, "stage": facts["stage"]}
    runs = []
    try:
        draft, run = client.run("content", material, lambda r: validation.content(r, allowed), max_tokens=1100)
        runs.append(run)
        # Conservative numeric guard followed by a separate semantic check. Normalization is NOT proof.
        numbers = set(re.findall(r"\d+(?:[.,]\d+)*", " ".join(c["text"] for c in allowed)))
        generated = set(re.findall(r"\d+(?:[.,]\d+)*", draft["title"] + " " + draft["summary"]))
        if generated - numbers:
            return {"status": "needs_review", "draft": draft, "reason_codes": ["new_numeric_claim"], "run_ids": runs}
        check, run = client.run("content_verify", {**material, "draft": draft}, validation.content_check, max_tokens=1100)
        runs.append(run)
        return {**draft, "status": "ready" if check["supported"] else "needs_review", "verification": check, "run_ids": runs}
    except CallBudgetExceeded:
        raise
    except ModelError as exc:
        return {"status": "needs_review", "reason_codes": [str(exc)], "run_ids": runs}
