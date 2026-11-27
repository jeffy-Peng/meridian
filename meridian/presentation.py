"""Event evidence decoration, readiness/decision projection, related companies, and display copy."""
from __future__ import annotations

import re
import urllib.parse
from pathlib import Path
from typing import Any

from meridian import classification, db, domain, llm
from meridian.domain import (
    AI_ASSESSMENT_VERSION,
    COMPANY_DISPLAY_NAMES,
    DISPLAY_EVENT_LABELS,
    EVENT_TYPE_GROUPS,
    EVENT_TYPE_LABELS,
    GENERIC_TITLE_TOPICS,
    PRESENTATION_LLM_MODEL,
    PUBLIC_SOURCE_COMPANY_ID,
    SUPPORTED_AI_ASSESSMENT_VERSIONS,
)
from meridian.text import has_cjk


def has_supported_ai_assessment(item: dict[str, Any]) -> bool:
    return (
        str(item.get("assessment_model") or "") == PRESENTATION_LLM_MODEL
        and int(item.get("assessment_version") or 0) in SUPPORTED_AI_ASSESSMENT_VERSIONS
        and int(item.get("evidence_score") if item.get("evidence_score") is not None else -1) >= 0
    )


def impact_band(score: int | None) -> tuple[int | None, str]:
    if score is None:
        return None, "待评审"
    if score >= 85:
        return 5, "结构性"
    if score >= 75:
        return 4, "重大"
    if score >= 68:
        return 3, "显著"
    if score >= 55:
        return 2, "值得关注"
    return 1, "常规"


def template_content_pending(item: dict[str, Any]) -> bool:
    title = str(item.get("title") or "")
    summary = str(item.get("summary") or "")
    return (
        "相关动态" in title
        or "配置 LLM 摘要后" in summary
        or "等待 AI 压缩概括" in summary
        or "系统已抓取原文并纳入时间线" in summary
    )


def event_readiness(item: dict[str, Any], has_ai_assessment: bool) -> tuple[str, str]:
    if template_content_pending(item):
        return "template", "模板待替换"
    if int(item.get("llm_required") or 0) == 1 and (
        str(item.get("content_origin") or "") != "llm"
        or str(item.get("llm_model") or "") != PRESENTATION_LLM_MODEL
    ):
        return "pending_ai", "待 AI 整理"
    if int(item.get("llm_required") or 0) == 1 and not has_ai_assessment:
        return "pending_assessment", "待结构化评审"
    quality_ok = classification.event_quality_ok_sql(
        item.get("title"),
        item.get("summary"),
        item.get("source_name"),
        item.get("source_type"),
        item.get("source_tier"),
        item.get("source_category"),
        item.get("event_type"),
        item.get("score"),
        item.get("url"),
    )
    if not quality_ok:
        return "needs_review", "内容待复核"
    if int(item.get("assessment_version") or 0) == 1:
        return "ready_legacy", "已评审（旧版）"
    return "ready", "已完成"


def claim_evidence_status(
    item: dict[str, Any],
    has_ai_assessment: bool,
) -> tuple[str, str, bool]:
    if not has_ai_assessment:
        return "pending", "待评审", False
    score = int(item.get("evidence_score") or 0)
    assessment_version = int(item.get("assessment_version") or 0)
    if assessment_version == 1:
        return (
            ("direct", "有直接依据", True)
            if score >= 60
            else ("pending", "待交叉验证", False)
        )
    claim_type = str(item.get("claim_type") or "fact")
    independence = int(item.get("evidence_independence") or -1)
    source_tier = str(item.get("source_tier") or "C")
    if claim_type == "fact" and source_tier == "A" and score >= 60:
        return "confirmed", "事实已确认", True
    if claim_type == "forecast":
        adequate = score >= 75 and independence >= 10
    elif claim_type in {"causal", "mechanism", "market"}:
        adequate = score >= 70 and independence >= 5
    else:
        adequate = score >= 60
    if adequate and independence >= 5:
        return "corroborated", "已交叉确认", True
    if adequate:
        return "direct", "有直接依据", True
    if source_tier == "D":
        return "lead", "仅为线索", False
    return "pending", "待交叉验证", False


