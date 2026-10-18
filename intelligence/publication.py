from __future__ import annotations

from .policy import HIGH_POTENTIAL_FLOOR, IMPORTANT_THRESHOLD, NORMAL_THRESHOLD, POLICY_VERSION


def decide(facts, importance, evidence, content, *, previously_public=False, subject_resolved=True):
    """The only publication policy. Classification is deliberately not an argument."""
    status, score = evidence.get("status", "pending"), importance.get("score")
    score_floor = importance.get("score_floor", score)
    score_ceiling = importance.get("score_ceiling", score)
    correction = facts["stage"] in {"denied", "withdrawn"} or status in {"conflicted", "unsupported"}
    codes = []
    if not subject_resolved:
        state, reason = "pending", "材料主体与采集公司归属尚未核对，保留事件并等待归属复核。"
        codes.append("subject_unresolved")
    elif content.get("status") != "ready":
        state, reason = "pending", "公开内容尚未完成核对，等待补全或复核。"
        codes.append("content_not_ready")
    elif status in {"pending", "unsupported"}:
        state, reason = "pending", "承重主张尚未获得可用支持，等待证据处理。"
        codes.append("evidence_" + status)
    elif previously_public and correction:
        state, reason = "normal", "已发布事件出现否认、撤回或实质冲突，保留更正记录。"
        codes.append("correction_required")
    elif (score is None or importance.get("status") not in {"completed", "active"}) and not (
            importance.get("status") == "needs_context"
            and score_floor is not None and score_ceiling is not None
            and score_floor >= HIGH_POTENTIAL_FLOOR and score_ceiling >= IMPORTANT_THRESHOLD):
        state, reason = "pending", "现有事实尚不足以达到高潜力门槛，保留分数区间并等待补充背景。"
        codes.extend(["importance_incomplete", "importance_range_below_attention_gate"])
    elif score is None:
        state, reason = "important_unverified", "已知事实已显示较高影响，缺失背景仍可能使其达到重要门槛；详细展示并标明评估和证据缺口。"
        codes.extend(["importance_high_potential", "importance_incomplete", "evidence_" + status])
    elif score >= IMPORTANT_THRESHOLD:
        if status == "sufficient":
            state, reason = "important_confirmed", "重要性达到统一门槛，全部承重主张证据充分。"
            codes.extend(["importance_high", "essential_claims_sufficient"])
        else:
            state, reason = "important_unverified", "潜在影响重大，承重主张证据有限或存在冲突，详细展示并提示待核实。"
            codes.extend(["importance_high", "evidence_" + status])
    elif score >= NORMAL_THRESHOLD:
        if status == "sufficient":
            state, reason = "normal", "一般重要性且承重主张证据充分，缩略展示。"
            codes.extend(["importance_normal", "essential_claims_sufficient"])
        else:
            state, reason = "pending", "一般重要性事件证据尚不充分，留在待核实队列。"
            codes.extend(["importance_normal", "evidence_" + status])
    else:
        state, reason = "hidden", "重要性低于公开关注门槛，事件与证据仍保留。"
        codes.append("importance_low")
    return {"state": state, "display_mode": "detailed" if state.startswith("important_") else "compact" if state == "normal" else "none",
            "reason_codes": codes, "reason": reason, "requires_verification": status != "sufficient" or state == "important_unverified",
            "correction_required": correction and previously_public,
            "policy_version": POLICY_VERSION, "decided_by": "publication_engine"}
