# 阶段3.2 Render 简化 HTTPS 信任：现有回归与后续测试计划

> **历史测试计划，非当前测试结果。**本记录写于方案 A 获批和实现之前；此后用户已明确批准个人使用场景下信任 Render 公网 HTTPS Ingress，且已在本地实现 `edge_tls_only` 并完成后续合成回归。下文原有 22 项后端/8 项前端数字、“尚未执行”“没有实现”等表述仅记载**当时**的测试与缺口，保留原分析而不覆盖；当前代码、配置和测试结果分别以 [edge_tls_only 实施文档](MUSE_EDGE_TLS_ONLY_IMPLEMENTATION.md) 和 [edge_tls_only 测试报告](MUSE_EDGE_TLS_ONLY_TEST_REPORT.md) 为准。Render 业务代理**仍未部署或完成真实云端验收**，当前继续独立诊断模式。

> 本轮仅设计审查/测试计划：未修改业务代码，未切换现有 Render 诊断 Start Command，未导入真实 DB/HMAC/Ticket 密钥，未运行真实设备、生产或数据库 reset。本文把**当前实现的合成测试**、用户报告的**真实诊断入口 HTTPS 观测**和**拟议方案 A/B 尚未执行的验证**严格区分；不宣称已对新的 edge-only 业务实现完成测试。

## 本轮执行的本地合成测试（不触达 Render 或 Dev DB）

- `python -m pytest -q -p no:cacheprovider tests/test_muse_authorization.py tests/test_muse_render.py tests/test_render_ingress_diagnostic.py`：**22 passed，1 条第三方弃用警告**。其余后端文件没有在本轮单独执行，不能把 22 项称为全套后端回归。
- `npm test -- src/services/museAnalysis.test.ts src/components/MuseConsentPanel.test.ts`：**8 passed**。前端其余测试/PWA 构建未在本轮执行。
- 使用现有合成 MockJobStore/TestClient 只读执行额外负测：`invalid JWT`→HTTP 403 `analysis request denied`；不匹配 Host→HTTP 403 `host denied`。**这是合成 mock JWT 查表，不是对 Supabase 真 JWT 加密签名的独立验证，也不是 Render 外网 Host 负测。**
- 全新 Python 解释器只导入独立 [诊断入口](../backend/app/jobs/run_render_ingress_diagnostic.py)：`app.services.muse_*`、正式业务入口、psycopg、Supabase 模块加载数量 **0**；仅证明模块导入隔离，未探测 Render 上运行进程。

