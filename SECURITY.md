# Meridian 安全基线

## 信任边界

- 公网只提供静态页面、只读查询 API 和固定收件人的反馈 API。
- 数据抓取、LLM 整理和备份由腾讯云后台调度器完成，不依赖公网刷新或本机自动任务。
- 所有外部文章、RSS、HTML、JSON、URL 和反馈内容均视为不可信输入。
- 生产 SMTP、LLM 和微信凭据保存在服务器 root:root、0600 的环境文件；本地测试凭据仅保存在被 Git 忽略的文件中，不进入源码发布包。

## 已实施控制

- 关闭生产 OpenAPI、Swagger 和 ReDoc，限制允许的 Host。
- CSP、HSTS、点击劫持、MIME 嗅探、跨源隔离和权限策略响应头。
- 反馈接口强制同源 JSON、8 KB 流式上限、字段校验、蜜罐、重复提交限制和多维限流。
- HTTP 刷新默认不可见；只有显式启用且提供恒定时间比较的令牌时才可调用。
- 公网查询参数使用白名单、长度与数值边界，搜索通配符按字面量处理。
- 出站抓取仅允许公网 HTTP(S)，逐跳校验重定向并限制正文和 Feed 大小。
- 前端输出统一转义，外链只接受 HTTP(S) 并使用 `noopener noreferrer`。
- 本地静态服务器把文件路径限制在 `public/` 内。
- 部署包排除凭据、日志、浏览器状态、测试、脚本、文档和本地数据目录。

## 持续维护

每次发布必须完成：

1. 运行 `./scripts/security-check.ps1`，完成回归、编译、依赖和静态安全扫描。
2. 人工复核新增的动态 SQL 结构，确认只有固定片段进入 SQL，所有外部值均通过 `?` 参数绑定。
3. 核对服务器生产环境文件权限及发布包不含凭据、数据库或日志；只发布通过验证的源码快照。
4. 公网验证安全响应头、`/docs` 与 `/openapi.json` 不可用、`/api/refresh` 默认不可见。
5. 更新“版本”Tab、应用版本号和静态资源版本。

每季度轮换 SMTP 授权码和任何仍在使用的 API 令牌；人员或设备变化、凭据疑似暴露、异常邮件激增时立即轮换。

## 事件响应

发现异常访问、反馈轰炸、数据异常或凭据泄露时：

1. 在腾讯云共享 Caddy 中暂停受影响的 Meridian 入口；保留其他项目的路由。
2. 撤销并重建相关授权码或令牌。
3. 保留云端请求日志、调度器日志和数据库备份，确认时间范围与受影响能力。
4. 停止云端写入者，从已验证的数据库备份恢复；代码回退须单独核对数据库兼容性。
5. 修复后执行完整安全回归，再恢复入口。

## 参考基线

- [OWASP HTTP Headers Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/HTTP_Headers_Cheat_Sheet.html)
- [OWASP Input Validation Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Input_Validation_Cheat_Sheet.html)
- [OWASP SSRF Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html)
- [云端发布与共享代理维护](docs/tencent-cloud-deployment.md)
