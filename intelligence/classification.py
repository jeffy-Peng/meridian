from . import validation
from .llm_client import CallBudgetExceeded, ModelError
from .policy import POLICY_VERSION, TAXONOMY


def classify(client, facts, *, changing=False):
    # Explicit allowlist: no source metadata, legacy score, or publication state enters the prompt.
    material = {"taxonomy": TAXONOMY, "facts": facts}
    validate = lambda result: validation.classification(result, facts)
    runs = []
    signature = client.signature("classification", "classification_verify")
    try:
        first, run_id = client.run("classification", material, validate, max_tokens=900)
        runs.append(run_id)
        gap = first["confidence"] - (first["alternative_confidence"] or 0)
        if first["primary_category"] in TAXONOMY and first["confidence"] >= 80 and gap >= 20 and not changing:
            return {**first, "status": "active", "method": "model_auto", "run_ids": runs, "policy_version": POLICY_VERSION, "evaluation_signature": signature}
        second, run_id = client.run("classification_verify", material, validate, max_tokens=900)
        runs.append(run_id)
        if first["primary_category"] == second["primary_category"] and first["primary_category"] in TAXONOMY and min(first["confidence"], second["confidence"]) >= 70:
            return {**second, "status": "active", "method": "model_verified", "run_ids": runs, "policy_version": POLICY_VERSION, "evaluation_signature": signature}
        return {"primary_category": "pending_classification", "status": "needs_review", "method": "model_verified",
                "reason_codes": ["classifier_disagreement_or_uncertainty"], "proposals": [first, second], "run_ids": runs, "policy_version": POLICY_VERSION, "evaluation_signature": signature}
    except CallBudgetExceeded:
        raise
    except ModelError as exc:
        return {"primary_category": "pending_classification", "status": "needs_review", "method": "model_auto",
                "reason_codes": [str(exc)], "run_ids": runs, "policy_version": POLICY_VERSION, "evaluation_signature": signature}
