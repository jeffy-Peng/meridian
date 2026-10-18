# Meridian 事件决策离线评测

本目录只负责离线审定和评测，不修改生产数据库、筛选规则或页面展示逻辑。

## 第一轮使用流程

1. 从当前数据库只读抽取固定案例：

   ```powershell
   .\.venv\Scripts\python.exe -m evaluation.harness build
   ```

2. 在 `meridian-event-evaluation-round1.xlsx` 中核对黄色字段。只有预期标签和
   人工理由都检查完成后，才把 `审定状态` 改为 `已确认`。`E001` 是固定的字节
   银团贷款回归案例。

3. 把已确认标签同步回 `round1/cases.json`，再计算正式基线：

   ```powershell
   .\.venv\Scripts\python.exe -m evaluation.harness evaluate
   ```

4. `--include-pending` 只用于查看机器预填标签产生的预审结果：

   ```powershell
   .\.venv\Scripts\python.exe -m evaluation.harness evaluate --include-pending
   ```

正式评测器会忽略所有 `review_status` 不等于 `已确认` 的案例，防止机器预填建议
混入正式质量基线。

## 文件说明

- `harness.py`：固定抽样与指标计算。
- `round1/cases.json`：评测器读取的标准审定记录。
- `round1/event_cases.csv`：40 条事件案例的平面视图。
- `round1/duplicate_pairs.csv`：10 组重复事件对的平面视图。
- `round1/baseline.json`：最近一次评测结果。

格式化工作簿是人工审定界面，不是评测器的标准输入。完成审定后，需要先把已确认
标签同步到 `cases.json`，再生成正式基线。