| 用户要求 | 已有本地证据（现行代码） | 方案 A/B 尚缺的验证 |
| --- | --- | --- |
| HTTP 不绕过公网 HTTPS | [test_muse_render.py:40–55](../backend/tests/test_muse_render.py#L40-L55)：应用所见 HTTP + 不受信 peer/伪造 XFP 被 403；但是 Render TLS 终止后自身就是内部 HTTP，这些测试**不证明**公网 HTTP 重定向或私网不可直连。官方 [Web Services](https://render.com/docs/web-services.md#connecting-from-the-public-internet) 描述公网 HTTP→HTTPS 与负载均衡器 TLS 终止。 | 真实 `http://<service>.onrender.com/...` 在**不带 JWT/设备密钥**情况下只观察重定向、不把敏感头/正文送入首跳；平台明确指出监听端口公网不可直达；验证私网/同 workspace/同实例/sidecar 是否有旁路（否则 A 不成立）。绝不以业务密钥试探明文 HTTP。 |
| 错误 Host 拒绝 | 本轮合成请求返回 403 `host denied`；[muse_auth_api.py:71–72](../backend/app/api/muse_auth_api.py#L71-L72) 精确匹配，仅业务请求执行。 | 新模式保持精确 Host 后单测断言**具体错误详情**；外网不带敏感凭据请求错误 Host，确认边缘和应用行为；Host 本身非入口身份。 |
| 错误 Origin/CORS | [test_muse_authorization.py:146–165](../backend/tests/test_muse_authorization.py#L146-L165) 错误 Origin→403；[test_muse_render.py:59–77](../backend/tests/test_muse_render.py#L59-L77) CORS 预检不返回不允许 Origin。 | A/B 保留精确 PWA origin、Vary/OPTIONS 行为；测试**无 Origin**非浏览器设备路径仍需 HMAC、用户路径仍需 JWT；不能把 CORS 当认证。 |
| 无效 JWT 拒绝 | 本轮 MockJobStore `synthetic-invalid-jwt`→403；无 Bearer→[test_muse_authorization.py:160–164](../backend/tests/test_muse_authorization.py#L160-L164) 401；[SupabaseUserClient](../backend/app/services/muse_authorization.py#L200-L216) 将 Bearer 交给 Supabase Auth/RPC。 | 后续受控 Dev 合成账号/受控 JWT 真联调（不能打印真实 JWT）；负测失效/错用户/伪造 JWT 与正常用户，验证仍独立于转发头。当前 Render 诊断服务不处理 JWT。 |
| 无效设备 HMAC | [test_muse_authorization.py:292–308](../backend/tests/test_muse_authorization.py#L292-L308) 错密钥/过期时间戳→403、非法 candidate→422。 | 后续仅 synthetic device key 且 Dev 设备 gate 默认禁用，隔离环境中测试签名绑定方法/路径/正文以及无 Cookie；不启动真实 Muse VM。 |
| 重放请求拒绝 | [test_muse_authorization.py:220–245](../backend/tests/test_muse_authorization.py#L220-L245) nonce 重用 200→403；持久 DB 唯一 nonce 的集成证据见旧阶段 3.2 报告，仅本轮未复测。 | 未来真实 Render 多进程/重启 nonce 单次性须有 DB 后端与长期受限 LOGIN 才能验，诊断服务不能承担此验收。 |
| 撤销立即生效 | 同上 [220–245](../backend/tests/test_muse_authorization.py#L220-L245) 撤销后 claim/access/result 403，设备 gate [265–275](../backend/tests/test_muse_authorization.py#L265-L275) 立刻拒绝。 | 真实 Dev DB/Render 下撤销-并发领取竞态及冷启动后的 DB 状态需另行验收；已泄露数据不能靠撤销追回。 |
| 任务只能消费一次 | [test_muse_authorization.py:170–201、292–303](../backend/tests/test_muse_authorization.py#L170-L201) 合成 claim 再取 403、4 并发只有 1×200。 | 真实长期 Session Pooler/RPC 事务并发验证尚未完成；绝不在当前诊断服务上试业务。 |
| 诊断与业务服务隔离 | [test_render_ingress_diagnostic.py](../backend/tests/test_render_ingress_diagnostic.py) 固定 health、诊断 token、业务路径 404、错误 Host/body/query 拒绝；fresh import 0 business/DB 模块。 | 用户提供的真实诊断 XFP 观测只说明诊断可被访问；需要检查 Render Dashboard 版本、Start Command、无业务 Secret/DB 连接、业务路径实际 404，并确认意外自动部署未切换业务。 |

**注意现有测试缺口：**[test_muse_render.py:47–55](../backend/tests/test_muse_render.py#L47-L55) 中“合法”转发头的随机 meal 最终也返回 403，单凭该断言不能证明穿过传输守卫；新模式测试必须选择能区分守卫 403 与业务层 403 的状态/响应。TestClient 可自造 `request.client`、scheme 和所有头，无法检验 Render 公网网络拓扑。

## 若后续审议方案 A：拟新增而**未执行**的测试矩阵

1. **独立纯单测（synthetic，未连接数据库）：**构造经过模拟边缘的内部 HTTP 请求，不带 XFP 或带客户端恶意/重复 XFP，检查 A 的 `edge_tls_only` 模式只把它当**与身份无关的头**；保留 Host/Origin/JWT/HMAC/nonce/票据逻辑，缺 JWT 或错签名永远拒绝。对直接 HTTP 同样构造正确 Host+Origin：若 A 无法区分并放行认证业务，则将其明确记为“传输边界完全由平台保证”，**不可**把该单测解释为“HTTP 明文旁路已禁止”。
2. **网络拓扑验收（不得用真实凭据）：**从公网访问官方 onrender.com HTTP URL 检查 301/302/307/308 目的地仅 HTTPS、不会发送 Bearer/HMAC；验证容器 HTTP 端口确实不能从公网直连，并调查同 workspace 私网、同实例/sidecar、有无另一个不受信入口能给业务端口投递 HTTP+伪造 Host。只有能证明不可信主体不能这样做，才能认定 A 的前提成立；若不能，停止 A。
3. **部署/认证验收（仅新获用户授权后）：**把隔离诊断部署与未来业务部署严格分开，先验可审计 Start Command 与变量白名单，再用合成账号/设备密钥和受限 DB LOGIN 验证 JWT、HMAC、持久重放、撤销及并发单领；业务票据不能通过响应/日志暴露。当前不执行。
4. **纵深边界：**保持 PWA URL 精确 HTTPS、`redirect:'error'`、设备 HTTPS 出站；检查 HTTP→HTTPS 仅以无敏感数据请求验证，不能发送真实餐食、JWT、照片或设备密钥走 HTTP。评估共享 ingress peer 限速 DoS 和 Render Free 冷启动。

## 方案 B 的验收/停止条件

- **现在：**不改 `MUSE_TRUSTED_PROXY_CIDRS`、不设置 `*`/`127.0.0.1/32`、不切 Render Start Command、不加载任何业务 Secret，设备 gate 保持禁用；不依赖 Render 诊断三次观测当作可投入业务证据。
- **将来：**只有在平台能证明末跳来源+XFP 安全语义+唯一可达入口，或迁至自控且可验证的认证/加密入口后，才设计真实 Dev 负测与迁移/回滚方案。若内网旁路无法排除，**测试失败即停止上线**，不是放松 `require_https`/设置通配 CIDR。

**结论：**本轮测试覆盖现有代码的应用级认证和隔离行为，但既没有方案 A 的实现，也没有网络级“所有明文 HTTP 不可绕过”证据。方案 A **暂不可验收部署**；方案 B 保持 fail-closed 诊断模式，等待能证明传输边界的条件。