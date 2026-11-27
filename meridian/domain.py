"""Single source of truth for Meridian domain policies, taxonomy, constants, and config loading."""
from __future__ import annotations

import ipaddress
import json
import os
import re
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "sources.json"
STATIC_DIR = ROOT / "public"
DATA_DIR = ROOT / "data"
WECHAT_ARTICLE_DIR = DATA_DIR / "wechat_articles"

PUBLIC_SOURCE_COMPANY_ID = "__public__"
PRESENTATION_LLM_MODEL = "deepseek-v4-flash"
AI_ASSESSMENT_VERSION = 3
SUPPORTED_AI_ASSESSMENT_VERSIONS = (1, 2, AI_ASSESSMENT_VERSION)

CLAIM_TYPES = {"fact", "causal", "mechanism", "market", "forecast"}
IMPACT_COMPONENT_LIMITS = {
    "change_magnitude": 30,
    "impact_scope": 25,
    "commitment": 20,
    "persistence": 15,
    "novelty": 10,
}
EVIDENCE_COMPONENT_LIMITS = {
    "directness": 35,
    "verifiability": 25,
    "source_reliability": 20,
    "independence": 20,
}

SCORING_VERSION = 4
ATTRIBUTION_POLICY_VERSION = 2
DATA_STALE_AFTER_HOURS = 2
MAX_ARTICLE_BYTES = 2_000_000
MAX_FEED_BYTES = 4_000_000
MAX_REDIRECTS = 5
MAX_REFRESH_ERROR_RATIO = 0.25

SEC_MIN_REQUEST_INTERVAL_SECONDS = 0.2
SEC_MAX_ATTEMPTS = 3
FTC_PRESS_RELEASE_RSS_URL = "https://www.ftc.gov/feeds/press-release.xml"
FTC_PRESS_RELEASE_LIST_URL = "https://www.ftc.gov/news-events/news/press-releases"
FTC_BACKFILL_MAX_PAGES = 5

SYNTHETIC_DNS_NETWORKS = (ipaddress.ip_network("198.18.0.0/15"),)
PUBLIC_DNS_JSON_ENDPOINTS = (
    "https://cloudflare-dns.com/dns-query",
    "https://dns.google/resolve",
)
PUBLIC_DNS_CACHE_TTL_SECONDS = 300

GOOGLE_NEWS_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 Chrome/129.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

DUPLICATE_EVENT_WINDOW_HOURS = 36
DUPLICATE_EVENT_LOOKBACK_DAYS = 3
DUPLICATE_TITLE_CJK_SIMILARITY = 0.72
SAME_EVENT_ACTION_FAMILIES = {
    "integration": (
        "整合",
        "合并",
        "并入",
        "并到",
        "收编",
        "融合",
        "合体",
        "重组",
        "调整",
        "拆分",
        "更名",
        "变成",
        "归入",
        "收归",
        "integrate",
        "integrated",
        "integration",
        "merge",
        "merged",
        "merger",
        "combine",
        "combined",
        "consolidation",
        "restructure",
        "restructured",
        "reorganization",
        "folded into",
        "rename",
        "renamed",
    ),
    "partnership": (
        "合作",
        "联手",
        "签约",
        "签署",
        "达成",
        "携手",
        "partner",
        "partners",
        "partnership",
        "collaborate",
        "collaboration",
        "teams up",
        "signs agreement",
    ),
}
DUPLICATE_CJK_GENERIC_BIGRAMS = {
    "公司",
    "集团",
    "业务",
    "产品",
    "团队",
    "组织",
    "战略",
    "调整",
    "发布",
    "上线",
    "合作",
    "相关",
    "人工",
    "智能",
    "推动",
    "全面",
    "首次",
    "项目",
    "行业",
    "市场",
    "服务",
    "平台",
    "达成",
    "进行",
    "宣布",
}

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "font-src 'self'; connect-src 'self'; media-src 'none'; object-src 'none'; "
        "frame-src 'none'; worker-src 'none'; manifest-src 'self'; base-uri 'none'; "
        "frame-ancestors 'none'; form-action 'none'"
    ),
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Referrer-Policy": "no-referrer",
    "Strict-Transport-Security": "max-age=63072000",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "X-Permitted-Cross-Domain-Policies": "none",
    "X-XSS-Protection": "0",
}

