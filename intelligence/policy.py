"""Versioned editorial rules. Scores here are policy, not measured probabilities."""

POLICY_VERSION = "meridian-decision-v2"
MODEL_TARGET = "DeepSeek-V4.1-Flash"
DEFAULT_MODEL = "deepseek-flash"
TAXONOMY = {
    "capital_finance": "资本财务：贷款、融资、发债、上市、回购、分红和资本结构变化。收购或出售业务归交易合作。",
    "financial_performance": "财务表现：营收、利润、亏损、现金流等已披露经营结果。",
    "product_technology": "产品技术：产品、功能、模型发布，研发、开源和技术进展。",
    "organization_people": "组织人事：高管、团队、组织架构、裁员和招聘变化。",
    "strategy_business": "战略业务：明确的战略转向、业务进入退出、商业模式调整。具体交易优先归交易合作。",
    "partnership_transaction": "交易合作：合作、订单、采购、授权、合资、收购、出售和业务交易。",
    "regulation_legal": "监管法律：政策、调查、诉讼、处罚、许可、合规和司法决定。",
    "market_operations": "市场运营：定价、渠道、销售、地区扩张、供应和用户规模等运营动作或结果。",
    "security_incident": "安全事故：攻击、泄露、中断、漏洞和重大事故。后续处罚单独归监管法律。",
}
IMPORTANCE_LIMITS = {
    "change_magnitude": 30,
    "impact_scope": 25,
    "persistence": 20,
    "strategic_relevance": 15,
    "novelty": 10,
}
IMPORTANT_THRESHOLD = 70
NORMAL_THRESHOLD = 40
HIGH_POTENTIAL_FLOOR = 60
CONTEXT_KEYS = {
    "company_revenue", "company_employees", "active_users",
    "geographic_scope", "core_business", "strategic_priority",
}
NUMERIC_CONTEXT_KEYS = {"company_revenue", "company_employees", "active_users"}
FACT_STAGES = {"considering", "planned", "announced", "signed", "ongoing", "completed", "denied", "withdrawn", "unknown"}
EVIDENCE_RELATIONS = {"supports", "partially_supports", "mentions", "contradicts", "unrelated"}
RELATIONS = {"same_event", "update_of", "related", "unrelated", "conflict"}
PUBLIC_STATES = {"important_confirmed", "important_unverified", "normal"}


def importance_level(score):
    if score is None:
        return None
    return "high" if score >= 70 else "normal" if score >= 40 else "low"
