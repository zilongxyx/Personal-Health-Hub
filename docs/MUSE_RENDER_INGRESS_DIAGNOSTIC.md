# Render Development ingress 隔离诊断方案（诊断模式运行中）

> 用户已报告完成 Render Development 隔离诊断模式的三次真实外网请求；实测观测与平台证据缺口见 [诊断测试报告](MUSE_RENDER_INGRESS_DIAGNOSTIC_TEST_REPORT.md)。继续保持诊断模式，不切换正式业务入口。此模式独立于授权代理：不加载 Supabase/PG/HMAC/Ticket/设备密钥，不调用数据库，不启用 Muse 设备，不处理餐食/照片/AI，也不修改任何 Migration。诊断分支已推送；**当前应用层观测不能代替 Render 平台保证或授权代理部署许可**。

## 启动隔离与配置

- Root Directory：`backend`；Build Command：`pip install -r requirements-stage3.txt`；**临时** Start Command：`python -m app.jobs.run_render_ingress_diagnostic`；Health Check：`/healthz`；Free Development 服务。**不要使用** `python -m app.jobs.run_muse_proxy` 启动此轮诊断。
- 只提供 `MUSE_INGRESS_DIAGNOSTIC_MODE=development`、`RENDER_EXTERNAL_HOSTNAME=<实际服务>.onrender.com`、随机独立且至少 32 字符的 `MUSE_INGRESS_DIAGNOSTIC_TOKEN`（由 Render Secret Environment 安全注入），以及平台 `PORT`。token 不是 Muse 设备 HMAC/Ticket/DB 密钥；仅用于临时诊断，结束后撤销。不要把真实 token 写入脚本参数、Git 或聊天记录。
- **不配置** `SUPABASE_URL`、`MUSE_AUTH_PUBLISHABLE_KEY`、`MUSE_PROXY_DATABASE_DSN`、`MUSE_PROXY_DB_CA_PATH`、`MUSE_TICKET_SECRET_B64`、`MUSE_DEVICE_KEYS_JSON`、`MUSE_AUTH_ALLOWED_ORIGINS`、`MUSE_DISABLED_DEVICES`、`MUSE_TRUSTED_PROXY_CIDRS` 或 Service Role Key；发现任一业务配置时诊断进程直接拒绝启动。不要把旧业务 Secret Environment 挂在诊断服务上。
- 独立入口只导入标准库、FastAPI、Uvicorn，监听 `0.0.0.0:$PORT`，`proxy_headers=False`、`access_log=False`；不信客户端 XFF/Proto 填充真实 TCP peer，不配置可信代理 `*`、RFC1918 宽泛 CIDR 或任何业务路由。
- GET `/healthz` 固定返回 `{"status":"ok"}`，不访问数据库或配置。GET `/__diagnostics/ingress` 需独立 `X-Diagnostic-Token` HTTP Header + 精确 Render Host，拒绝所有 URL Query 参数与请求正文，最多 30 次/分钟/实际 peer；仅记录经过 IP/Host 规范化的**真实 TCP peer、Host、X-Forwarded-Proto 是否存在/数量及 `http`/`https`/`other` 分类**。不记录 XFP 原值、Cookie、Authorization、JWT、token、其他头、body 或查询参数；未知路径和任何 POST/业务路径返回 404。受限端点只供短时运维诊断，不是可复用的业务鉴权。

## 在真实 Render 服务上的验收顺序

1. 用户已报告完成三次外网诊断请求；请留存部署版本与时间，并由用户核对当前 Render 仍为 Development、Start Command 确实为独立诊断命令、无业务 Secret。三次应用观测及尚缺的 Render 平台证据见 [诊断测试报告](MUSE_RENDER_INGRESS_DIAGNOSTIC_TEST_REPORT.md)；**不要切换业务部署**。
2. 核对实际 `https://<服务>.onrender.com/healthz` 的证书由受信 CA 签发，固定 HTTP 200 JSON；`/v1/device/jobs/next` 和 `/v1/meal-analysis/grants` 都是 404；无 token 请求诊断路径 403；错误 Host/带 body 请求拒绝。
3. 在操作者的受控终端通过环境变量安全注入 `MUSE_INGRESS_DIAGNOSTIC_URL`（精确 HTTPS onrender.com Origin）和临时 `MUSE_INGRESS_DIAGNOSTIC_TOKEN`，执行 `python -m app.jobs.verify_render_ingress_diagnostic`。它不跟随重定向、不继承本机 HTTP_PROXY，不打印 token，依次发送 baseline、客户端伪造 `X-Forwarded-Proto: http`、伪造 `X-Forwarded-Proto: https,http`，同时伪造 XFF 标记，比较实际返回的 peer/Host/XFP 分类。
4. **通过条件**：三次真实 Render HTTPS 请求都观测到 `xfp_present=true`、`xfp_count=1`、`xfp_class=https`，实际 peer 为 IP 且不被伪造 XFF 改写；还需结合 Render 平台侧配置/日志确认该头确由 ingress 覆盖、日志仅有安全元数据。仅凭三次应用响应**不能证明是哪一层改写了头**。若任一请求返回 `http`、`other`、缺失、多值或内容无法解释，判失败，不能信该转发头、不能配置业务可信代理。请求间 peer 可因边缘负载均衡变化，需记录多轮且由平台验证实际 ingress 对端来源和稳定性；单次成功**不证明**可信 peer IP 长期固定，也不证明客户端非 TLS 明文无法到达边缘。
5. 还应从公网故意请求 `http://<服务>.onrender.com/healthz`，确认 Render 仅重定向 HTTPS；检查 Render 平台 access/error logs 不含 Cookie/Authorization/诊断 token（平台日志策略需运维人工核对，不在本地模拟中冒称已验）；Free 休眠并冷启动后复测固定 health 和伪造头路径。
6. 结束后撤销/轮换临时 token、停止/删除诊断部署；**不要直接切换业务 Start Command**。业务服务还需真实 Session Pooler verify-full、NOINHERIT/SET LOCAL ROLE/ACL 证明、动态禁用默认、精确 Origin/可信代理真实对端审核及用户另行验收。

如 Render 不提供可验证的 ingress 对端或不保证清洗客户端 forwarded 头，当前业务代理必须继续 fail closed；**不可设置 `MUSE_TRUSTED_PROXY_CIDRS=*` 或 10.0.0.0/8 等宽泛网段绕过**。不向 Muse VM 开放任何入站。