AUTHORITATIVE_SOURCE_TYPES = frozenset({
    "official_rss",
    "official_html",
    "sec_filings",
    "hkex_announcements",
})

OFFICIAL_WECHAT_ROLES = frozenset({
    "company_official",
    "product_official",
    "recruiting",
    "developer",
})

ADAPTER_SOURCE_TYPES = frozenset({
    "sec_filings",
    "hkex_announcements",
    "wechat_search",
    "wechat_account_feed",
    "public_wechat_account_feed",
})

AMBIGUOUS_ENTITY_ALIASES = {
    "red",
    "mobility",
    "database",
    "find",
    "crm",
    "gpu",
    "会员",
    "流媒体",
    "广告订阅",
    "自动驾驶",
    "网约车",
    "即时零售",
    "外卖",
    "骑手",
    "种草",
    "服务器",
    "安全大模型",
    "同程竞争",
}

EVENT_TYPE_LABELS = {
    "strategy": "战略/资源配置",
    "organization": "组织架构",
    "leadership": "关键人员",
    "capital": "资本/财务",
    "regulation": "监管/政策",
    "ai": "AI/技术投入",
    "platform": "平台/生态",
    "commerce": "电商/交易业务",
    "local_services": "本地生活/履约",
    "globalization": "出海/国际化",
    "market_competition": "竞争格局",
    "risk_reputation": "风险/舆情",
    "general": "综合动态",
}

EVENT_TYPE_META = {
    "strategy": {"group": "公司层", "description": "战略转向、资源倾斜、长期路线、业务重组。"},
    "organization": {"group": "公司层", "description": "事业群/部门调整、汇报线变化、裁撤合并。"},
    "leadership": {"group": "公司层", "description": "高管任免、业务负责人变化、核心团队流动。"},
    "capital": {"group": "公司层", "description": "财报、并购、投资、回购、融资、利润率变化。"},
    "ai": {"group": "业务层", "description": "大模型、智能体、算力、云 AI、AI 产品线投入。"},
    "platform": {"group": "业务层", "description": "平台政策、开发者生态、API、订阅和商业化规则。"},
    "commerce": {"group": "业务层", "description": "电商、广告、交易、商家生态和零售业务变化。"},
    "local_services": {"group": "业务层", "description": "本地生活、即时零售、配送履约和线下服务网络。"},
    "globalization": {"group": "业务层", "description": "出海、跨境、海外市场、本地化和地缘扩张。"},
    "regulation": {"group": "外部层", "description": "监管政策、反垄断、数据合规、诉讼和处罚。"},
    "market_competition": {"group": "外部层", "description": "竞品动作、价格战、渠道变化、份额变化。"},
    "risk_reputation": {"group": "外部层", "description": "公共风险、舆情、劳动关系、安全和信任问题。"},
    "general": {"group": "其他", "description": "相关但暂未归入上述类型的动态。"},
}

EVENT_TYPE_GROUPS = [
    {
        "id": "company",
        "label": "公司战略",
        "event_types": ["strategy", "organization", "leadership", "capital"],
    },
    {
        "id": "product_tech",
        "label": "产品技术",
        "event_types": ["ai", "platform"],
    },
    {
        "id": "market",
        "label": "市场商业",
        "event_types": ["commerce", "local_services", "globalization", "market_competition"],
    },
    {
        "id": "external",
        "label": "外部风险",
        "event_types": ["regulation", "risk_reputation", "general"],
    },
]

SOURCE_TIER_LABELS = {
    "A": "一手事实",
    "B": "行为证据",
    "C": "可靠二手",
    "D": "弱信号",
}

REGION_LABELS = {
    "global": "全球公司",
    "china": "中国公司",
}

COMPANY_DISPLAY_NAMES = {
    "alibaba": "阿里巴巴",
    "amazon": "亚马逊",
    "anthropic": "Anthropic",
    "apple": "苹果",
    "baidu": "百度",
    "bytedance": "字节跳动",
    "deepseek": "深度求索",
    "didi": "滴滴",
    "google": "谷歌",
    "huawei": "华为",
    "jd": "京东",
    "kuaishou": "快手",
    "meituan": "美团",
    "meta": "Meta",
    "microsoft": "微软",
    "minimax": "MiniMax",
    "moonshot": "月之暗面",
    "netease": "网易有道",
    "nvidia": "英伟达",
    "oppo": "OPPO",
    "openai": "OpenAI",
    "pdd": "拼多多",
    "samsung": "三星",
    "stepfun": "阶跃星辰",
    "tencent": "腾讯",
    "tesla": "特斯拉",
    "trip": "携程",
    "vivo": "vivo",
    "xiaohongshu": "小红书",
    "xiaomi": "小米",
    "xai": "xAI",
    "zhipu": "智谱",
}

