from . import validation
from .llm_client import CallBudgetExceeded, ModelError
from .policy import IMPORTANCE_LIMITS, POLICY_VERSION, importance_level


def assess(client, facts, context):
    signature = client.signature("importance", "importance_verify")
    try:
        result, run_id = client.run("importance", {"facts": facts, "context_facts": context},
                                    lambda r: validation.importance(r, facts, context), max_tokens=2600)
        check, verification_id = client.run("importance_verify", {"facts": facts, "context_facts": context, "proposal": result},
                                             validation.importance_check, max_tokens=1400)
    except CallBudgetExceeded:
        raise
    except ModelError as exc:
        return {"status": "failed", "score": None, "reason_codes": [str(exc)], "policy_version": POLICY_VERSION, "evaluation_signature": signature}
    # The raw proposal remains immutable in model_runs. Unsupported assumptions cannot become official points.
    for issue in check["unsupported_dimensions"]:
        component = result["components"][issue["dimension"]]
        component["score"] = None
        component["reason"] = "依据审查未通过：" + issue["reason"]
        result["missing_context"].append({"dimension": issue["dimension"], "description": issue["reason"]})
    values = {key: component["score"] for key, component in result["components"].items()}
    known_score = sum(value for value in values.values() if value is not None)
    missing_capacity = sum(IMPORTANCE_LIMITS[key] for key, value in values.items() if value is None)
    score = None if missing_capacity else known_score
    return {**result, "status": "needs_context" if score is None else "completed", "score": score,
            "score_floor": known_score, "score_ceiling": known_score + missing_capacity,
            "known_weight": 100 - missing_capacity, "level": importance_level(score),
            "run_ids": [run_id, verification_id], "verification": check, "policy_version": POLICY_VERSION, "evaluation_signature": signature}
