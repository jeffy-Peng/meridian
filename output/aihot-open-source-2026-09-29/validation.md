# AIHOT 调研核验记录（2026-09-29）

对象：公开仓库 `KKKKhazix/AIHOT`，克隆至独立临时目录。核验提交：`589f79eff09470b31ba8a7f1d9eb62d36ff2be6c`。

- `npm ci`：成功，安装 293 个依赖包；npm 报 `whatwg-encoding` 依赖弃用提示。
- `npm run typecheck`：成功。
- `npm run build -w @aihot/web`：成功。
- `node --test apps/web/tests/cache.test.ts apps/web/tests/request-cancellation.test.ts apps/web/tests/session-cache.test.ts`：11 项中 2 项通过、9 项失败。失败都在 `cache.test.ts` 的 Web 子进程启动阶段，Node 24.14.0 报 `ERR_UNSUPPORTED_ESM_URL_SCHEME`，消息为 `Received protocol 'c:'`；`request-cancellation` 与 `session-cache` 通过。未修改上游代码。
- GitHub CI `36501455672`：网页显示 `Status Success`，`check` 与 `docker` 作业完成。CI 为 Linux，不能替代 Windows 本机测试。
- 报告结构校验：`validate_report.py` 通过。
- HTML：由 Skill 的 `render_report.py` 生成，带 manifest；`validate_report.py --html` 通过。Chrome 首屏截图已目视检查，中文与页首布局正常。
- PDF：当前 Windows Python 缺少 `libgobject-2.0-0`。尝试获取依赖安装器时自动审批审查拒绝执行，因此没有用替代 PDF 引擎绕过 Skill 的 WeasyPrint 69.0 要求，PDF 尚未完成。

本记录只证明上述命令在本机的观察结果，不能证明 AIHOT 在真实源与模型 API 下的内容质量、长期稳定性或吞吐量。