COMPANY_PRIORITY_RANK = {
    "openai": 1,
    "anthropic": 2,
    "xai": 3,
    "nvidia": 4,
    "google": 5,
    "microsoft": 6,
    "meta": 7,
    "amazon": 8,
    "apple": 9,
    "tesla": 10,
    "samsung": 11,
    "deepseek": 1,
    "moonshot": 2,
    "zhipu": 3,
    "minimax": 4,
    "alibaba": 5,
    "bytedance": 6,
    "tencent": 7,
    "baidu": 8,
    "huawei": 9,
    "stepfun": 10,
    "pdd": 11,
    "netease": 12,
    "meituan": 13,
    "kuaishou": 14,
    "jd": 15,
    "xiaomi": 16,
    "xiaohongshu": 17,
    "didi": 18,
    "trip": 19,
    "oppo": 20,
    "vivo": 21,
}

DISPLAY_EVENT_LABELS = {
    "strategy": "战略",
    "organization": "组织",
    "leadership": "人事",
    "capital": "资本财务",
    "regulation": "监管",
    "ai": "AI",
    "platform": "平台生态",
    "commerce": "电商交易",
    "local_services": "本地生活",
    "globalization": "出海",
    "market_competition": "竞争",
    "risk_reputation": "风险舆情",
    "general": "综合",
}

EVENT_STREAM_MODES = {
    "all": "全部事件",
    "selected": "重点事件",
}

DECISION_READ_SOURCE_ENV = "MERIDIAN_EVENT_READ_SOURCE"
DECISION_DB_PATH_ENV = "MERIDIAN_DECISION_DB_PATH"

DECISION_CATEGORY_TO_EVENT_TYPE = {
    "capital_finance": "capital",
    "financial_performance": "capital",
    "product_technology": "ai",
    "organization_people": "organization",
    "strategy_business": "strategy",
    "partnership_transaction": "strategy",
    "regulation_legal": "regulation",
    "market_operations": "market_competition",
    "security_incident": "risk_reputation",
}

WECHAT_SIGNAL_TYPES = ("wechat_account_feed",)

SELECTED_EVENT_TYPES = (
    "strategy",
    "organization",
    "leadership",
    "capital",
    "regulation",
    "ai",
)

KEYWORDS = {
    "strategy": [
        "strategy", "strategic", "roadmap", "priority", "transformation",
        "战略", "转型", "路线图", "优先级", "重心", "重点投入", "调整方向", "业务重组",
        "资源配置", "押注", "供应链", "购楼", "囤楼", "办公楼", "自有资金",
    ],
    "organization": [
        "organization", "reorg", "restructure", "team", "unit", "division", "layoff",
        "组织", "架构", "部门", "事业群", "裁员", "整合", "拆分", "汇报线", "并入",
    ],
    "leadership": [
        "leadership", "executive", "chief", "CEO", "CFO", "CTO", "appoint", "depart",
        "高管", "负责人", "任命", "离职", "接任", "创始人", "管理层", "轮岗",
    ],
    "capital": [
        "earnings", "revenue", "margin", "acquisition", "investment", "buyback", "IPO",
        "8-K", "10-Q", "10-K", "current report", "quarterly report", "annual report",
        "财报", "营收", "利润", "利润率", "收购", "投资", "回购", "上市", "融资", "估值",
    ],
    "regulation": [
        "regulation", "antitrust", "lawsuit", "compliance", "ban", "fine", "probe",
        "监管", "反垄断", "诉讼", "合规", "罚款", "禁令", "调查", "审查", "数据安全",
    ],
    "ai": [
        "AI", "artificial intelligence", "model", "agent", "LLM", "cloud", "Copilot",
        "Gemini", "Claude", "OpenAI", "DeepSeek", "人工智能", "大模型", "智能体", "模型", "算力",
        "通义", "豆包", "混元", "云", "推理", "训练",
    ],
    "platform": [
        "platform", "developer", "API", "ecosystem", "pricing", "policy", "app store",
        "平台", "开发者", "生态", "接口", "定价", "政策", "开放", "商业化", "订阅",
    ],
    "commerce": [
        "commerce", "marketplace", "retail", "ads", "shopping", "merchant",
        "电商", "交易", "零售", "广告", "商家", "淘宝", "天猫", "Temu", "拼多多",
    ],
    "local_services": [
        "delivery", "local", "merchant", "restaurant", "rider", "retail",
        "本地生活", "即时零售", "外卖", "骑手", "到店", "到家", "履约", "配送", "美团",
    ],
    "globalization": [
        "global", "international", "overseas", "export", "cross-border", "TikTok",
        "全球", "出海", "海外", "跨境", "国际化", "Temu", "TikTok",
    ],
    "market_competition": [
        "competition", "competitor", "market share", "price war", "rival", "exclusive",
        "竞争", "竞品", "市场份额", "价格战", "独家", "渠道", "补贴", "份额",
    ],
    "risk_reputation": [
        "risk", "safety", "trust", "outage", "breach", "labor", "boycott", "misinformation",
        "风险", "安全", "信任", "宕机", "泄露", "劳动", "舆情", "抵制", "虚假信息",
    ],
}

