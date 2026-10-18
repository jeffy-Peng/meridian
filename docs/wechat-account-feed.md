# 微信公众号账号流接入说明

当前微信线索主链路已经从 `wechat_search` 改为 `wechat_account_feed`。

## 设计原则

- 不再把搜狗微信关键词搜索作为主来源。
- 只接收固定公众号账号池中的文章。
- 只接收真实 `https://mp.weixin.qq.com/s...` 原文 URL。
- 公司官方、产品线、招聘、开发者账号可以直接作为该公司的微信线索。
- 头部媒体、行业数据账号必须在标题或摘要中命中公司别名，才会进入该公司的线索池。
- 微信线索仍然独立于默认精选事件流，避免未二次确认的信息污染正式事件。

## 数据输入方式

### 0. 自托管 WeRSS / We-MP-RSS

这是当前最实用的免费方案。项目侧已经提供启动脚本：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start-wechat-rss.ps1
```

服务启动后访问：

```text
http://127.0.0.1:8001
```

默认登录：

```text
admin / admin@123
```

之后在 WeRSS 管理界面扫码授权、添加公众号，并创建 AK/SK 或 RSS 链接。

BigTech Radar 的 5 小时任务会自动加载：

```text
data/wechat-rss.env.ps1
```

可从示例复制：

```powershell
Copy-Item .\data\wechat-rss.env.example.ps1 .\data\wechat-rss.env.ps1
```

然后配置 `WECHAT_RSS_URL_TEMPLATE` 或 `WECHAT_ACCOUNT_FEED_ENDPOINT`。

### 1. 商业数据供应商 API

设置通用接口：

```powershell
$env:WECHAT_ACCOUNT_FEED_ENDPOINT="https://your-provider.example.com/articles"
$env:WECHAT_ACCOUNT_FEED_TOKEN="your-token"
```

或按供应商设置：

```powershell
$env:NEWRANK_WECHAT_ENDPOINT="https://your-newrank-proxy.example.com/articles"
$env:NEWRANK_WECHAT_TOKEN="your-token"
```

请求体格式：

```json
{
  "provider": "newrank",
  "account": "晚点LatePost",
  "biz": "",
  "days": 7,
  "count": 20
}
```

返回可为数组，或包含 `items` / `articles` / `data` 数组。

### 2. 本地 JSONL

放入 `data/wechat_articles/`：

- `all.jsonl`
- `<account>.jsonl`
- `<provider>_<account>.jsonl`

每行一篇文章：

```json
{"account_name":"晚点LatePost","title":"文章标题","url":"https://mp.weixin.qq.com/s/...","published_at":"2026-07-06T08:00:00Z","digest":"摘要"}
```

## 当前账号池

配置文件：`config/sources.json`

- `wechat_account_feed`: 441 个账号源，已启用。
- `wechat_search`: 23 个旧搜狗关键词源，已禁用，仅保留为发现漏缺账号的备用。

如果没有配置 `data/wechat-rss.env.ps1`、供应商 API、或 `data/wechat_articles/*.jsonl`，刷新任务会把公众号账号源标记为 `missing_ingestion`，表示缺少真实文章入口，而不是误报为已接入。

## 真实性判断

入库前会计算真实性评分：

- 原文 URL 是 `mp.weixin.qq.com/s...`
- 账号名称与配置账号匹配
- URL 或配置中包含 `biz`
- 账号角色为公司官方、产品线、招聘、开发者、头部媒体或行业数据
- 配置标记为已认证
- 有发布时间

低于阈值的文章会被丢弃。