def event_decision_fields(
    item: dict[str, Any],
    readiness_status: str,
    evidence_adequate: bool,
) -> dict[str, Any]:
    protected = bool(classification.authoritative_action_ok_sql(
        item.get("title"),
        item.get("summary"),
        item.get("source_type"),
        item.get("source_tier"),
        item.get("score"),
        item.get("url"),
    ))
    is_selected = int(item.get("is_selected") or 0) == 1
    ready = readiness_status in {"ready", "ready_legacy"}
    if protected and (not ready or not evidence_adequate):
        return {
            "selection_status": "priority_review",
            "selection_label": "优先待审",
            "selection_reason_codes": ["official_action_protection", readiness_status],
            "selection_explanation": "A级官方关键动作已进入优先待审，不会被内容质量或处理状态静默隐藏。",
        }
    if is_selected:
        return {
            "selection_status": "selected",
            "selection_label": "精选",
            "selection_reason_codes": ["impact_pass", "evidence_pass", "readiness_pass"],
            "selection_explanation": "影响达到精选门槛，主要主张证据充分，内容已完成整理。",
        }
    readiness_explanations = {
        "template": "事件已抓取，但标题或摘要模板尚未替换。",
        "pending_ai": "事件已抓取，正在等待 AI 整理。",
        "pending_assessment": "内容已整理，正在等待结构化影响与证据评审。",
        "needs_review": "事件影响可能较高，但内容质量或范围需要复核。",
    }
    if not ready:
        explanation = readiness_explanations.get(readiness_status, "事件正在等待处理。")
        reason = readiness_status
    elif not evidence_adequate:
        explanation = "事件可能重要，但主要主张尚未达到对应证据门槛。"
        reason = "evidence_below_claim_threshold"
    else:
        explanation = "事件已完成评审，但影响等级或范围未达到精选门槛。"
        reason = "impact_or_scope_below_threshold"
    return {
        "selection_status": "review" if not ready or not evidence_adequate else "observed",
        "selection_label": "待审" if not ready or not evidence_adequate else "观察",
        "selection_reason_codes": [reason],
        "selection_explanation": explanation,
    }


