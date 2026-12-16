# Render ingress 隔离诊断测试报告

## 当前事实与范围

用户报告 Render **Development 诊断模式已运行并完成三次真实外网请求**；以下数值均来自用户回传的应用层诊断结果，不是我们独立获取的 Render 平台日志、网络抓包或官方保证。代码提交、三次应用响应均不等于正式授权代理验收。**Render 是否保证覆盖/清洗客户端伪造的 X-Forwarded-Proto，以及连接 peer 的来源和长期稳定性：仍未验证。** 不用 TestClient 结果冒充真实网关；继续保持隔离诊断模式，不启动原 Muse 授权代理、不加载 DB/Ticket/HMAC/设备凭证、不修改已应用 migration、不开启生产/Muse VM 入站。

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

`python -m pytest -q -p no:cacheprovider tests/test_render_ingress_diagnostic.py`：**5 passed**。本地模拟双重 XFP 能被标记为 `xfp_count=2/other`，证明代码可以识别而非误信，但不能证明 Render ingress 已清洗。用户已回传真实外网的脱敏观测值，但尚未提供操作日志、平台日志或具体执行命令，故不擅自声称我们亲自执行了 `python -m app.jobs.verify_render_ingress_diagnostic`；脚本即使三次观测一致，也只报告 OBSERVED，仍需平台侧证据确认究竟是哪一层清洗头。

## 用户报告的三次真实 Render 应用层观测

| 请求情形 | 应用看到的 TCP peer | XFP 条目数 | XFP 分类 |
| --- | --- | ---: | --- |
| baseline（未伪造 XFP） | `127.0.0.1` | 1 | `https` |
| spoof-http（客户端发送 `X-Forwarded-Proto: http`） | `127.0.0.1` | 1 | `https` |
| spoof-chain（客户端发送 `X-Forwarded-Proto: https,http`） | `127.0.0.1` | 1 | `https` |

**已验证的应用观测：**在这三次请求中，运行 `proxy_headers=False` 的 Uvicorn ASGI 应用看到的连接 peer 均为 loopback `127.0.0.1`；`getlist('x-forwarded-proto')` 返回一个条目，且该条目严格等于 `https`（诊断代码只把严格等值归为 `https`）。伪造值未原样出现在应用的 XFP 分类中。未报告 Host、时间戳、请求 ID、平台内部网关日志或运行拓扑；这些信息不能据此补造。

**不能由此推出的平台事实：**`127.0.0.1` 是应用得到的 loopback peer 表示；在 Uvicorn `proxy_headers=False` 的当前入口配置下它来自 ASGI 连接对端，而非应用主动解析 XFF，但**不能据此确定链路拓扑、所在网络命名空间、Render 公网 edge 身份或稳定的可信代理地址**。可能存在本地 sidecar、同网络命名空间反向代理、转发层或其他内部链路；上述是待平台核实的可能性，不是已证实来源。三次应用响应也无法单独证明是谁设置或覆盖了 XFP、其它请求路径/部署实例是否一致、Render 是否承诺始终清洗所有重复/逗号拼接形式；不能据此设置 `MUSE_TRUSTED_PROXY_CIDRS=127.0.0.1/32`、`*` 或 `0.0.0.0/0`。

## Render 官方文档证据与缺口

- [Web Services — Connecting from the public internet](https://render.com/docs/web-services.md#connecting-from-the-public-internet) 明确写道：“Render's load balancer terminates SSL for inbound HTTPS requests, then forwards those requests to your web service over HTTP. If an inbound request uses HTTP, Render first redirects it to HTTPS and *then* terminates SSL for it.”这是平台 TLS 终止/HTTP 转发与 HTTP→HTTPS 重定向的一般说明，**不是** XFP 覆盖/清洗、受信任的 TCP peer /32 或 loopback `127.0.0.1` 来源保证。
- [Web Services — Port binding](https://render.com/docs/web-services.md#port-binding) 说明服务应监听 `0.0.0.0`、`PORT`，公网请求由 Render 转发到该端口而非直接访问；也没有指明容器看到的 peer IP 或保证其固定。
- [Fully Managed TLS Certificates](https://render.com/docs/tls.md) 描述 `onrender.com` 域名的托管 TLS 证书，但不涉及 XFP 或内部 peer。检索上述当前官方页面，**尚未找到明确说明**是否覆盖、删除客户端提供的 XFP（含多个同名头和逗号列表）、可受信 TCP peer 地址来源及变更策略。未找到不等于平台没有实现；需 Render Support 书面确认。

## Render Support 技术问题草稿（待用户提交，不含凭据/服务 URL）

> Subject: Security guarantee for X-Forwarded-Proto and loopback TCP peer on Render Web Services
>
> We run a Development Python Web Service with Uvicorn `proxy_headers=False` and an isolated diagnostic endpoint; no production traffic or business credentials are enabled. Through the public HTTPS onrender.com endpoint, a baseline request and two requests supplying `X-Forwarded-Proto: http` and `X-Forwarded-Proto: https,http` all yielded an application-observed peer `127.0.0.1`, one X-Forwarded-Proto header value, and the exact value `https` (the endpoint logs only the classification). Please confirm in writing:
>
> 1. Does Render's public ingress **always overwrite or strip** client-supplied `X-Forwarded-Proto` before it reaches a Web Service, including duplicate header lines, comma-separated values, case variants and HTTP/2? Is there any route (private network, internal load balancer, direct-to-container) by which a user-supplied value can reach the app unchanged?
> 2. What component causes the app to see TCP peer `127.0.0.1` with Uvicorn proxy header handling disabled? Is it a Render-managed local proxy/sidecar in the same network namespace, or another layer? Is this behavior documented, guaranteed across Free instances/regions/redeployments, and which source addresses may occur?
> 3. Can untrusted public clients or other tenants directly connect to the app's listener or otherwise spoof this loopback source? Which exact peer addresses (if any) and forwarded headers does Render recommend an application trust for HTTPS-only authorization? What is the change notification/support policy?
> 4. Do Render platform access/error logs ever record `X-Diagnostic-Token`, Cookie, Authorization or request bodies, and how can operators verify/suppress them? Please point to official documentation or a written security guarantee.
>
> Until these are confirmed, should we rely on any Render-provided scheme field/header for HTTPS enforcement inside a Web Service? We will keep business authorization disabled pending your response.

## 真实 Render 验收待补证据

- [x] 用户报告 baseline / 两种伪造 XFP 的应用层观测均为单个 `https`，peer 均为 `127.0.0.1`；**仅限这三次请求**。
- [ ] Render Support/平台日志证实 XFP 的覆盖与清洗责任、所有相关入口行为及 `127.0.0.1` 来源/变更范围。
- [ ] `healthz` HTTP 200/证书受信、业务端点 HTTP 404、无 token HTTP 403、body/错误 Host 拒绝的真实记录。
- [ ] 运维人工核对 Render access/error logs 不含认证头、Cookie、token/正文；诊断日志仅安全白名单字段。
- [ ] Render Free 休眠后真实恢复/重复伪造测试；最终诊断结束时才撤销临时 token。

部署操作详见 [诊断方案](MUSE_RENDER_INGRESS_DIAGNOSTIC.md)。目前**不具备进入正式 Development 授权代理部署的条件**：可信代理来源和 XFP 平台保证尚无证据，真实 Session Pooler/TLS/最小权限等独立业务前置也未验收。保持隔离诊断模式，不猜测设置 `MUSE_TRUSTED_PROXY_CIDRS`，不启用设备或正式代理；等待 Render Support 答复与用户验收。
