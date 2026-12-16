# 阶段3.2 `edge_tls_only` 本地实现（未部署）

> 用户批准个人使用威胁模型：Render 公网 HTTPS Ingress 是公网 TLS/HTTP→HTTPS 边界，Render 内部网络视为可信基础设施。**本轮仅本地代码与合成测试**，Render 仍运行 `python -m app.jobs.run_render_ingress_diagnostic`；未推送/部署业务、未配置真实数据库或 HMAC/Ticket 密钥、未启用 Muse VM。此模式**不防**能从同一内部网络/同实例直连业务 HTTP 端口的不可信工作负载，也不能用 Host/Origin 证明曾经经过公网 TLS。

## 显式模式与配置

- `MUSE_TRANSPORT_MODE=edge_tls_only` 是 **仅 Render Development** 的显式选择，缺省仍为 `strict_https`；未知值拒绝启动。要求平台变量**精确字符串** `RENDER=true`（`false`、`0`、空值、`TRUE` 和缺失均拒绝 edge 启动）、操作者显式 `MUSE_DEPLOYMENT_ENV=development`、精确单标签 `RENDER_EXTERNAL_HOSTNAME=<服务>.onrender.com`、明确存在且有效的 Render `PORT` (1–65535)、精确 `SUPABASE_URL=https://jtkhpekamdwmodekufov.supabase.co`、至少一个精确 HTTPS PWA Origin（edge 不允许尾 `/`、自定义端口/路径/用户/查询），且**不得出现** `MUSE_TRUSTED_PROXY_CIDRS`（包括空值、`*`、`127.0.0.1/32` 或 `0.0.0.0/0`）。`RENDER` 与环境标识只是部署配置标记，不是请求来源证明；禁止在未知/生产环境以人工设置该标记冒用 Render。
- 保留运行前已有的安全条件：Session Pooler **Session Mode:5432**，Dev 专用 `muse_analysis_dev_login.jtkhpekamdwmodekufov`，`sslmode=verify-full` 和匹配 CA 文件、`SUPABASE_URL` Dev 项目、仅 publishable key、独立至少 32 字节 ticket 与设备 HMAC keys、已禁用设备 gate/NOINHERIT/SET LOCAL ROLE/敏感 ACL 校验。缺任一配置时启动失败；本轮没有创建真实长期 LOGIN/上传 CA 或读取真实 Secret。**不得配置 Service Role Key 给代理。**
- 旧 `strict_https` 保留：应用所见非 HTTPS 请求只有从事先证实的**精确** /32 或 /128 peer 且唯一 `X-Forwarded-Proto: https` 才能通过；未配置 peer 在内部 HTTP 下 fail closed，旧允许的 HTTPS PWA Origin 尾部 `/` 与显式端口仍兼容。不要在旧模式猜测 `127.0.0.1/32`、使用 `*`/宽泛 CIDR 或 `forwarded_allow_ips='*'`。

## 核心差异与不变边界

