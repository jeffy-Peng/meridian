# Meridian 产品审计

基准提交 `48cac8e`。先读 [50 项任务及观测值](baseline.md)，再对照 [工作区复测](current.md)。安装 Python Playwright 并准备 Chromium 后，从仓库根目录运行以下命令。

```sh
python benchmarks/audit/probe.py --ref 48cac8e > benchmarks/audit/baseline.md
python benchmarks/audit/probe.py > benchmarks/audit/current.md
diff -u benchmarks/audit/{baseline,current}.md
```

浏览器加载真实前端，拦截所有请求，固定 25 条**合成**同日事件、两个公司、两级信源，1440×900。五类角色各 10 个顺序检查点，沿用上一步状态，包括从管理者收藏到新用户取回的交叉检查。动作是相邻检查之间的 DOM 点击或输入次数，零表示读取已有状态。全程同页，不打开外链。读者理解、实际点击可达性、用时、服务器筛选语义和生产内容准确性均未测。未达到期望的功能有些属于设计取舍，复核不等同于发布阻断。

复测从 40 项通过增至 48 项。增加筛选链接还原、多来源链接、收藏时间、日期精度、连续失败提示和收藏待核实状态。测试 25 使用了具有第二原文 URL 的模拟响应，不能推出实际合并事件均有第二个链接。新版标明本页范围，35 和 36 仍按全日要求复核。搜索词会写入地址栏，复制链接前请留意其中的查询内容。

## 基线问题与验收

前十项有浏览器复现编号。其余按基准提交的 `public/app.js` 静态路径列出复现条件，风险尚需对应交互验证。P1 涉及判断错误、数据丢失或无法阅读，P2 涉及效率与理解，P3 涉及便利性。

|级别|证据及触发条件|影响与验收建议|
|---|---|---|
|P2|16 选产品组后复制链接|接收方丢分类。显式分享链接还原组|
|P3|19 搜索事件24后分享|缺搜索上下文。用户主动选择包含查询词才分享，避免自动公开关键词|
|P2|22 仅选 A 后分享|接收方可能混入其他层级。链接能还原 A|
|P2|25 双来源卡只有一条链接|无法逐条查证。可展开已验证出处，无第二链接就注明可追溯范围|
|P2|27 只有日期显示全天|将时间精度误读成持续时间。显示时刻未知|
|P1|30 连续失败但最近无错误|同时显示正常和失败。明确最近一轮与历史范围|
|P1|35 每页10条，按重要性|第一条是9而非24。全日排序后分页，或明示仅排本页|
|P2|36 切至每页10条|误将页内10条当全天总量。标明本页或显示全日25条|
|P1|43 收藏待核实线索|回看失去限定语。保留收藏时状态及快照时间|
|P3|44 回看收藏|发布与收藏时间难辨。单独呈现 saved_at|
|P1|toggleFavorite 添加第201条时截断|静默遗失最旧收藏。满额阻止或确认后替换|
|P1|persistFavorites 写满配额|内存已更新、落盘抛错。失败给提示且内存与存储一致|
|P1|initPreferences 禁用存储访问|启动中断。无持久权限仍可阅读|
|P1|loadFavorites 双标签连续新增|旧状态覆盖另一标签。同步后两条均在|
|P1|reloadStreams 切公司后列表请求失败|旧结果留在新条件下。移除或标旧，能单独重试|
|P1|boot 概览比成功列表更晚失败|全局错误覆盖有效新闻。局部提示并保留新闻|
|P1|fetchJson 响应始终挂起|无超时，长期加载。限定等待时间并可重试|
|P2|rememberItems 连续翻不同页|旧对象持续保留。缓存受可见数据量约束|
|P2|renderEvents 折叠第一天后排序第二天|重绘重置其他日期。保留折叠状态|
|P2|fmtTimeParts 输入无效日期字符串|格式化抛错影响整页。降级为未知，其他事件可读|

## 16 项不变量的证据边界

下表定位 `tests/test_quality.py` 与 `tests/test_intelligence.py` 的基准测试名片段，属于覆盖映射，不能证明所有输入都成立。

|约束|现有证据及需补强的边界|
|---|---|
|重要性与证据分离|importance_input_has_no_evidence；增加同事实不同来源的端到端对照|
|可靠来源不增分|importance_is_independent_from_source_tier|
|转载不算独立证据|common_named_source_is_one_origin；还需跨语言转载|
|重复导入幂等|readonly_legacy_import_is_repeatable；补并发重放|
|相似事件不误并|cross_type_event_deduplication；补同类型后续进展|
|合并保留材料|recent_duplicate_consolidation_migrates_existing_evidence|
|未知日期不可冒充时刻|missing_dates_are_marked_unknown；补前端日期精度|
|未评审不展示正式评分|unstated_background_cannot_become_official_score，任务26只验证空分数|
|全量不静默隐藏|visibility_health_reports_the_unfiltered_review_queue；补全量 ID 集对账|
|多公司并集|event_filter_combines_multiple_companies；补筛选组合|
|排序稳定|event_stream_defaults_to_time；跨页范围见35|
|收藏持久|任务42只覆盖跨筛选，需刷新、配额与多标签|
|源失效保留历史|source_url_migration_preserves_source_history 只覆盖迁移，需停用后查历史|
|任务重试不重复|repeat_job_has_no_new_decision，lost_worker_lease_cannot_publish|
|影子与旧库隔离|readonly_legacy_import_is_repeatable，current_decision_snapshot_drives_opt_in_api|
|决定可追溯|histories_cannot_be_updated_or_deleted；需逐决定重建事实和规则版本|

## 评分与放行

`python benchmarks/audit/score.py < observations.json` 只汇总已审核的分项。输入为 JSON 对象，七项各填如 `"事实准确":{"score":98,"evidence":"报告路径#表名"}`。另填五个布尔值，虚构关键事实、伪造证据、传闻当事实、破坏生产数据、隐藏失败样本。任一为 true 阻断，缺项不算总分。工具不校验外部证据真实性。当前未具备正式评分条件。

建议预先固定同一留出样本、设备和评测周期。事实准确 25% 取无事实错误事件比例；情报价值 25% 取重大召回与精选精确率的调和平均；阅读效率 20% 取理解正确且三分钟内完成的阅读任务比例；时效 10% 取有明确发布时间且两小时内可见比例，未知时间单列；体验 10% 取真实用户任务完成率；工程 5% 取预先登记的质量门槛达成比例；成本 5% 取单位有效情报预算除以实耗，上限 100%。所有比例转换为百分制，样本量为零时留空。阅读效率同步报正确识别的独立有效情报数除以阅读分钟数，需对照漏选率。不可用上述 DOM 检查通过率替代真实用户表现。