def attach_event_evidence(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    event_ids = [int(item["id"]) for item in items if item.get("id") is not None]
    evidence_by_event: dict[int, list[dict[str, Any]]] = {event_id: [] for event_id in event_ids}
    original_by_event: dict[int, dict[str, Any]] = {}
    if event_ids:
        placeholders = ",".join("?" for _ in event_ids)
        with db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT event_id, source_name, url, source_tier, published_at
                FROM event_sources
                WHERE event_id IN ({placeholders})
                ORDER BY event_id,
                         CASE source_tier WHEN 'A' THEN 1 WHEN 'B' THEN 2 WHEN 'C' THEN 3 ELSE 4 END,
                         published_at DESC
                """,
                event_ids,
            ).fetchall()
            original_rows = conn.execute(
                f"""
                SELECT event_id, title, summary
                FROM (
                    SELECT event_id, title, summary,
                           ROW_NUMBER() OVER (
                               PARTITION BY event_id
                               ORDER BY credibility DESC, published_at DESC, id DESC
                           ) AS rn
                    FROM raw_items
                    WHERE event_id IN ({placeholders})
                )
                WHERE rn = 1
                """,
                event_ids,
            ).fetchall()
        for row in rows:
            evidence_by_event[int(row["event_id"])].append(dict(row))
        original_by_event = {int(row["event_id"]): dict(row) for row in original_rows}

    for item in items:
        evidence = evidence_by_event.get(int(item.get("id") or 0), [])
        if not evidence:
            evidence = [{
                "event_id": item.get("id"),
                "source_name": item.get("source_name", ""),
                "url": item.get("url", ""),
                "source_tier": item.get("source_tier", "C"),
                "published_at": item.get("published_at", ""),
            }]
        has_ai_assessment = has_supported_ai_assessment(item)
        internal_score = int(item.get("score") or 0)
        evidence_score = int(item["evidence_score"]) if has_ai_assessment else None
        importance_score = internal_score if has_ai_assessment else None
        item["evidence_sources"] = evidence
        original = original_by_event.get(int(item.get("id") or 0), {})
        item["original_title"] = original.get("title") or item.get("title") or ""
        item["original_summary"] = original.get("summary") or item.get("summary") or ""
        item["evidence_score"] = evidence_score
        item["importance_score"] = importance_score
        item["confidence"] = classification.confidence_for_evidence(evidence_score) if evidence_score is not None else None
        assessment_version = int(item.get("assessment_version") or 0)
        item["assessment_origin"] = (
            "ai_structured" if assessment_version == AI_ASSESSMENT_VERSION
            else "ai_legacy" if has_ai_assessment
            else "pending"
        )
        item["assessment_label"] = {
            "ai_structured": "结构化 AI 评审",
            "ai_legacy": "旧版 AI 评审",
            "pending": "待结构化评审",
        }[item["assessment_origin"]]
        item["evidence_explanation"] = (
            str(item.get("evidence_reason") or "")
            if has_ai_assessment
            else f"已保留 {len(evidence)} 条可追溯材料；完成结构化评审前不展示规则分。"
        )
        impact_level, impact_label = impact_band(importance_score)
        item["impact_level"] = impact_level
        item["impact_label"] = impact_label
        evidence_status, evidence_label, evidence_adequate = claim_evidence_status(item, has_ai_assessment)
        item["evidence_status"] = evidence_status
        item["evidence_label"] = evidence_label
        item["claim_type"] = str(item.get("claim_type") or "fact")
        readiness_status, readiness_label = event_readiness(item, has_ai_assessment)
        item["readiness_status"] = readiness_status
        item["readiness_label"] = readiness_label
        item["relevance_status"] = "in_scope"
        item["relevance_label"] = "监测范围内"
        item.update(event_decision_fields(item, readiness_status, evidence_adequate))
        item["score"] = importance_score
        if assessment_version == AI_ASSESSMENT_VERSION:
            item["impact_components"] = {
                "change_magnitude": int(item.get("impact_change") or 0),
                "impact_scope": int(item.get("impact_scope") or 0),
                "commitment": int(item.get("impact_commitment") or 0),
                "persistence": int(item.get("impact_persistence") or 0),
                "novelty": int(item.get("impact_novelty") or 0),
            }
            item["evidence_components"] = {
                "directness": int(item.get("evidence_directness") or 0),
                "verifiability": int(item.get("evidence_verifiability") or 0),
                "source_reliability": int(item.get("evidence_reliability") or 0),
                "independence": int(item.get("evidence_independence") or 0),
            }
        else:
            item["impact_components"] = None
            item["evidence_components"] = None
    return items


def display_company_name(company_id: str, name: str = "", aliases: list[str] | None = None) -> str:
    if company_id in COMPANY_DISPLAY_NAMES:
        return COMPANY_DISPLAY_NAMES[company_id]
    for alias in aliases or []:
        if has_cjk(alias):
            return alias
    return name or company_id


def display_company_label(company_id: str, name: str = "", aliases: list[str] | None = None) -> str:
    chinese_name = display_company_name(company_id, name, aliases)
    english_name = (name or company_id).strip()
    if chinese_name.lower() == english_name.lower():
        return chinese_name
    return f"{chinese_name} {english_name}"


def related_event_companies(item: dict[str, Any], companies: list[dict[str, Any]]) -> list[dict[str, str]]:
    primary_id = str(item.get("company_id") or "")
    primary_name = display_company_name(primary_id, str(item.get("company_name") or ""))
    related: list[tuple[int, str, str]] = []
    title_text = " ".join(str(item.get(field) or "") for field in ("title", "original_title"))
    detail_text = " ".join(str(item.get(field) or "") for field in ("summary", "original_summary"))

    for company in companies:
        company_id = str(company.get("id") or "")
        if not company_id or company_id == PUBLIC_SOURCE_COMPANY_ID or company_id == primary_id:
            continue
        aliases = [str(alias or "").strip() for alias in company.get("aliases", [])]
        title_positions = [
            position
            for alias in [str(company.get("name") or ""), *aliases]
            if (position := classification.alias_match_position(title_text, alias)) is not None
        ]
        identity_aliases = [str(company.get("name") or ""), *aliases[:2]]
        detail_positions = [
            position
            for alias in identity_aliases
            if (position := classification.alias_match_position(detail_text, alias)) is not None
        ]
        positions = title_positions or detail_positions
        if not positions:
            continue
        related.append((
            min(positions),
            company_id,
            display_company_name(company_id, str(company.get("name") or ""), aliases),
        ))

    result = [{"id": primary_id, "name": primary_name}] if primary_id else []
    result.extend(
        {"id": company_id, "name": company_name}
        for _, company_id, company_name in sorted(related)
    )
    return result


def slug_words_from_url(url: str) -> list[str]:
    path = urllib.parse.urlparse(url or "").path
    slug = Path(path).stem.replace("-", " ").replace("_", " ")
    words = [word for word in re.findall(r"[a-zA-Z0-9]+", slug.lower()) if len(word) > 1]
    stop = {
        "www", "com", "news", "newsroom", "blog", "blogs", "and", "the", "with",
        "for", "from", "into", "more", "new", "2025", "2026", "june", "may",
    }
    return [word for word in words if word not in stop]


def readable_topic_from_url(url: str, event_type: str) -> str:
    text = " ".join(slug_words_from_url(url))
    if "app store" in text and "trillion" in text:
        return "App Store生态规模"
    if "threads" in text and "users" in text:
        return "Threads用户增长"
    if "threads" in text:
        return "Threads产品更新"
    if "google home" in text and "gemini" in text:
        return "Google Home接入Gemini"
    if "frontier funding" in text:
        return "前沿项目资金投入"
    if "google cloud summit" in text:
        return "Google Cloud峰会"
    if "where find youtube event season" in text or ("youtube" in text and "event season" in text):
        return "YouTube活动季内容入口"
    if "nairr scientific research ai infrastructure" in text:
        return "国家AI科研基础设施"
    if "vera cpu los alamos national laboratory" in text:
        return "Vera CPU进入洛斯阿拉莫斯实验室"
    if "ai science software cuda" in text:
        return "AI科学计算软件与CUDA"
    if (
        "session metadata sign in google" in text
        or "session metadata sign google" in text
        or "session metadata in sign in google" in text
    ):
        return "Google登录安全元数据"
    if "agentic resource discovery specification" in text:
        return "智能体资源发现规范"
    if "jupiter exascale supercomputing science" in text:
        return "Grace Hopper驱动JUPITER超算"
    if "pixel drop" in text:
        return "Pixel产品更新"
    if "aws weekly roundup" in text:
        return "AWS产品周度更新"
    if "apple intelligence" in text and "accessibility" in text:
        return "Apple Intelligence无障碍功能"
    if "language learners" in text or ("ipad" in text and "mac" in text):
        return "教育场景与终端应用"
    if "siri" in text:
        return "Siri与Apple Intelligence升级"
    if "bedrock managed knowledge base" in text:
        return "Bedrock企业知识库"
    if "bedrock agentcore" in text and "web search" in text:
        return "AgentCore接入网页搜索"
    if "security agent" in text:
        return "AWS安全智能体"
    if "devops agent" in text:
        return "DevOps智能体"
    if ("developer" in text or "app development" in text) and "framework" in text:
        return "开发者AI框架"
    if "s3 annotations" in text:
        return "S3对象注释"
    if "privacy" in text or "child safety" in text:
        return "隐私与安全规则"
    topic = llm.english_signal_topic(text)
    if topic:
        return topic
    return DISPLAY_EVENT_LABELS.get(event_type, EVENT_TYPE_LABELS.get(event_type, "综合"))


def specific_event_copy(item: dict[str, Any]) -> tuple[str, str] | None:
    company = item.get("display_company_name") or item.get("company_name") or ""
    source = item.get("source_name", "公开信源")
    url_text = " ".join(slug_words_from_url(str(item.get("url", ""))))
    rules = [
        (
            "threads returns turkiye",
            f"{company}：Threads在土耳其恢复上线并加入新功能",
            f"据{source}，{company}宣布 Threads 重新面向土耳其用户开放，并同步上线新功能。这说明 Threads 仍在推进海外市场准入和产品增长，后续重点看当地监管要求、用户恢复速度和商业化节奏。",
        ),
        (
            "threads users",
            f"{company}：Threads月活达到5亿并继续补齐产品功能",
            f"据{source}，{company}披露 Threads 月活跃用户达到 5 亿，并继续上线互动和内容发现能力。这是 Meta 在 X/Twitter 之外扩张文本社交入口的信号，后续看留存、广告库存和创作者生态。",
        ),
        (
            "security agent",
            f"{company}：AWS安全智能体新增威胁建模能力",
            f"据{source}，AWS 安全智能体新增威胁建模等能力，并与 Kiro、Claude Code 插件等开发工具协同。这表明{company}正在把生成式 AI 嵌入云安全和开发流程，后续看企业客户采用和与微软、谷歌云的竞争。",
        ),
        (
            "app store ecosystem reaches trillion",
            f"{company}：App Store生态交易规模达到1.4万亿美元",
            f"据{source}，{company}披露 App Store 生态在 2025 年促成约 1.4 万亿美元交易和销售额。这个数据用于强化其平台生态价值，后续重点看监管压力下抽佣规则、开发者政策和服务收入走势。",
        ),
        (
            "accessibility features updates apple intelligence",
            f"{company}：Apple Intelligence扩展无障碍功能",
            f"据{source}，{company}发布新的无障碍功能，并把 Apple Intelligence 能力引入更多系统场景。这反映苹果把 AI 功能嵌入操作系统基础体验，后续看端侧 AI 能否形成差异化和用户升级动力。",
        ),
        (
            "language learners bridge generations ipad mac",
            f"{company}：iPad与Mac进入切诺基语学习场景",
            f"据{source}，iPad 和 Mac 被用于切诺基语学习和跨代传承场景。它不是重大组织事件，但体现{company}继续用教育、文化和无障碍案例强化终端生态价值。",
        ),
        (
            "app development intelligence frameworks advanced tools",
            f"{company}：推出面向开发者的Apple Intelligence框架",
            f"据{source}，{company}发布新的智能框架和开发工具，帮助开发者把 Apple Intelligence 能力接入应用。这是苹果把 AI 从系统功能扩展到第三方生态的关键动作，后续看 API 开放程度和开发者采用速度。",
        ),
        (
            "child safety features",
            f"{company}：预览新的儿童安全功能",
            f"据{source}，{company}预览新的儿童安全能力，覆盖系统和应用使用场景。这类更新兼具产品安全和平台治理意义，后续看隐私保护、监管回应以及开发者适配要求。",
        ),
        (
            "google cloud summit london",
            f"{company}：Google Cloud伦敦峰会释放云与AI产品信号",
            f"据{source}，{company}在 Google Cloud 伦敦峰会集中展示云和 AI 相关进展。这类峰会通常对应区域客户拓展和企业云产品节奏，后续看欧洲市场订单、合规承诺和云 AI 方案落地。",
        ),
        (
            "s3 annotations",
            f"{company}：Amazon S3新增对象注释能力",
            f"据{source}，Amazon S3 推出对象注释能力，允许给对象附加可查询的上下文信息。这会增强数据治理、检索和 AI 工作流中的元数据管理价值，后续看企业数据湖和智能应用场景采用。",
        ),
        (
            "pixel drop",
            f"{company}：Pixel发布6月功能更新",
            f"据{source}，{company}发布 Pixel 6 月功能更新，继续通过系统级更新补齐设备体验。该事件更偏产品节奏，后续看 Gemini、Android 和 Pixel 硬件之间的 AI 功能联动。",
        ),
        (
            "google home speaker gemini",
            f"{company}：Google Home扬声器接入Gemini能力",
            f"据{source}，{company}把 Gemini 能力引入 Google Home 扬声器相关体验。这说明其家庭设备入口正在从语音控制转向 AI 助手，后续看智能家居场景和硬件换机动力。",
        ),
        (
            "higher education gemini notebooklm",
            f"{company}：Gemini和NotebookLM进入高等教育场景",
            f"据{source}，{company}面向高校场景推广 Gemini 和 NotebookLM 等 AI 工具。该动作说明谷歌正在把 AI 产品嵌入教育工作流，后续重点看学校采购、学生使用粘性和与微软教育生态的竞争。",
        ),
        (
            "frontier funding expansion",
            f"{company}：扩大前沿项目资金投入",
            f"据{source}，{company}扩大面向前沿项目的资金支持。这类投入本身不是单个产品发布，但反映其在长期技术和社会项目上的资源配置，后续看具体资助方向和外部合作。",
        ),
    ]
    for needle, title, summary in rules:
        if all(part in url_text for part in needle.split()):
            return title, summary
    return None


def is_generic_display_title(title: str) -> bool:
    if "：" not in title:
        return False
    topic = title.split("：", 1)[1].strip()
    if topic in GENERIC_TITLE_TOPICS:
        return True
    return len(topic) <= 4 and not re.search(r"\d|[A-Za-z]{3,}|与|及|在|推出|发布|进入|新增", topic)


def rewrite_template_title(item: dict[str, Any]) -> str:
    title = item.get("title") or ""
    specific = specific_event_copy(item)
    if specific:
        return specific[0]
    if "相关动态" not in title and not is_generic_display_title(title):
        return title
    company = item.get("display_company_name") or item.get("company_name") or ""
    topic = readable_topic_from_url(item.get("url", ""), str(item.get("event_type", "general")))
    return f"{company}：{topic}"


def rewrite_template_summary(item: dict[str, Any]) -> str:
    summary = item.get("summary") or ""
    specific = specific_event_copy(item)
    if specific:
        return specific[1]
    if "配置 LLM 摘要后" not in summary and "系统已抓取原文并纳入时间线" not in summary:
        return summary

    company = item.get("display_company_name") or item.get("company_name") or ""
    event_type = item.get("event_type", "general")
    tag = item.get("event_label") or DISPLAY_EVENT_LABELS.get(event_type, EVENT_TYPE_LABELS.get(event_type, "综合"))
    topic = readable_topic_from_url(item.get("url", ""), event_type)
    source = item.get("source_name", "公开信源")
    return (
        f"据{source}，{company}发布了「{topic}」相关更新。"
        f"这是一条{tag}信号，重点看它是否对应产品节奏、资源投入、生态规则或竞争策略的变化。"
    )


def display_event_label(item: dict[str, Any]) -> str:
    event_type = str(item.get("event_type", "general"))
    topic = readable_topic_from_url(str(item.get("url", "")), event_type)
    if any(word in topic for word in ["广告", "商业化"]):
        return "广告商业化"
    if any(word in topic for word in ["Siri", "Gemini", "AI", "智能体", "模型", "Bedrock", "Intelligence"]):
        return "AI"
    if any(word in topic for word in ["教育场景", "终端应用", "产品发布"]):
        return "产品"
    if any(word in topic for word in ["Threads", "Pixel", "S3对象", "Cloud峰会"]):
        return "产品"
    if any(word in topic for word in ["App Store", "开发者", "平台", "生态", "框架"]):
        return "平台生态"
    if any(word in topic for word in ["隐私", "安全", "合规", "监管"]):
        return "隐私安全"
    return DISPLAY_EVENT_LABELS.get(event_type, EVENT_TYPE_LABELS.get(event_type, "综合"))


def event_tags(item: dict[str, Any]) -> list[dict[str, str]]:
    event_type = str(item.get("event_type") or "general")
    tags = [{
        "id": f"type:{event_type}",
        "label": DISPLAY_EVENT_LABELS.get(event_type, EVENT_TYPE_LABELS.get(event_type, "综合")),
    }]
    for group in EVENT_TYPE_GROUPS:
        if event_type not in group["event_types"]:
            continue
        if group["label"] != tags[0]["label"]:
            tags.append({"id": f"group:{group['id']}", "label": group["label"]})
        break
    return tags


def decorate_event_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    companies = domain.load_config().get("companies", [])
    for item in items:
        item["display_company_name"] = display_company_name(
            str(item.get("company_id", "")),
            str(item.get("company_name", "")),
        )
        item["related_companies"] = related_event_companies(item, companies)
        item["event_label"] = display_event_label(item)
        item["tags"] = event_tags(item)
        item["title"] = rewrite_template_title(item)
        item["summary"] = rewrite_template_summary(item)
        if item.get("published_precision") not in {"datetime", "date", "unknown"}:
            item["published_precision"] = "datetime"
    return items
