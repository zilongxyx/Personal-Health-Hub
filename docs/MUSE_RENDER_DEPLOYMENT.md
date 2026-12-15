# Muse 授权代理 Render Free Development 部署准备

> 仅 Development，非生产，不传照片、不运行模型、不打开 Muse VM 入站。本分支只提供**部署适配**；用户已完成 Render Web Service 基础配置但尚未点击 Deploy；本仓库尚无该服务的真实 onrender.com URL、Session Pooler Host 或长期 LOGIN。不得把本机直连 PostgreSQL 与本机自签 HTTPS 测试当作 Render 实测。

## 独立 ingress 诊断模式

首次点击 Deploy **前**请先按 [Render ingress 诊断方案](MUSE_RENDER_INGRESS_DIAGNOSTIC.md) 切换为独立无业务 Start Command，仅提供独立临时诊断 token；不得配置 Supabase、数据库、Ticket 或 Muse 设备密钥。该服务诊断通过不代表授权代理已就绪；恢复业务命令须另行通过真实 Session Pooler 和安全验收。

## Render Web Service

Render 连接此分支后选择 **Python Web Service**；Root Directory `backend`，Build Command `pip install -r requirements-stage3.txt`，Start Command `python -m app.jobs.run_muse_proxy`，Health Check Path `/healthz`，Region Oregon（如可选），Instance Free。Render 文档 [Web Services](https://render.com/docs/web-services) 要求在 `0.0.0.0` 绑定 `$PORT`；入口改为读取 PORT 并校验端口。公网 TLS 由 Render onrender.com ingress 终止，容器**不持 TLS 私钥**，服务不暴露通用 DB、PostgREST 或 Storage API。

**关键上线前置：** Render Free Web Service 会有平台代理到容器的 HTTP 对端；不能设 `forwarded_allow_ips='*'` 或将任何客户端 `X-Forwarded-Proto` 当作 TLS 证明。当前实现关闭 Uvicorn 自动代理头，用 `MUSE_TRUSTED_PROXY_CIDRS` 显式配置**经平台实际验证的容器连接对端 /32 或 /128 IP**；只在该 peer 且唯一 `X-Forwarded-Proto: https`、Host 等于实际 `RENDER_EXTERNAL_HOSTNAME` 时接受内部 HTTP 业务请求。没有可核验对端来源或无法证明 Render 清洗/覆盖客户端 X-Forwarded-Proto 时，**保持代理未启用，不要提交密钥或让 Web Service 接流量**。本地测试不能证明 Render 网关真的清洗头。部署后要从受控平台观测/安全测试核准 ingress 对端，禁止以广泛内网 CIDR 代替；源地址变化导致业务拒绝时先检查平台，不要改成 `*`。`/healthz` 是无配置的公开 liveness `{ "status": "ok" }`，不查 DB 且只放过自身路径。Render Free 休眠后需在实际 URL 冷启动、再次请求并观察响应与隔离状态，**尚未验证**。

## Secret Files 和变量（仅名称，不含真实值）

| 变量 | 来源/约束 |
| --- | --- |
| `SUPABASE_URL` | `https://jtkhpekamdwmodekufov.supabase.co`，Render 模式精确 Dev URL。 |
| `MUSE_AUTH_PUBLISHABLE_KEY` | Dev 项目公开 publishable key，不是 service-role。 |
| `MUSE_PROXY_DATABASE_DSN` | Render Secret Environment：从 Dashboard → Connect → **Shared Pooler Session Mode** 原样取得 Host，端口 `5432`，数据库 `postgres`，用户名 `muse_analysis_dev_login.jtkhpekamdwmodekufov`，`sslmode=verify-full sslrootcert=/etc/secrets/prod-ca-2021.crt`，密码只由用户安全配置。不能用直连 IPv6 host/Transaction Pooler 6543/postgres/superuser/service_role。 |
| `MUSE_PROXY_DB_CA_PATH` | `/etc/secrets/prod-ca-2021.crt`，由 Render Secret Files 上传可信 CA；**必须确认该 CA 与 Session Pooler 实际证书链/主机名匹配**，不可假定本机直连项目 CA 一定适用。 |
| `MUSE_TICKET_SECRET_B64` | 代理独占随机 ≥32 字节 ticket HMAC secret，Render Secret Environment。 |
| `MUSE_DEVICE_KEYS_JSON` | 设备 ID→独立随机 ≥32 字节 base64 HMAC key 的 JSON，Render Secret Environment；Muse VM 只拿自身 key。 |
| `MUSE_AUTH_ALLOWED_ORIGINS` | 精确 HTTPS PWA Origin，不能含路径/账号/查询/通配符。 |
| `MUSE_DISABLED_DEVICES` | 可选静态应急禁用名单；数据库 `analysis_device_controls` 提供动态立即禁用。 |
| `MUSE_TRUSTED_PROXY_CIDRS` | 平台实际证明的 ingress peer IP /32、/128，非公开客户端 IP/XFF；未配置或宽泛网段 fail closed。 |
| `RENDER_EXTERNAL_HOSTNAME` | Render 实际分配的 `*.onrender.com` host；平台提供，须核对实际请求。 |
| `PORT` | Render 平台端口，缺省 10000，仅 1–65535。 |

不提交 `.env`、`.crt`、数据库密码、HMAC key、私钥、带密钥的 render.yaml。Git 已忽略 `*.crt`；测试机原有 CA 文件仍需在正式部署前从仓库工作区移到受保护位置。用户应通过 Render Secret Files 上传 CA、通过 Secret Environment 设置其余私密值。客户端 `VITE_MUSE_AUTH_API_URL` 经代码校验只能是该服务公开 `https://<服务>.onrender.com` Origin（无自定义端口/路径/密钥）；无值时默认禁用授权。Muse VM 只能 HTTPS 出站访问代理，不持 JWT/DB DSN/ticket，绝不开放公网入站。

## 专用角色和真实池化验收

此前测试用临时 LOGIN 已清理；运维在 **Development** 按审批建立长期 `muse_analysis_dev_login LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS`，仅 `GRANT muse_analysis_proxy TO muse_analysis_dev_login WITH INHERIT FALSE, SET TRUE, ADMIN FALSE`，密码独立轮换。保留 `muse_analysis_proxy NOLOGIN`。**不要将长期密码放在 SQL 命令行、仓库或聊天。** 用户需从 Dashboard 提供非秘密 Session Pooler Host，且通过可信渠道准备匹配 pooler 的 CA；本地直连 `db.<ref>.supabase.co` 证据不适用于 IPv4 池化连接。

真实 Render Secret 配置后，在受控 Render Shell/Job 中运行 `python -m app.jobs.verify_render_pooler_dev`：两次实际 pooler verify-full 客户端连接，检查 `pg_stat_ssl`、`session_user`、INHERIT/SET/ADMIN 成员选项，`SET LOCAL ROLE` 和真实业务/Storage 表 SELECT 权限拒绝；**两次连接不能证明复用同一池后端的角色无泄漏**，还需实际池化环境专门检查角色切换后回滚/新事务的 `current_user` 与并发隔离；脚本不打印 DSN/密码。失败应停止上线，不改用 `sslmode=require`、关闭 SSL 校验或换成管理员账号。Supabase [连接指南](https://supabase.com/docs/guides/database/connecting-to-postgres) 区分 IPv4 Session Pooler 与 IPv6 direct；[SSL 指南](https://supabase.com/docs/guides/platform/ssl-enforcement) 要求 verify-full 检查 CA/主机名。

## 验收与回滚

部署前依次核对代码回归/构建、Secret Manager、Dev 数据库 gate 默认禁用、Render ingress 对端与清洗行为；Render URL 首次 HTTPS 访问 `/healthz` 返回固定 JSON，再对伪造 X-Forwarded-Proto、错误 Host、CORS、超限请求、休眠后恢复做**真实外网测试**，无凭据不要开放设备任务。密钥缺失或证书/数据库不可用时应启动失败，HTTP `/healthz` 不等于 DB ready。只有完成真实池化 TLS/角色、真实 Render 入口、设备授权验收才启用设备；任一项失败先将 Dev DB `muse-vm-dev` 禁用并回滚 Render 服务/轮换相关密钥。本轮不创建生产服务、不推送 main、不改已应用历史 migration、不执行 `db reset`。
