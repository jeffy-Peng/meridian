import re

from . import validation
from .llm_client import CallBudgetExceeded, ModelError


# Match common Chinese financial magnitudes as a unit. Avoid interpreting
# "3 年" as support for "3 亿美元" even if the same digit occurs elsewhere.
_AMOUNT = re.compile(
    r"([+-]?\d+(?:[.,]\d+)*)\s*"
    r"((?:万亿|亿|万|千|百)?(?:美元|人民币|港元|欧元|日元|英镑|元|股|人)"
    r"|万亿|亿|万|%|％|个百分点|年|月|日)?"
)


def _amounts(text):
    return {(number, unit.replace("％", "%")) for number, unit in _AMOUNT.findall(text)}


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
        by_id = {c["claim_id"]: _amounts(c["text"]) for c in allowed}
        for field in ("title", "summary"):
            cited = set().union(*(by_id[key] for key in draft[field + "_claim_ids"]))
            if _amounts(draft[field]) - cited:
                return {"status": "needs_review", "draft": draft, "reason_codes": ["new_numeric_claim"], "run_ids": runs}
        check, run = client.run("content_verify", {**material, "draft": draft}, validation.content_check, max_tokens=1100)
        runs.append(run)
        return {**draft, "status": "ready" if check["supported"] else "needs_review", "verification": check, "run_ids": runs}
    except CallBudgetExceeded:
        raise
    except ModelError as exc:
        return {"status": "needs_review", "reason_codes": [str(exc)], "run_ids": runs}
