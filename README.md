# Meridian

Meridian 是一个面向中外科技公司的战略情报时间线。它把官方公告、产品与工程动态、媒体报道和微信信号统一入库，提供公司归因、事件分类、去重、重要性排序、证据强度和原文追溯。

安全边界、发布检查和事件响应流程见 [`SECURITY.md`](SECURITY.md)。

新事件决策流程已提供独立的本地影子实现：[`docs/event-pipeline-v1.md`](docs/event-pipeline-v1.md)。运行 `scripts/run-shadow-pipeline.ps1` 可只读导入原始材料，使用 V4.1 Flash 分别提取事实、分类、评估与生成发布决定。现有页面默认不切换；可通过本地读取开关预览新发布快照。

## 设计原则

- 外部内容一律视为不可信数据，展示前转义，抓取时限制协议、目标网络、重定向和响应大小。
- “重要性”和“证据强度”分别计算。来源更可靠不代表事件更重要，关键词更多也不代表事实更可信。
- 每条事件保留可追溯证据、内容整理方式和时间精度；原文没有日期时明确标记为未知。
- HTTP 刷新接口默认关闭。腾讯云调度器负责生产采集；本地修改代码并通过验证后，发布代码到云端。

## 架构

核心后端按严格单向分层组织在 `meridian/` 包中，模块边界与自动化防回归约束见 [`docs/architecture.md`](docs/architecture.md)：

- `meridian/`：领域策略（`domain`）、文本与相似度（`text`）、SSRF 抓取（`network`）、归因分类与质量门禁（`classification`）、SQLite 存储与配置同步（`db`）、去重（`dedup`）、RSS/HTML/监管公告/微信适配器（`feeds`/`filings`/`wechat`）、LLM 结构化评审（`llm`）、采集刷新流水线（`pipeline`）、展示修饰（`presentation`）、只读查询 API（`queries`）及本地 HTTP 服务（`server`）。
- `app.py`：薄 CLI 入口与部署兼容门面（`--serve` / `--refresh` / `--enrich`）。
- `main.py`：云端 FastAPI 入口；API 只读访问持久数据库，并处理反馈限流与邮件投递。
- `intelligence/`：独立的本地影子事件决策流水线（仅依赖 `meridian.network`）。
- `public/`：Caddy 与静态网页容器提供的无框架前端；云端首页读取实时 API，信源目录按需加载。
- `scripts/build-bootstrap.py`：本地快照工具；生产发布不使用本地数据快照。
- `config/sources.json`：公司、实体别名、主题、来源和来源分级。
- `scripts/deploy-cloud.ps1`：本地代码快照、测试验证、云端构建、备份和发布。
- `scripts/cloud/scheduler.py`：云端每小时采集和 LLM 整理。

## 本地运行

```powershell
python -m pip install -r requirements.txt
python app.py --serve --port 8765
```

打开 `http://127.0.0.1:8765`。本地服务默认不自动刷新；本机生产定时任务和 WeRSS 开机启动已停用。

初始化或刷新数据：

```powershell
python app.py --refresh
python app.py --enrich --enrich-limit 12
```

这些 CLI 操作不依赖 HTTP 刷新接口。

## HTTP 刷新接口

`POST /api/refresh` 只有在配置 `MERIDIAN_REFRESH_TOKEN` 后才可用，并要求以下任一请求头：

```text
Authorization: Bearer <token>
X-Meridian-Refresh-Token: <token>
```

未配置 token 时返回 `503`，错误 token 返回 `401`；不存在 GET 刷新接口。云端公开 API 默认隐藏刷新入口，采集由后台调度器执行。

## 微信接入

复制 `data/wechat-rss.env.example.ps1` 为本地环境文件并填写凭据。该文件已被 Git 和 Vercel 排除。

