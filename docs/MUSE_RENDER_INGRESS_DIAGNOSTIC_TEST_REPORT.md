# Render ingress 隔离诊断测试报告

## 当前事实与范围

用户已在 Render 建立 Web Service 基础配置，但尚未点击 Deploy；本轮尚无真实 onrender.com 诊断请求/平台日志。代码提交与推送本身不等于真实部署或验收。**真实 Render ingress 是否覆盖或清洗客户端伪造的 X-Forwarded-Proto：未验证。** 不用 TestClient 结果冒充真实网关，不启动原 Muse 授权代理、不加载 DB/Ticket/HMAC/设备凭证、不修改已应用 migration、不开启生产/Muse VM 入站。

## 本地可复现检查

| 检查 | 结果 |
| --- | --- |
| 独立模块静态依赖 | 仅 stdlib、FastAPI、Uvicorn；没有业务服务/数据库模块 import |
| 缺少显式 `development` 模式、Render Host/token | 单测启动安全失败 |
| 发现任一数据库/HMAC/Ticket/Supabase 业务变量名 | 单测启动安全失败；不读取变量值 |
| `/healthz` 返回常量，任何业务/开放文档路径被拒 | 单测通过；数据库未调用 |
| 诊断路径无 Header token/错误 Host/非 GET/URL Query/带请求体被拒；响应不含 token | 单测通过 |
| 真实 TCP peer 不受 XFF 伪造影响；XFP 原值从不写日志 | 单测通过（仅本地模拟 peer） |
| Cookie、Authorization、JWT、token、body 不进入应用诊断日志 | 单测通过（仅应用日志，不覆盖 Render 平台日志） |
| 完整后端回归及前端/PWA 构建 | 后端 `37 passed`（1 条第三方弃用警告）；前端 `19 passed, 2 skipped`，PWA 构建通过 |

`python -m pytest -q -p no:cacheprovider tests/test_render_ingress_diagnostic.py`：**5 passed**。本地模拟双重 XFP 能被标记为 `xfp_count=2/other`，证明代码可以识别而非误信，但不能证明 Render ingress 已清洗。真实测试脚本 `python -m app.jobs.verify_render_ingress_diagnostic` **尚未执行**；它要求已部署的 Development Render HTTPS URL 和临时独立诊断 token，打印仅安全分类/实际 peer/Host；即使三次观测一致，脚本也只报告 OBSERVED，仍需平台侧证据确认究竟是哪一层清洗头。

## 真实 Render 验收待补证据

- [ ] `healthz` HTTP 200/证书受信、业务端点 HTTP 404、无 token HTTP 403、body/错误 Host 拒绝。
- [ ] baseline、伪造 `X-Forwarded-Proto: http`、伪造 `https,http` 的**真实**公网结果；三次是否均观测到唯一 `https`，并借助平台日志/配置确认由 ingress 覆盖。
- [ ] 运维人工核对 Render access/error logs 不含认证头、Cookie、token/正文；诊断日志仅安全白名单字段。
- [ ] 平台真实 ingress peer IP /32 或 /128 的来源、变化与清洗保证；不接受通配符或广泛 CIDR。
- [ ] Render Free 休眠后真实恢复/重复伪造测试；关闭诊断模式并撤销临时 token。

部署操作详见 [诊断方案](MUSE_RENDER_INGRESS_DIAGNOSTIC.md)。所有待补证据必须由用户实际部署并回传脱敏状态后更新；**在此之前不得启用 Muse 设备业务或声称阶段3.2真实 Render 已验收**。
