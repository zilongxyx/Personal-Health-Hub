# 阶段3.2 `edge_tls_only` 本地测试报告（未部署）

## 范围与结论

本轮仅本地代码/合成测试；Render Development 仍保持隔离诊断 Start Command，没有业务服务、真实业务数据库连接/密码、真实 HMAC/Ticket key 或 Muse VM 运行。本文分别标注本地 Mock、历史 Development Supabase 测试、真实 Render **诊断**观测与未执行的业务验收；不得以任何 Mock/旧证据冒充 Render 业务上线。

| 层次 | 本轮状态 | 可证明的边界 |
| --- | --- | --- |
| 后端完整单元/合成回归 | `python -m pytest -q -p no:cacheprovider`：**58 passed，1 条第三方 Starlette/httpx 弃用警告** | 新 `tests/test_muse_edge_tls.py` 与旧严格模式、JWT/HMAC/nonce/撤销/权限边界；TestClient peer/HTTP/头由测试自行构造，不证明公网拓扑 |
| 前端完整回归 | `npm test`：**19 passed, 2 skipped**；两个跳过为既有云端/烟测 | HTTPS onrender.com Origin、无重定向转发 Bearer、独立授权 UI；不是实际浏览器部署 |
| PWA 生产构建 | `npm run build`：**通过**，PWA service worker 产物生成 | 静态构建，不证明真实 Render/设备运行 |
| 真实 Development Supabase | **本轮未连接**；仅历史 [阶段 3.2 本机真实 HTTPS/直接 Dev DB 报告](MUSE_DEVICE_E2E_TEST_REPORT.md) 有临时 LOGIN/ACL/并发/撤销合成数据证据 | 历史直连 PostgreSQL/本机 TLS **不是** Render Session Pooler 证明；历史文档时序状态不得套用当前 ingress |
| 真实 Render | **本轮未部署/未测试业务**；用户此前提供独立 [ingress 诊断观测](MUSE_RENDER_INGRESS_DIAGNOSTIC_TEST_REPORT.md)：三次 peer `127.0.0.1`、XFP 单值 `https` | 只说明运行中的隔离诊断入口三次响应，不是 edge_tls_only 或 JWT/HMAC 业务验收 |
| 真实 Muse VM / AI /照片 | **未执行** | 未启用设备，未传真实照片，不自动写正式餐食 |

## 新模式/严格模式合成测试矩阵

