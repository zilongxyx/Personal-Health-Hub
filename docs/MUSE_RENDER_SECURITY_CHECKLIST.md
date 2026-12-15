# Render Development 授权代理安全验收清单

- [x] 独立 Web Service 入口读取 PORT、监听 0.0.0.0；Uvicorn 不自动信 X-Forwarded-*，容器不配置公网 TLS。
- [x] 非业务 `/healthz` 仅返回 `{"status":"ok"}`，无数据库、凭证或设备状态。
- [x] Render 模式要求实际 `*.onrender.com` Host、精确 Dev Supabase URL 与显式可信 ingress peer /32 或 /128；不接受代理头通配信任。不可信对端注入 `X-Forwarded-Proto=https` 不提升业务 HTTP。
- [ ] **真实 Render ingress 待测**：平台对客户端同名 forwarded 头的覆盖/清洗、容器实际 peer 地址、Host 传递、HTTPS 跳转；未证明前不得启用设备密钥。
- [x] CORS 仅允许配置的完整 HTTPS Origin；拒绝跨源浏览器请求。前端 API URL 只接受公开 onrender.com HTTPS Origin。Origin 不是认证，JWT/HMAC 仍需独立验证。
- [x] 客户端声明 Content-Length 与实际分块 POST 请求均限制 64 KiB；设备签名使用原始请求体。
- [x] 应用层单实例按真实连接 peer + 全局窗口做**基本过载限速**，返回 429/Retry-After；不信 XFF 或设备 ID 来绕过。**残余可用性风险：**共享 ingress peer 意味未认证流量可耗尽同一限额，令合法用户/设备被 429；必须另有边缘 WAF/按真实源限速及监控，并在真实 Render 环境压测后才可视为可用性达标。多实例须改共享原子限速。
- [x] 设备错签、nonce 重放、并发领取一次、撤销与到期由 Development 本机真实 HTTPS+PG 测试覆盖；未上 Muse 真机。
- [x] Dev DB `muse_analysis_proxy NOLOGIN`、短期临时 LOGIN NOINHERIT/SET LOCAL ROLE/ACL 已经真连验证；故意赋直接 SELECT 后 adapter fail closed。**这不是 Session Pooler 证明。**
- [ ] **真实 Session Pooler 待测**：Dashboard 提供实际 IPv4 Session Pooler Host，`5432`、`muse_analysis_dev_login.jtkhpekamdwmodekufov`、与该 Host 匹配 CA、`sslmode=verify-full`、真实 LOGIN、`pg_stat_ssl`、INHERIT FALSE/SET TRUE/ADMIN FALSE、两次连接隔离。禁止 transaction pooler `6543`、postgres/service_role/superuser。
- [x] 启动需关键变量、CA 文件存在、正确 Dev pooler DSN；失败不监听。Supabase JWT 客户端仅 HTTPS、不跟重定向、不继承环境 HTTP_PROXY。数据库 SQL 固定参数化，不开放通用 PostgREST/Storage 代理。
- [x] `.env`、`.crt`、私钥/常见密钥扩展均 Git 忽略；提交前复核暂存清单与秘密扫描。使用 Render Secret Files/Secret Environment 管理证书和密钥，不将真实值写在文档、render.yaml、日志、设备对话。
- [ ] Render Free 冷启动/休眠后实际恢复：有真实服务 URL 后执行，不以本地 TestClient 代替。
- [ ] 真机 Muse VM 始终无公网入站；只有 Dev ingress、Secrets、池化证书/角色和设备 gate 审核完成后才由用户按合成脚本执行出站验收；无真人照片/AI/生产数据。

**发布门槛：** 所有待测项为阻断项，未通过前仅能提交功能分支供 Render 读取，不能宣称真实 Render/Session Pooler/真机验收。安全失败时先 DB 设备 gate 禁用，再撤销/轮换设备和代理凭据，审查审计记录。