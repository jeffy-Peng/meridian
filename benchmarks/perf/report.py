"""Validate corresponding payloads and render a reproducible comparison."""
import json
from pathlib import Path
from statistics import median

folder = Path(__file__).parent


def read(filename):
    header, *rows = map(json.loads, (folder / filename).read_text().splitlines())
    assert len(rows) == 6
    return {(r["size"], r["case"]): r for r in rows}


def summary(row):
    return " / ".join(str(row[f"p{n}_ms"]) for n in (50, 95, 99))


def main():
    before, after, cpu_before, cpu_after = map(
        read, ("baseline.jsonl", "after.jsonl", "profile-before.jsonl", "profile-after.jsonl"))
    print("""# 时间线查询基准

基线取自 48cac8e。运行环境为共享的 Linux x86_64，2 核配额，Python 3.12.14，SQLite 3.53.1。
脚本在独立临时 SQLite 库内构建 40 家公司，每条事件对应一条原始材料和一条来源，去重后保留 90% 的记录。
测量默认旧流程的全量时间线第一页和指定两家公司筛选，均为 20 条。覆盖 Python 查询、证据装配、内容展示处理及 JSON 序列化，不包含 HTTP 传输、前端、精选模式、模型或生产数据。

## 实测结果

每项首次调用单列，未清理系统页缓存。之后 20 次取最近秩分位数，P99 即样本最大值。单位为毫秒。
共享环境同时有浏览器任务，前后争用程度不同，墙钟波动不能直接归因于补丁。另跑每项 3 次测进程 CPU 中位数，仅用于辅助诊断。表中是否达标仍按墙钟 P95 判定。

|事件数|场景|首次调用 前→后|原版 P50 / P95 / P99|新版 P50 / P95 / P99|CPU 中位 前→后|新版 P95 目标|
|---:|---|---|---|---|---|---|""")
    for key in before:
        a, b, c, d = (measure[key] for measure in (before, after, cpu_before, cpu_after))
        assert len({row["sha256"] for row in (a, b, c, d)}) == 1, key
        name, target = ("公司筛选", 300) if key[1] == "company" else ("列表", 200)
        status = "通过" if b["p95_ms"] <= target else "未达"
        print(f'|{key[0]}|{name}|{a["first_ms"]} → {b["first_ms"]}|{summary(a)}|{summary(b)}|'
              f'{median(c["cpu_ms"])} → {median(d["cpu_ms"])}|{status} {target}|')
    print("""
六组样本前后完整响应经键排序后 SHA-256 全部一致。原始耗时、响应字节数和哈希保存在同目录 JSONL 中。

## 优化与风险

- 原查询在分页前对完整事件文本做窗口计算，聚合整张来源表，并执行单独的去重计数。新版仅对排序所需列进行去重，按代表行计数，再为当前页读取正文和来源。越界空页单独补查总数。
- 热度、分数、发布时间相同的事件增加 ID 倒序作为确定性排序，避免分页不稳定。该边界由独立测试覆盖。
- 证据原文检索使用新增的 raw_items(event_id) 索引。已有库需要在允许写入的初始化阶段创建索引，未触碰线上库。
- 仍需对候选事件逐项计算去重窗口，十万级列表不能保证达到 200 ms。建议单独复测并评估预计算代表行，同时验证公司筛选后同一事件的代表记录能否正确切换。

## 复现

分别在基线导出目录和本地修改目录根部运行下列命令。将本目录复制进基线导出目录，分别保留结果后在修改目录中汇总。

```sh
python -m benchmarks.perf.run > benchmarks/perf/after.jsonl
python -m benchmarks.perf.run --runs 3 > benchmarks/perf/profile-after.jsonl
# 基线目录中将上述两个输出依次改名为 baseline.jsonl、profile-before.jsonl，再复制回修改目录。
python -m benchmarks.perf.report > benchmarks/perf/README.md
python -m unittest discover -s tests -p 'test_perf*.py'
```
""".rstrip())


if __name__ == "__main__":
    main()