| 项目 | 合成测试结果 | 证据/限制 |
| --- | --- | --- |
| 显式 edge 启动 | `RENDER=true` + `MUSE_DEPLOYMENT_ENV=development` + `MUSE_TRANSPORT_MODE=edge_tls_only`、精确 Dev URL/Host/PWA Origin/有效 `PORT` + **合成** Session Pooler DSN/CA/keys，可构造应用 | `tests/test_muse_edge_tls.py` monkeypatch PostgresJobStore 与 CA 文件存在检查；**没有**真实证书/连接/密钥 |
| 精确 Render 标记及配置拒绝 | `RENDER='true'` 合成构造成功；`'false'`、`'0'`、`''`、`'TRUE'`、缺失均拒绝 edge 启动；缺 Render Host/Dev 标识/PORT/Origin/Dev URL、未知模式亦拒绝 | 原 `bool(os.environ.get('RENDER'))` 已改为精确 `== 'true'`；edge 禁止任何 `MUSE_TRUSTED_PROXY_CIDRS`；未真正监听 |
| 旧严格模式 | 未知可信代理 HTTP + 伪造 XFP=`https` 得到明确 `HTTPS required`；显式 `/32` 严格模式及旧尾 `/`/自定义端口 Origin 能构造 | 保留旧守卫，不将 edge 设默认；严格模式真实公网 peer/XFP 仍待平台证明 |
| XFP / XFF 不认证 | 内部模拟 HTTP 无 XFP、`http`、`https`、`https,http`、两个同名 XFP 和伪造 XFF，**同一有效合成 JWT 均能签发**；无 JWT 即使附带 XFP/Host/Cookie 仍 401；无设备签名即使附带 XFP/Cookie 仍 403 | 断言 201 成功和明确拒绝原因，不用最终业务 403 冒充传输守卫通过。**这也表明直接内部明文 HTTP 若可达就被应用接受，须靠批准的 Render 内部可信假设** |
| Host/Origin/CORS | 错/重复 Host→403；**签发 POST、查询 GET、撤销 DELETE** 三条用户接口：缺失、错误、重复（同值或不同值）Origin 均 403 `origin denied`，合法唯一 Origin 才继续认证并进业务；CORS 错 Origin 无 allow-origin；无 Origin 且签名有效的设备请求→200 | Host/Origin 均非身份凭据，CORS 只限制浏览器；合法 Origin 但缺 Bearer 仍 401，伪造 JWT 仍 403 |
| 重复/缺失认证 Header | 用户三条接口缺失 `Authorization`、重复同值/不同值 Authorization 均 401；设备四种 `X-Device-*` Header 分别缺失、重复同值均 403，拒绝前 Mock nonce 集合始终为空；四 Header 恰一次且 HMAC 正确且无 Origin→200 | 使用 TestClient 原始重复 Header 列表，避免客户端字典自动去重；Origin/Host 不充当身份凭据 |
| JWT/不同用户 | 缺 JWT/Cookie 代替 JWT→401；Mock 中伪造/过期标记 JWT→403；已认证另一用户查询→404；有效合成 JWT→201/本人流程 | `MockJobStore.authenticate_user` 只模拟 Auth 验证，**没有在本轮验证真实 Supabase JWT 签名、过期与撤销**；真实服务仍把 token 交 Supabase Auth 再执行受限 RPC |
| HMAC / 时间 / nonce | 正确签名无 Origin→200；错 key、过期 timestamp、重用 nonce→403；method、path、body hash 篡改→403；禁用设备→403 | 均为本地合成 key/Mock，真实持久数据库跨实例 nonce 尚待验 |
| 签发/单次领取/并发 | edge 下授权签发→201、领取→200、再领→403；既有严格模式合成 4 并发仅 1 成功 | 数据库原子 RPC 不因 transport mode 改动，但 Render Session Pooler/生产角色尚未验证 |
| 撤销/过期/候选 | edge 下撤销后领取/访问/结果→403，任务过期拒领；合法候选提交返回 `pending_user_confirmation`、二次提交拒绝，Mock 正式餐食未写入；前端候选仅显示并要求人工核对 | 撤销不能追回先前已泄露的数据；尚无业务代理真实云端 E2E，不声称真照片/AI/UI确认已执行 |
| 限速/DoS | edge 不再按共同 `127.0.0.1` 作为唯一用户：每个**验证后** user UUID/device ID 的配额触发 429，同 peer 的另一用户仍可推进；edge 无认证共享全局每分钟 `rate`（默认120，不放松旧共享 peer 限额），认证用户/设备各 `max(1, rate//4)`（默认30）；有效 JWT 反复超限也计入全局并在上限前被拒，认证/DB 调用次数有界；不信 XFF | 一个恶意调用者仍可耗尽共享全局预算并暂时误伤他人；签名和用户身份核验先于身份配额，Free 单实例仅内存限速，不是 WAF |
| 诊断/业务隔离 | 旧 `tests/test_render_ingress_diagnostic.py` 路由白名单、无业务 import/密钥、请求日志限制保持通过；业务代码改动不触发 Render 自动部署 | 真实 Render 当前诊断服务持续运行的进程配置需用户继续核对，本轮无切换 |

## 尚未执行的真实验收及停止线

1. Render 公网 HTTP→HTTPS 重定向、受信证书、私网/内部旁路及 Free 冷启动由用户在审查后**另行批准**实际测试；本地模拟不证明 HTTPS origin 的网络拓扑，用户的个人信任假设意味着内部不可信工作负载绕过属于明确残余风险。
2. Render Secret Manager 下真实 Dev Session Pooler:5432 Host、匹配 CA `sslmode=verify-full`、长期最小权限 LOGIN / NOINHERIT/SET LOCAL ROLE/敏感 ACL/真实原子事务：**本轮未配置或连接**。历史临时直连证据不可替代。
3. 真实合成双用户 JWT 失效/伪造/过期、设备 HMAC/持久 nonce、任务撤销及并发领取、密钥/日志审查、Muse VM（若未来另行启用）的 HTTPS 出站：**均未执行**。绝不可把本地 Mock 标为这些检查通过。
4. 禁止为验收而启用真实设备、真实照片、AI、正式餐食表写入、生产部署或 `db reset`；当前诊断服务不得配置任何业务密钥或切换 Start Command。

**结论：**代码与合成回归通过，`edge_tls_only` 已实现但**尚未具备实际 Render 业务部署验收结果**；需用户接受内部可信边界、核实 Session Pooler 与真实网络/密钥后再讨论部署。