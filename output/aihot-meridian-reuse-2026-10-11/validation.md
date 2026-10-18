# 验收记录

- [x] 源码对照：固定 AIHOT 9cf2a3c；复核上游 931a4eb 增量；Meridian 快照；生产 legacy；40+10 全待确认。
- [x] 内容：六项收益与成本排序、适配边界、四阶段路线、可证伪条件；机器预填不作为人工质量。
- [x] 证据契约 3：A1/A2/A3；15 来源、6 Claim；独立性、过程、归因、反向解释和修订条件。
- [x] 机制图：自包含 SVG、可访问属性、图注、来源、区分现状与建议；保留 mechanism.svg。
- [x] 原版 Skill render_report.py 与 report.css；Python-Markdown 3.10.3；WeasyPrint 69.0；NotoSansCJKsc 常规/粗体；A4 10 页。
- [x] strict validate_report.py：Markdown、HTML、PDF 与 manifest 均通过，退出 0；见 strict-validation.txt。
- [x] PDF 视觉复核：封面、正文、图表、附录、末页；最终图表顺序核对 pipeline；中文、表格、图注无裁切或重叠。
- [x] 原件及桌面副本：见 delivery-proof.json 的逐文件 SHA-256 对比。

范围：只完成研究；未改产品、未部署、未调用付费模型、未发送外部消息。

## 事实与数字审计

- 现网状态两次只读观察一致：requested=legacy、actual=legacy、active。17 点复核实际记录时间在 production-recheck.json。
- evaluation-current.json：40 事件、10 关系均待确认；formal 有效样本 0、质量指标 null；未将 provisional 指标认定为质量。
- ModelClient：有效缓存与单批 30 次上限存在；model_runs 在请求返回或抛错后记录。AIHOT 回执在请求前持久化，跨批次预算统计尝试数，非金额硬上限。
- 关系评测不含候选召回；Meridian 影子候选按公司最近 30 条；未宣称已测出漏召比例。
- 刊期定时不覆盖；显式重新生成保留旧版；当前公開资格仍重新检查，未把快照解释为永不纠正。
- 32 份本地证据已核对 SHA-256，清单 source-manifest.json；所有 AIHOT 分析源仍对应固定提交。

## 渲染环境与限制

PDF 原生依赖从 conda-forge 的 Pango 1.56.3、HarfBuzz 11.0.1、FriBidi 1.0.17、Graphite2 1.3.15 包下载，逐包校验 SHA-256，仅解压到 outputs/research-native-20261011/prefix；其余依赖使用本机 bundled runtime。渲染进程设置 WEASYPRINT_DLL_DIRECTORIES 与 PATH，未修改系统全局环境。最终没有 DLL 别名或重复加载。安装辅助 Python 包只服务于研究环境；产品依赖文件未改。

HTML 已通过结构、证据锚点、字体嵌入与构建摘要校验。浏览器工具拒绝 file 协议，未绕过安全策略；未声称完成浏览器 HTML 视觉检查。按 Skill 视觉规范完成 PDF 封面、正文、图表页与末页复核。

研究完成不代表建议已实施；人工裁定、故障注入、付费模型比较和实际收益实验仍是后续工作。
