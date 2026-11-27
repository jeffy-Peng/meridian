# Meridian 架构说明

Meridian 核心后端代码组织在严格分层的 `meridian/` 包中，外围包含云端入口 `main.py`、CLI 门面 `app.py`、本地影子决策流水线 `intelligence/` 与无框架前端 `public/`。

## 模块分层与依赖方向

依赖只允许从高层指向低层（`tests/test_architecture.py` 通过 AST 自动检查，CI 与发布门禁强制执行）：

| 层级 | 模块 | 职责与状态所有权 |
|---|---|---|
| L0 | `meridian/domain.py` | 领域常量、事件分类/词表、安全响应头、公司显示名与排序、`load_config()` |
| L1 | `meridian/text.py` | UTC/北京时区时间解析、URL 规范化、文本分词与相似度、哈希与边界参数解析 |
| L2 | `meridian/network.py` | SSRF 防护、DoH 校验、公网抓取、Google News 解码、正文与发布时间提取 |
| L2 | `meridian/classification.py` | 实体归因、事件分类、规则评分、质量门禁 UDF 与 `event_mode_filter` |
| L3 | `meridian/db.py` | `DB_PATH`、SQLite 连接与 Schema 迁移、`sync_config()`、公众号名录、`upsert_source_check()` |
| L3 | `meridian/dedup.py` | 跨源重复事件匹配、公司主题画像、代表事件排序 |
| L3 | `meridian/feeds.py` | RSS/Atom 解析、新闻页链接抽取、FTC 断档回补 |
| L3 | `meridian/filings.py` | SEC EDGAR 与 HKEX 公告适配器（含速率节流与股票映射缓存） |
| L3 | `meridian/wechat.py` | WeRSS / Provider / RSS / 本地 JSONL / 搜狗微信适配器与探活状态 |
| L4 | `meridian/llm.py` | LLM 事件压缩、结构化影响与证据评审、熔断器、`apply_ai_assessment()`、批量补写 |
| L5 | `meridian/pipeline.py` | 适配器调度、raw_item 入库、事件持久化与归并、`refresh_sources()` |
| L5 | `meridian/presentation.py` | 证据挂载、就绪度与决策状态投影、关联企业识别、模板文案修饰 |
| L6 | `meridian/queries.py` | 统一 `EventQuery` 解析、只读 API（含 `MERIDIAN_EVENT_READ_SOURCE` 切换）、可见性与刷新健康度 |
| L7 | `meridian/server.py` | 本地 HTTP 服务、静态路径限制、刷新 token 提取/校验与静态缓存策略 |
| 入口 | `app.py` / `main.py` | `app.py` 为薄 CLI 与部署兼容门面（上限 250 行）；`main.py` 为腾讯云只读 FastAPI 入口 |
| 影子 | `intelligence/*` | 独立不可变事件决策流水线；只依赖 `meridian.network`，禁止反向导入 `app`/`main` |

## 并行开发约束

1. 新增业务规则、常量或安全响应头只写唯一权威来源（`meridian/domain.py`、`intelligence/policy.py`）。
2. 新增顶层包或运行时模块时，必须同步更新 `Dockerfile`、`scripts/cloud/package_release.py`、`scripts/security-check.ps1` 与 `tests/test_architecture.py` 中的 `MERIDIAN_LAYERS`。
3. 仓内脚本、评估工具与新测试直接导入权威 `meridian.*` 模块，不向 `app.py` 添加业务逻辑。