公众号身份统一登记在数据库的 `wechat_accounts` 名录中，采集通道仍通过关联的 `sources` 运行。名录会在 `sync_config()` 时从现有企业公众号和公共媒体公众号配置自动生成并去重，因此账号身份、可信度和关注主题不会与某一个采集工具绑定。`GET /api/wechat/accounts` 可查看完整名录、最近采集状态和历史原始材料数量。

公众号状态不会再把空结果统一记为成功：`no_recent_articles` 表示通道正常但近期没有文章；`wechat_not_logged_in` 表示 WeRSS 微信登录失效；`account_not_found` 表示通道中没有定位到该账号；`missing_ingestion` 表示尚未配置可用采集通道。

Docker 方式要求：

- 使用唯一的强密码；
- `WECHAT_WERSS_IMAGE` 必须设置为 `name@sha256:...` 镜像摘要；
- 服务只绑定 `127.0.0.1:8001`，不会暴露到局域网。

## 测试

```powershell
python -m py_compile app.py main.py
python -m unittest discover -s tests -v
```

测试覆盖关键词边界、实体误归因、重要性/证据分离、SSRF 防护、刷新接口契约、输入边界和前端转义约束。

## AI 内容压缩

复制 `data/llm.env.example.ps1` 为 `data/llm.env.ps1`，只在本机填写 DeepSeek API Key。流水线固定使用 `deepseek-v4-flash` 的非思考模式，把每条新候选事件压缩为一段信息密度较高的中文概括，并记录模型版本。新事件未完成 AI 压缩时保留在补写队列，不进入公开时间线；既有历史事件不强制重算。系统不会再把原文开头的固定字符当作新事件摘要展示。

SEC 官方接口要求自动访问者声明身份。把 `SEC_CONTACT_EMAIL` 写入被 Git 忽略的 `data/sec.env.ps1`；`scripts/run-pipeline.ps1` 会自动加载它。手动运行 `python app.py --refresh` 或启动本地服务前，先执行 `. .\data\sec.env.ps1`。需要完全自定义标识时，可改用 `SEC_USER_AGENT`，例如 `Meridian/1.0 ops@example.com`。

## 部署

```powershell
.\scripts\deploy-cloud.ps1
```

正式入口只有 **https://meridian.jeffy.cc/**，运行于腾讯云。Vercel 托管已暂停且 Git 自动部署已断开。发布脚本先验证本地源码快照，通过后才上传并更新云端应用；不会上传本地 `radar.db` 或覆盖生产数据、凭据、WeRSS 和共享代理。详细操作及回退边界见 [`docs/tencent-cloud-deployment.md`](docs/tencent-cloud-deployment.md)。

### 版本发布约定

每次产品更新必须同时完成以下三项，避免页面能力与版本记录失配：

1. 更新 `public/index.html` 中的 `app-version`、当前版本卡片和版本记录。
2. 提升 CSS/JS 静态资源查询版本，确保浏览器获得本次发布内容。
3. 运行完整测试、发布生产环境，并验证 `https://meridian.jeffy.cc` 页面和 API。

## 生产更新任务

生产采集、最多 30 条 DeepSeek 内容压缩和持久数据库写入由腾讯云调度器每小时执行，不依赖本机在线。API 使用只读连接；调度器为日常写入者，超过 2 小时未刷新时页面显示过期警告。

Windows 的 Meridian Hourly Refresh 已禁用，旧定时任务修复和 Vercel 发布脚本会直接停止。修改产品代码后使用 `scripts/deploy-cloud.ps1`；它不会在本机先抓取生产数据。云端最近运行状态位于 `/var/lib/meridian/state/scheduler-health.json`，每日备份由 `meridian-backup.timer` 执行。

## 主要 API

- `GET /api/overview`
- `GET /api/events`
- `GET /api/daily`
- `GET /api/dailies`
- `GET /api/companies`
- `GET /api/sources`
- `GET /api/wechat/accounts`
- `GET /api/status`
- `POST /api/refresh`（默认关闭，需要 token）