NEGATED_AI_PATTERNS = (
    re.compile(r"(?:而非|并非|不是|不追|不做|不押注|无意|拒绝)[^，。；;]{0,8}(?:AI|人工智能|大模型|模型|算力)", re.I),
    re.compile(r"(?:AI|人工智能|大模型|模型|算力)[^，。；;]{0,8}(?:并非|不是|不再|非重点|非方向)", re.I),
    re.compile(r"\b(?:rather\s+than|not|without)\s+(?:AI|artificial intelligence|models?|compute)\b", re.I),
)

HIGH_VALUE_EVENT_TERMS = [
    "launch", "release", "announce", "unveil", "open source", "open-source",
    "general availability", "preview", "pricing", "partnership", "acquisition",
    "investment", "earnings", "revenue", "margin", "guidance", "appoint",
    "resign", "reorg", "restructure", "layoff", "antitrust", "lawsuit",
    "regulation", "fine", "data center", "data-center", "data-centers", "capex", "model", "api",
    "发布", "推出", "上线", "开源", "首发", "升级", "定价", "商业化",
    "合作", "签署", "收购", "投资", "融资", "上市", "财报", "营收",
    "利润", "任命", "离职", "调整", "重组", "裁员", "监管", "诉讼",
    "罚款", "调查", "数据中心", "资本开支", "大模型", "模型", "接口",
]

LOW_VALUE_EVENT_TERMS = [
    "stock price", "shares", "price target", "analyst rating", "etf",
    "premarket", "after hours", "coupon", "discount", "deal", "shopping guide",
    "how to", "tutorial", "step-by-step", "webinar", "certification",
    "training", "course", "customer story", "case study", "best practices",
    "build", "building", "using", "use case", "magic quadrant", "gartner",
    "frost radar", "insights", "starchart", "startup forum",
    "award", "ranking", "sponsorship", "campus", "holiday", "gift guide",
    "movie", "series", "emmy", "trailer",
    "股价", "股票", "港股异动", "美股异动", "目标价", "评级", "券商",
    "杠杆", "行情", "涨跌", "ETF", "优惠", "补贴联盟", "折扣", "促销",
    "教程", "指南", "培训", "认证", "课程", "网络研讨会", "客户案例",
    "最佳实践", "获奖", "奖项", "榜单", "排名", "公益", "慈善",
    "社会责任", "乡村儿童", "优秀共产党员", "党务工作者", "赞助",
    "校园", "节日", "影视", "剧集", "预告片",
]

WEAK_HIGH_VALUE_TERMS = [
    "发布", "推出", "上线", "升级", "合作", "签署", "model", "模型",
]

AUTHORITATIVE_ACTION_TERMS = [
    "launch", "release", "announce", "unveil", "open source", "open-source",
    "general availability", "preview",
    "发布", "推出", "上线", "开源", "首发", "升级",
]

