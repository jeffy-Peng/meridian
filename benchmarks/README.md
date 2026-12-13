# Meridian 本地优化验收

基线为 jeffy-Peng/meridian 的 48cac8ee。全部更改仅在本地。评测未访问线上数据库、未触发模型计费、未更改生产发布策略。

## 阅读与交互

[任务记录](audit/current.md) 与 [旧版](audit/baseline.md) 使用同一组 25 条模拟事件。50 个顺序检查从 40 项通过增至 48 项。两项保留问题是跨页查找当日最高分和统计全日事件数。页面仅对本页排序和计数，已明确标注范围，避免用户误以为读完全天。[20 项风险及 16 条业务约束](audit/README.md) 单列既有测试与证据缺口。

[五套原型对照](variants/compare.html) 以九条固定样本比较五种宽度，含原版共 30 组。每组检查原文跳转、收藏、公司筛选。公司工作台在桌面首屏展现更多标题，小屏会遗漏最高分事件。保留原来的时间线，修复热榜窄列。768 像素首屏完整标题由 [2 条](variants/shots/O-768.jpg) 增至 [5 条](variants/shots/current-768.jpg)。未以自动化结果代替视觉偏好或阅读理解评分。

前端新增分区重试、失败后清理旧结果、满 200 条收藏防止静默淘汰、存储失败反馈、键盘标签切换、可展开来源链接、收藏时间及待核实提示。模式、来源、分类及关键词随链接恢复，查询词会留在浏览器历史和分享链接中。多条合并记录仅展示实际可追溯的链接，链接数不代表独立证据数。

[浏览器改前](browser/before/result.json) 和 [改后](browser/after/result.json) 使用 Chromium，固定随机种子 7351，按 10 类动作执行 10000 次 DOM 点击，每步检查标题集合、收藏持久化和加载状态。另测乱序、刷新、五种宽度、503 及恢复。原版注入 503 后有未处理错误并保留旧列表。新版通过。随机点击可触发隐藏控件，不能证明实际触控可达性。未完成半小时内存、全套弱网、真实用户 Web Vitals 和阅读时间验证。

## 内容与决策

[逐条编辑建议](quality/editorial.md) 覆盖 40 条已有历史事件，九条缺有效摘要。[评测报告](quality/README.md) 标出 17 条疑似漏选候选、2 条分类分歧和 8 对疑似漏合并。机器预填标签尚未人工确认，不能据此推断线上错误率。没有 1000 份原始材料、200 条完整事件或影子数据库，无法对历史 pending 逐条重跑、比较新旧模型成本或评估准确率。未生成正式产品总分。

影子流水线分别按标题及摘要所引用的主张校验数值和常见单位，避免将亿写成万。更正警示在退回上一版时保留。此规则可能增加等值换算的复核量，仍需核对语义。没有切换生产读取路径。

## 查询性能

先对窄列去重分页，再取完整文本和来源。新增 raw_items(event_id) 索引，在下一次正常可写初始化时创建。热点同分同时间按 ID 排序。详见 [并发负载报告](perf/README.md) 与 [单独复测数据](perf/solo.jsonl)。三种规模两种查询的序列化响应哈希均与原版一致。单独复测使用相同脚本，每组首次调用后计 20 次，不含 HTTP 传输。

|事件数|列表 P95 毫秒|公司筛选 P95 毫秒|
|---:|---:|---:|
|1,000|49.63|45.45|
|10,000|99.78|55.74|
|100,000|521.37|98.91|

列表目标 200 毫秒，筛选目标 300 毫秒。十万级列表仍需对全量匹配记录执行窗口排序，未达标。对照前后共享资源负载不同，不宣称线上延迟改善幅度。

## 复现和回滚

从仓库根目录运行，需要 requirements.txt、Python Playwright、系统 Chromium、中文字体及 Node。原型和基准提交对照需要保留 Git 历史。浏览器测试使用隔离页面及模拟响应。

```sh
python -m unittest discover -s tests
python -m benchmarks.quality.audit
python benchmarks/audit/probe.py
python benchmarks/browser/run.py --out outputs/interaction
python benchmarks/variants/run.py
python benchmarks/variants/verify_tablet.py
python -m benchmarks.perf.run
```

原有 166 项通过，修改后 181 项通过。Linux 未安装 PowerShell，按 scripts/security-check.ps1 逐项运行 Python 测试、compileall、Node 语法、pip-audit 和 Bandit，另运行 git diff --check。上述结果只覆盖本地检查。未验证部署、生产 HTTPS 或真实采集。

交付补丁包含产品改动、测试及 benchmarks。可在干净基线先运行 git apply --check，再应用。回滚时先用 git apply -R --check 检查是否有后续改动，确认后反向应用同一补丁。新索引可安全保留，旧代码不依赖它。测试只创建临时数据库。
