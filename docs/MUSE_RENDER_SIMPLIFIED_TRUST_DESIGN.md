# 阶段3.2：个人使用场景 Render HTTPS 信任机制简化——设计审查

> **历史设计记录，非当前实施状态。**本记录写于方案 A 获批和实现之前；此后用户已明确批准采用信任 Render 公网 HTTPS Ingress 的个人使用威胁模型，并已在本地实现显式 `edge_tls_only` 模式及合成测试。下文原有“拟议”“未实施”“暂不可验收”等表述与代码行号保留为**当时的分析和证据边界**，不得用于描述当前代码；正式现状、安全假设、配置及测试结果分别以 [edge_tls_only 实施文档](MUSE_EDGE_TLS_ONLY_IMPLEMENTATION.md) 和 [edge_tls_only 测试报告](MUSE_EDGE_TLS_ONLY_TEST_REPORT.md) 为准。Render 当前仍为独立诊断入口；**业务代理尚未部署或完成真实 Render 验收**。

> **设计审查，不是变更指令。** Render Development 当前只运行隔离 ingress 诊断入口；本轮不更改 Start Command、业务代码、密钥、迁移或数据库，不启用 Muse VM。用户报告的三次应用观测及 Render 平台证据缺口见 [真实诊断报告](MUSE_RENDER_INGRESS_DIAGNOSTIC_TEST_REPORT.md)。个人使用降低暴露规模，却不能让 Host、Origin 或可伪造 HTTP 头变成传输证明。

## 现有信任路径与代码定位