HARD_LOW_VALUE_TERMS = [
    "港股异动", "美股异动", "目标价", "评级", "杠杆ETF", "ETF风险",
    "优惠券", "折扣", "促销", "购物清单", "gift guide", "trailer",
    "优秀共产党员", "党务工作者", "乡村儿童操场",
]

LOW_VALUE_SOURCE_HINTS = [
    "中华网", "news.tom.com", "股市", "证券", "快讯", "滚动",
]

GENERIC_LINK_TITLES = {
    "about", "about us", "annual reports", "announcements", "blog", "careers",
    "company", "contact", "events", "exec bios", "financial info", "financials",
    "home", "investor relations", "media contacts", "news", "newsroom",
    "press", "privacy", "quarterly earnings", "quarterly results", "read more",
    "resources", "sec filings", "skip to content", "skip to main content",
    "stories", "updates", "view all adobe news", "what's new",
}

GENERIC_TITLE_TOPICS = {
    "AI", "安全", "战略", "产品", "组织", "资本财务", "综合动态", "平台生态",
    "广告商业化", "隐私安全", "监管政策", "竞争格局",
}

DEMO_EVENTS = [
    {
        "company_id": "apple",
        "company_name": "Apple",
        "title": "Apple 将 AI 团队与 Siri 平台线重新整合，强化端侧智能路线",
        "summary": "演示事件：如果苹果调整 AI 与 Siri 的组织汇报线，并把端侧模型、开发者接口和服务订阅绑定到同一负责人，说明 Apple Intelligence 从功能补丁进入平台化阶段。",
        "url": "demo://apple-ai-siri-reorg",
        "source_name": "Demo Strategic Signal",
        "source_type": "demo",
        "source_tier": "B",
        "source_category": "product_surface",
        "credibility": 70,
        "published_at": None,
    },
    {
        "company_id": "meta",
        "company_name": "Meta",
        "title": "Meta 加大 AI 基础设施资本开支，同时收缩低优先级元宇宙项目",
        "summary": "演示事件：资本开支从 Reality Labs 转向 AI 数据中心，代表资源分配的战略重心变化，需要跟踪财报、招聘和高管口径是否一致。",
        "url": "demo://meta-ai-capex-shift",
        "source_name": "Demo Strategic Signal",
        "source_type": "demo",
        "source_tier": "B",
        "source_category": "hiring",
        "credibility": 70,
        "published_at": None,
    },
    {
        "company_id": "bytedance",
        "company_name": "ByteDance",
        "title": "字节跳动将豆包、火山引擎与飞书智能体能力打包成企业 AI 方案",
        "summary": "演示事件：如果消费级 AI 产品、云 API 和协同工具被整合销售，说明字节的 AI 战略从流量入口转向企业工作流和云服务变现。",
        "url": "demo://bytedance-enterprise-ai-bundle",
        "source_name": "Demo Strategic Signal",
        "source_type": "demo",
        "source_tier": "C",
        "source_category": "analyst",
        "credibility": 65,
        "published_at": None,
    },
    {
        "company_id": "alibaba",
        "company_name": "Alibaba",
        "title": "阿里巴巴围绕通义和阿里云重组 AI 产品线，电商业务接入统一模型能力",
        "summary": "演示事件：云、模型和电商入口协同，代表阿里把 AI 能力从基础设施推向业务内生增长，需要观察组织、价格和客户案例。",
        "url": "demo://alibaba-cloud-commerce-ai",
        "source_name": "Demo Strategic Signal",
        "source_type": "demo",
        "source_tier": "C",
        "source_category": "analyst",
        "credibility": 65,
        "published_at": None,
    },
    {
        "company_id": "meituan",
        "company_name": "Meituan",
        "title": "美团即时零售业务调整组织架构，强化到店、到家和配送协同",
        "summary": "演示事件：本地生活公司的战略信号常体现为组织和履约系统调整，而不是单个产品发布。需要结合招聘、财报口径和监管环境判断。",
        "url": "demo://meituan-local-services-reorg",
        "source_name": "Demo Strategic Signal",
        "source_type": "demo",
        "source_tier": "C",
        "source_category": "top_media",
        "credibility": 65,
        "published_at": None,
    },
]


def load_config() -> dict[str, Any]:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def configured_llm_model() -> str:
    return os.getenv("BIGTECH_LLM_MODEL") or PRESENTATION_LLM_MODEL