- [run_muse_proxy.py](../backend/app/jobs/run_muse_proxy.py) 先校验 mode/Render/Development/PORT/Dev URL/精确 Host/Origin，再执行原有 DB/CA/权限/密钥检查；仅 edge 模式禁止可信代理 CIDR，使用 `create_app(..., transport_mode='edge_tls_only')`。Uvicorn 仍 `proxy_headers=False`、`access_log=False`，Render Start Command **目前不改变**。
- [muse_auth_api.py](../backend/app/api/muse_auth_api.py) 在 edge 模式跳过请求协议推断：**既不读取** XFP/XFF **也不检查** `request.url.scheme` 或 peer 来证明公网 TLS。保留精确 Host、CORS、64 KiB 流式请求上限和固定 `/healthz`。**用户授权签发、查询、撤销**都须恰好一个与白名单精确相同的 `Origin`；Muse 设备请求可以不带 Origin，但必须完成 HMAC/时间戳/nonce 验证；若提供 Origin，则非白名单或重复仍被拒。Host/Origin 可由非浏览器伪造，CORS 和 Origin 均不能替代 JWT/HMAC。请求来自任何非 Render 入口/可直连内部 HTTP 时，应用无法检测，必须由已批准的基础设施威胁模型承受。
- JWT Bearer 仍先由 [SupabaseUserClient](../backend/app/services/muse_authorization.py) 交给 Dev Supabase Auth 验证，然后受限 RPC 再绑定 owner/meal/action；新增 `PostgresJobStore.authenticate_user` 仅供**认证后**按真实 Supabase user UUID 分层限速，最终业务 RPC 再校验一次。此额外 Auth 请求增加延迟/配额成本，不能把未经验证的 JWT 字符串或 user_id 头当身份。无效/过期 JWT 不得放行。用户三个接口的 `Authorization` Header 必须恰好出现一次且为非空 Bearer；缺失、重复（即使值相同）或 Cookie 代替均拒绝，绝不把 Origin 当身份凭据。无设备 Cookie 鉴权。
- 设备的 `X-Device-Id`、`X-Device-Timestamp`、`X-Device-Nonce`、`X-Device-Signature` 必须**各恰好出现一次且非空**；缺失/重复在调用 HMAC 或消费 nonce 前即拒绝。其余仍经独立 HMAC（device_id + timestamp + nonce + method + path + body hash）+ ±60s + 数据库持久 nonce 与实时 device gate；认证后才以 device_id 限速。票据服务端持有、短时/单次领取、撤销/过期/审计及候选**不自动覆盖正式餐食**均不变。PWA 的 [museAnalysis.ts](../frontend/src/services/museAnalysis.ts) 只允许 `https://*.onrender.com` 的独立无凭据 Origin、`redirect:'error'`、Bearer 不放 URL；合成设备客户端 [muse_device_synthetic_client.py](../backend/app/jobs/muse_device_synthetic_client.py) 强制 HTTPS、证书校验、禁止跟随重定向，每次重新生成 timestamp/nonce/HMAC，不打印 key/ticket。
- 预认证共享全局窗口在 edge 每分钟至多 `rate_limit_per_minute`（默认 120，**不放松旧严格模式共享 ingress peer 的 120 次入场限额**）；严格模式仍有 peer 窗口及 `rate_limit_per_minute×4` 全局窗口。edge **不用 loopback peer 作为用户身份**。有效 user UUID / HMAC 验证后的 device_id 各自有 `max(1, rate_limit_per_minute//4)`（默认 30）窗口；超额 429 仍消耗全局尝试预算，避免持有效凭据者无限驱动 Supabase Auth/nonce DB。**残余可用性风险：**任意公网无效请求或有效主体仍可耗尽全局预算并短时误伤他人；单实例内存限速不跨实例、不构成 WAF；身份验证本身在限速前发生，需平台级抗滥用/监控、真实负载测试。绝不把 XFF/原始 device_id/未验证 JWT 当认证后限速键。

## 后续部署步骤（本轮一律不执行）

1. 用户审核代码/测试/残余内部明文风险，另行确认 Render 公网 HTTP 重定向、公网端口不可直达、实际服务无不可信同网直连途径；确认仍接受 Render 内部网络可信假设。三次诊断 `127.0.0.1/XFP=https` **不是**后者的证明。
2. 独立提供 Dev Session Pooler Host 与相匹配的 CA，审计持久最小 LOGIN/角色/ACL/事务；诊断服务继续**不配置业务 Secret**。若将来部署业务，应在经过审批的服务/变更窗口中配置本节变量，并且先保持 Dev DB 设备 disabled，不给 VM 真 key。使用 `python -m app.jobs.verify_render_pooler_dev` 只在经审批且已安全提供 Secret 后验证；这一步目前未执行。
3. 经单独批准后业务 Start Command 才可改为 `python -m app.jobs.run_muse_proxy`、Root Directory `backend`、Build `pip install -r requirements-stage3.txt`、Health `/healthz`；`/healthz` 仅 liveness，数据库失败启动 fail closed。随后由运维分别验证公网 HTTP→HTTPS/TLS 证书、真实 Host/Origin/JWT/HMAC 负测、Free 冷启动、撤销/并发/DB 原子性；只看本地 TestClient **不能**声称真实 Render 验收。

**回滚（将来若业务曾被批准并实际部署）：**立即保持/恢复 Development DB device gate disabled，停止业务服务/恢复独立诊断 Start Command，移除业务 Secrets（诊断模式发现业务变量会拒绝启动）、轮换可能暴露的 key；确认 `/v1/*` 都为 404、仅诊断接口可访问。不可执行 `db reset` 或改历史 Migration。本轮无需回滚远端：目前没有业务部署。