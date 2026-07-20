# Meridian

Meridian 是一个面向中外科技公司的战略情报时间线。它把官方公告、产品与工程动态、媒体报道和微信信号统一入库，提供公司归因、事件分类、去重、重要性排序、证据强度和原文追溯。

安全边界、发布检查和事件响应流程见 [`SECURITY.md`](SECURITY.md)。

## 设计原则

- 外部内容一律视为不可信数据，展示前转义，抓取时限制协议、目标网络、重定向和响应大小。
- “重要性”和“证据强度”分别计算。来源更可靠不代表事件更重要，关键词更多也不代表事实更可信。
- 每条事件保留可追溯证据、内容整理方式和时间精度；原文没有日期时明确标记为未知。
- HTTP 刷新接口默认关闭。生产数据通过本地定时流水线生成数据库快照，再部署快照。

## 架构

- `app.py`：SQLite 数据模型、抓取、归因、分类、评分、本地 HTTP 服务和 API。
- `main.py`：FastAPI/Vercel 入口；运行时数据库每个进程只初始化一次。
- `public/`：由 Vercel CDN 直接提供的无框架前端；首屏只加载概览、热点和事件，信源目录按需加载。
- `scripts/build-bootstrap.py`：部署前从只读数据库快照生成 CDN 首屏数据，动态 API 作为交互与故障兜底。
- `config/sources.json`：公司、实体别名、主题、来源和来源分级。
- `scripts/run-pipeline.ps1`：本地刷新、LLM 整理和快照部署流水线。

## 本地运行

```powershell
python -m pip install -r requirements.txt
python app.py --serve --port 8765 --refresh-interval-minutes 60
```

打开 `http://127.0.0.1:8765`。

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

未配置 token 时返回 `503`，错误 token 返回 `401`；不存在 GET 刷新接口。公开部署建议继续使用快照流水线，不要依赖无持久存储的 Serverless 刷新。

## 微信接入

复制 `data/wechat-rss.env.example.ps1` 为本地环境文件并填写凭据。该文件已被 Git 和 Vercel 排除。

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

## 部署

```powershell
vercel login
.\scripts\deploy-vercel.ps1
```

部署脚本不会在命令行参数中传递 LLM 密钥。生产环境变量应提前使用 `vercel env add` 配置。`radar.db` 是有意包含的只读数据快照；日志、浏览器状态、输出文件和本地凭据均被排除。

### 版本发布约定

每次产品更新必须同时完成以下三项，避免页面能力与版本记录失配：

1. 更新 `public/index.html` 中的 `app-version`、当前版本卡片和版本记录。
2. 提升 CSS/JS 静态资源查询版本，确保浏览器获得本次发布内容。
3. 运行完整测试、发布生产环境，并验证 `https://meridian.jeffy.cc` 页面和 API。

## 生产更新任务

生产站使用只读数据库快照。本机 Windows 定时任务每小时执行：信源抓取、最多 30 条 DeepSeek 内容压缩、数据库快照发布。任务采用单实例模式，上一轮尚未结束时不会并发启动下一轮；超过 2 小时没有成功刷新时，页面显示数据过期警告。

项目移动目录后，应修复定时任务中的绝对路径：

```powershell
.\scripts\repair-scheduled-task.ps1
```

手动执行完整更新：

```powershell
.\scripts\scheduled-refresh.ps1
```

最近一次运行结果写入 `logs/refresh-health.json`，完整过程写入带时间戳的 `logs/refresh-*.log`。

## 主要 API

- `GET /api/overview`
- `GET /api/events`
- `GET /api/daily`
- `GET /api/dailies`
- `GET /api/companies`
- `GET /api/sources`
- `GET /api/status`
- `POST /api/refresh`（默认关闭，需要 token）