| 边界 | 现状与精确位置 | 是否依赖代理元数据 |
| --- | --- | --- |
| 运行模式/入口 | [run_muse_proxy.py](../backend/app/jobs/run_muse_proxy.py#L28-L74) 在 Render 模式强制 Dev Supabase URL、精确 PWA origins、`MUSE_TRUSTED_PROXY_CIDRS`、`RENDER_EXTERNAL_HOSTNAME`、Session Pooler TLS/CA；在 [86–90 行](../backend/app/jobs/run_muse_proxy.py#L86-L90) `0.0.0.0:$PORT`、`proxy_headers=False`。诊断入口为独立 [run_render_ingress_diagnostic.py](../backend/app/jobs/run_render_ingress_diagnostic.py)，不导入业务/DB。 | 业务启动依赖 CIDR；诊断不依赖 |
| HTTPS 守卫 | [muse_auth_api.py:41–43](../backend/app/api/muse_auth_api.py#L41-L43) 拒绝非 /32、/128；[62–70 行](../backend/app/api/muse_auth_api.py#L62-L70) 对应用所见 HTTP，仅当 TCP peer 属于可信列表且唯一 XFP 恰为 `https` 才放行。Render TLS 终止后向容器转发 HTTP。 | **是，当前唯一业务应用侧 HTTPS 判定路径（尚未获得代理来源可信证明）**；`request.url.scheme=https` 的直连 ASGI 场景可不经此组合 |
| 实际 peer/XFF | [muse_auth_api.py:62–65、73–90](../backend/app/api/muse_auth_api.py#L62-L90) 用真实 peer 做守卫/限速、不使用 XFF；[诊断报告](MUSE_RENDER_INGRESS_DIAGNOSTIC_TEST_REPORT.md) 仅有三次 `127.0.0.1` 应用观测，不能认定其为可信 edge。 | peer 既是当前守卫条件，也是易共享耗尽的限速键；XFF **未受信** |
| Host/Origin/CORS | [muse_auth_api.py:52–55、71–72、91–93](../backend/app/api/muse_auth_api.py#L52-L93) 精确 Host、Origin 非空时精确匹配；CORS 指定 origins/方法/头。[run_muse_proxy.py:32–41](../backend/app/jobs/run_muse_proxy.py#L32-L41) 校验配置精确 HTTPS PWA origin 与 Render hostname。 | **不依赖 XFP**；Host/Origin 可由非浏览器自行设置、Origin 可省略，二者不是入口认证；CORS 仅浏览器保护 |
| 用户 JWT | [muse_auth_api.py:111–114、136–174](../backend/app/api/muse_auth_api.py#L111-L174) 要求 Bearer；[muse_authorization.py:184–217](../backend/app/services/muse_authorization.py#L184-L217) HTTPS 请求 Supabase `/auth/v1/user` 并以同一 JWT 调受限 RPC；不接受 Cookie 作为设备认证。 | 不依赖 XFP/peer，但 Bearer **需要公网 TLS 与安全的上游传输** |
| Muse HMAC、重放 | [muse_auth_api.py:116–134](../backend/app/api/muse_auth_api.py#L116-L134) 调 [muse_authorization.py:97–133](../backend/app/services/muse_authorization.py#L97-L133)：设备独立 key、±60 秒时间戳、随机 nonce、签名绑定 device/method/path/body hash、数据库持久单次 nonce 与动态设备禁用；设备无 Cookie。 | 不依赖 XFP/peer；HMAC 不为正文加密，窃听/在途抢先仍是风险 |
| 授权票据/撤销 | [muse_authorization.py:81–94、143–181](../backend/app/services/muse_authorization.py#L81-L181) 服务端短期 ticket 派生与摘要、按状态 claim/access/submit；实际数据库事务由 [muse_store.py](../backend/app/services/muse_store.py) 和已应用 migration 实施单次消费/撤销/lease/总到期。 | 与代理元数据无关；撤销阻止后续访问，不追回已经泄露的数据 |
| PWA/Muse 出站 | [museAnalysis.ts:28–54](../frontend/src/services/museAnalysis.ts#L28-L54) 只接受无凭据、无路径/端口的 `https://<service>.onrender.com`，Bearer 不跟随重定向；Muse 合成客户端 [muse_device_synthetic_client.py:26–65](../backend/app/jobs/muse_device_synthetic_client.py#L26-L65) 限 HTTPS 且不跨站重定向签名。 | 客户端主动只访问 HTTPS，不能保证其它客户端或服务端旁路不存在 |

## Render 官方可引用保证与不能推出的结论

[Web Services — Public internet](https://render.com/docs/web-services.md#connecting-from-the-public-internet) 明确说明：Render 负载均衡器终止入站 HTTPS 的 TLS，再通过 HTTP 转发给服务；公网 HTTP 先重定向到 HTTPS。其 [Port binding](https://render.com/docs/web-services.md#port-binding) 说明公网请求转发到 `0.0.0.0:$PORT`，该监听端口**不能从公网直接访问**；同页亦说明服务可以在私网绑定额外端口。它们支持“公网 Render 托管入口强制 HTTPS”的**平台边界**，但没有给出 XFP 清洗、loopback peer 来源、私网/同实例其它服务不可绕过该入口、或端到端 TLS 的保证。应用收到的内部 HTTP 并不意味着公网明文 HTTP。三次 `127.0.0.1`/单个 `https` 观测不能补齐这些保证。

## 方案 A：只依赖 Render 公网 HTTPS Ingress（条件性简化）

**概念：** Render 边缘完成公网 TLS/HTTP→HTTPS，应用不解析 XFP/XFF、不把 peer IP 当身份；浏览器及 Muse 设备只用 HTTPS onrender.com Origin。应用仍校验精确 Host、配置的 PWA Origin、Supabase JWT、设备 HMAC/持久 nonce、票据单次消费和即时撤销。可将 peer 留作**不具安全保证**的容量统计键，但不能拿来证明 HTTPS；注意当前所有诊断 peer=`127.0.0.1` 时每 peer 限速会共享/误伤。

**拟议而非已实施的最小代码差异：**在 Render 入口停止要求 `MUSE_TRUSTED_PROXY_CIDRS`，业务 `create_app` 不再通过 `trusted + forwarded == ['https']` 放行 HTTP（改为明确 `edge_tls_only` 模式，避免误用 `require_https=False` 作普通部署全局开关）；保留 Host/Origin/JWT/HMAC/限额等逻辑。不得只删除环境变量而保留当前 `require_https=True`：Render TLS 终止后到应用是 HTTP，业务会全部 403。也不得把 `XFP=https` 或 `Host`/`Origin` 改作替代证明。设计中须把“**仅经 Render 托管公网入口访问业务监听端口、私网/同实例不能被不可信主体绕过**”明确写成基础设施先决条件，运维限制同 workspace 内不可信服务、内部端口访问和变更；如不能独立证实，则不能以应用测试宣布安全。

**风险与结论：**在“仅公网个人用户、且接受 Render 对公网入口的保证为信任边界、所有可访问监听端口的内部进程均可信”这一**额外假设被明确接受并验证**时，A 在传输层可作为取舍；它**不提供应用级 HTTPS 证明**。按本轮硬要求“HTTP 明文请求不得绕过 Render 公网 HTTPS 入口”理解为**任何来源不得对业务监听端口直发 HTTP**，现有证据不能验证私网、同实例或被攻陷工作负载的旁路，因此 **A 当前不可作为已满足该要求的部署方案**。个人使用不改变 Bearer 一旦在不可信明文链路泄露可被持有者使用、HMAC 防重放不加密正文的事实。不能以三个 XFP 观测或 Host/Origin 凭证放宽结论。

## 方案 B：最小安全替代与停止线

**当前最小且可验证的动作是零业务代码改动：**继续独立诊断，保持现有代理 fail-closed，Dev DB 设备 gate 禁用，不配置猜测的 `127.0.0.1/32`、`*`、`0.0.0.0/0` 或广泛 CIDR，不导入真实密钥、不切 Start Command。若后续得到平台对末跳来源、客户端 XFP 处理以及仅经可信入口抵达业务端口的可核验保证，可在限定信任范围内复核当前精确 /32+/128 守卫并做真实负测；**三次观测本身不足以填该值**。这一路径代码改动最少，但必须等待证明，不满足“不再等待 Support 即部署”的愿望。

若坚持不等待平台/Support 且业务必须上线、又要求防止任意内部 HTTP 绕过，**没有仅改一个 FastAPI Header 校验就可完成的安全替代**：需迁移到可控制且能证明“唯一入口/可信末跳”的专用网关/私有网络隔离，或有认证且加密的受控端到端代理→应用信道，并按其实际协议调整绑定与健康检查。Render [官方 Web Services 文档](https://render.com/docs/web-services.md#connecting-from-the-public-internet) 说明默认 ingress→服务是 HTTP，故不能声称默认配置自带应用端到端 TLS。该分支需要新增基础设施、密钥轮换与真实渗透/旁路验证，**不是本轮可直接部署的最小补丁**。

| 维度 | A：仅公网页面 TLS（有条件） | B：保持 fail-closed，待证明/自控入口 |
| --- | --- | --- |
| 公网边界 | 依赖 Render 官方 TLS 终止、HTTP 重定向及公网端口不可直接触达 | 仍依赖公网边缘；应用另外要求可验证受信末跳/内部入口控制 |
| 私网/同实例 HTTP 绕过 | 未证实排除；Host/Origin/JWT/HMAC 均非传输保证 | 无证据时不开放业务；自控入口须证明无旁路 |
| 应用修改 | 未来需显式 edge-only 模式与现有守卫/环境检查测试调整；零本轮代码变更 | 当前零代码；后续平台证明时精确受信名单或自控网关改造 |
| 测试成本 | 公网 HTTP→HTTPS、错误 Host/Origin、签名/JWT/撤销之外，**必须**查明内部可达性；TestClient 不能替代 Render 拓扑 | 真实来源/头清洗/私网旁路/网关证据与复测更高 |
| 维护成本 | 较低，但持续依赖部署拓扑/Render 的隐含约束，旁路更改可能无告警 | 当前诊断与 fail-closed 成本低；自控网关的证书/密钥/变更成本高 |
| 本轮可上线？ | **否；硬约束缺少私网/内部旁路证明** | **否；保持诊断、等待验收或重新设计可证明入口** |

**决策：**本轮 A 不作为已可安全部署的正式 Development 授权代理方案；B 推荐暂维持隔离诊断 + 业务 fail-closed。两者都不使用 XFF、不会设置通配可信代理、不取消 JWT/HMAC/票据/撤销，也不将 Cookie 用作设备认证。后续若用户决定接受 Render 公网边缘作为唯一传输边界并取得内部不可绕过的独立证据，再另行审查 A 的代码/部署计划。