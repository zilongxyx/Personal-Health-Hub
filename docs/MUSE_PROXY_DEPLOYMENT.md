# Muse 授权代理 Development 部署准备（阶段 3.2）

> **目前没有独立公网 HTTPS ingress、正式代理实例、Muse VM 访问通道或已托管的长期设备/数据库密钥。** 本文是 Development 运维方案，不代表生产部署。Muse VM 只能主动向代理发出 HTTPS 请求，绝不开放公网入站。阶段 3.1 工作树及已应用的 `202612140001`、`202612140002` 未被覆盖；本阶段仅新增 `202612140003_muse_device_gate.sql`。

## 1. 运行入口、边界与依赖

- 代理入口：`backend/app/jobs/run_muse_proxy.py`，使用 `python -m app.jobs.run_muse_proxy`，Uvicorn 只绑定受保护代理主机的 `127.0.0.1:8765`，禁 access log，仅接受受信本机 ingress 的 forwarded HTTPS 头。依赖：`python -m pip install -r backend/requirements-stage3.txt`（FastAPI、Uvicorn、psycopg[binary]、已有基础依赖）；Development 自签 localhost TLS 测试另用 `backend/requirements-stage32-test.txt` 中 cryptography，**不**将测试证书用于正式 ingress。
- 独立部署位置：Dev 环境中**非 Muse VM** 的受限 VM/容器。其唯一外部监听为 TLS ingress `443`，防火墙禁止外部访问 `8765`、数据库和管理端口。推荐受控域名如 `https://muse-auth-dev.<自有域名>`，由运维签发受信任证书；不能把浏览器指向 Muse VM/本机测试自签证书。PWA 本身也必须经 HTTPS 发布后才能正常使用 PWA Service Worker。没有域名和可达 ingress 时不可宣称“真实 Muse VM 已联调”。
- ingress（例如 nginx）先丢弃/覆盖客户端的 `X-Forwarded-*`，仅将其自身的 `X-Forwarded-Proto: https` 转发至 `127.0.0.1:8765`；设置受信域名、HSTS、严格 TLS、请求体 ≤64 KiB、路径/账户/设备限速及 WAF；禁止 Authorization、HMAC 签名、body、数据库参数、照片路径进入接入/错误/追踪日志。设备路径不开放通用 DB/PostgREST/Storage 转发。代理仅访问 Development Supabase Auth/REST HTTPS 与 PostgreSQL verify-full TLS，禁任意出站 SSRF。
一个待运维审查的最小 nginx 片段（证书、域名、限速/WAF 应由平台正式配置，**当前未部署**）：

```nginx
server {
    listen 443 ssl;
    server_name muse-auth-dev.example.invalid;
    ssl_certificate /run/secrets/proxy-tls-chain.pem;
    ssl_certificate_key /run/secrets/proxy-tls-key.pem;
    client_max_body_size 64k;
    location /v1/ {
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_pass http://127.0.0.1:8765;
    }
    location / { return 404; }
}
```

- 用户入口仅 PWA 本人 Auth JWT，设备入口仅独立 HMAC；票据 HMAC 秘钥和 PostgreSQL LOGIN 只在代理 Secret Manager。Muse VM Secret Manager **只**持其设备 HMAC 密钥及独立代理 HTTPS Origin，不持用户 JWT、refresh token、Service Role Key、票据、PG DSN。普通 Muse 对话只接触任务编号/非敏感状态，不承载凭证/照片/模型请求。阶段 3.2 只使用合成照片在 Supabase 私有 Storage 创建餐食授权，**不把照片字节发至代理或 Muse**，也不接真实 AI。

## 2. 环境变量清单及 Secret Manager

| 变量 | 配置位置/用途 |
| --- | --- |
| `SUPABASE_URL` | 代理受信配置：Development 项目 `https://jtkhpekamdwmodekufov.supabase.co`，构造时强制 HTTPS origin。 |
| `MUSE_AUTH_PUBLISHABLE_KEY` | 代理公共 Supabase publishable key；不是 backend Secret/Service Role Key。 |
| `MUSE_PROXY_DATABASE_DSN` | 仅代理 Secret Manager：专用 `LOGIN`、Dev `db.jtkhpekamdwmodekufov.supabase.co:5432/postgres`、`sslmode=verify-full`、从项目 Dashboard 独立下载/核对的受信 CA (`sslrootcert=<CA绝对路径>`；当前系统 CA 验证不通过，**不得降级**为 require/disable)；不放在 Muse/前端。直连地址需 IPv6；若网络不支持，必须通过官方受信 session pooler 或 IPv4 addon，**不能以 transaction pooler 随意替代 SET LOCAL ROLE 连接语义**。 |
| `MUSE_PROXY_DB_CA_PATH` | 仅本机 Dev 探针环境变量，指向工作区外经 Dashboard 核对的项目 CA 文件；正式代理 DSN 用同一受信 CA 路径。证书是公开信任锚，数据库密码仍独立保管。 |
| `MUSE_TICKET_SECRET_B64` | 代理独占 ≥32 随机字节的 base64；每环境独立，仅服务内存用于 HMAC 重算，轮换需处理在途授权。 |
| `MUSE_DEVICE_KEYS_JSON` | 代理 Secret Manager：设备 ID → 独立 ≥32 字节 base64 HMAC key，例如 Development ID `muse-vm-dev`；不在 Git、PWA、普通对话或日志。 |
| `MUSE_AUTH_ALLOWED_ORIGINS` | 精确的 HTTPS PWA Dev Origin 列表，浏览器跨域仅允许这些；`http://localhost:<端口>` 仅本机 Development 可选。 |
| `MUSE_DISABLED_DEVICES` | 静态应急拒绝列表，修改需重启；**立即生效**的常规停用操作使用 Development DB `analysis_device_controls`，每次设备请求复核。 |
| `VITE_MUSE_AUTH_API_URL` | **仅 PWA 构建**的独立代理 HTTPS origin，当前保持空值，待正式 Dev ingress 可达/证书受信后再启用；不能是 Supabase URL。 |
| `MUSE_PROXY_URL` / `MUSE_DEVICE_ID` / `MUSE_DEVICE_HMAC_KEY_B64` | **仅 Muse VM Secret Manager/测试执行器**；出站设备脚本的受信 HTTPS Origin、`muse-vm-dev`、其自身密钥；无用户身份或数据库凭证。 |

不要创建真实值示例文件；本阶段的临时登录密码/localhost TLS 私钥仅在隔离测试进程内和自动清理的系统临时目录存活，不打印、不提交。Development/Production 分离项目、域名、角色与密钥。Supabase [官方 SSL 指南](https://supabase.com/docs/guides/platform/ssl-enforcement) 指明 `verify-full` 同时验证 CA 与主机名，项目 CA 可从 Dashboard → Database Settings → SSL Configuration 下载；不要以 DB 握手中未经验证的证书自作信任锚。

## 3. 专用 PostgreSQL LOGIN 的最小角色关系

`muse_analysis_proxy` 必须保持 `NOLOGIN`，其角色自身的 `NOINHERIT` **不能**替代成员的非继承设置。仅 Dev 专用登录应获 `CONNECT` 与 `SET` 成员资格，不授业务表、RLS 绕过、超级用户、PostgREST authenticator、service_role 或公共 CREATE。PG17 运维在 Secret Manager 生成高熵密码后执行下列示意 SQL（占位符不得直接执行或记录真实密码）：

```sql
CREATE ROLE muse_analysis_dev_login LOGIN NOINHERIT NOSUPERUSER NOCREATEDB
  NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD '<secret-manager-injection>';
GRANT CONNECT ON DATABASE postgres TO muse_analysis_dev_login;
GRANT muse_analysis_proxy TO muse_analysis_dev_login
  WITH INHERIT FALSE, SET TRUE, ADMIN FALSE;
```

代理每次建立 verify-full 连接先拒绝 `postgres`、superuser、service_role 身份，随后在事务内 `SET LOCAL ROLE muse_analysis_proxy`。`pg_auth_members.inherit_option=false,set_option=true,admin_option=false`；登录默认 `current_user=login`，无代理函数执行权；事务中 `current_user=muse_analysis_proxy`，仅能调用专用受限 SQL RPC，不能直接 SELECT `meal_records`、`analysis_grants` 等业务表。检查额外成员资格、默认 PUBLIC/列级权限、对象所有者和 `pg_stat_ssl.ssl=true`，不能只看角色名或注释。不要全局 REVOKE PUBLIC CONNECT/TEMP 以免影响现有 Supabase 服务。

**用于 Dev 的一次性探针：** `python -m app.jobs.verify_proxy_login_dev` 动态创建 1 小时到期临时 LOGIN、通过真实 `sslmode=verify-full` 连接执行上述有效权限断言，结束即撤销成员并 DROP。正式持续部署需另经运维在 Secret Manager 配置长期 Dev 凭证，不可复用探针临时密码；**绝不使用 postgres/superuser/service_role 作代理登录**。

## 4. 原子领取、动态禁用与运维顺序

`202612140003_muse_device_gate.sql` 新增 RLS 封闭的 `analysis_device_controls`，仅 proxy SQL 函数可检查设备开关。`muse-vm-dev` 默认禁用；在设备/代理密钥、独立 ingress 和审计监控全部准备好后，可信 DBA 执行 `UPDATE public.analysis_device_controls SET disabled_at=NULL,changed_at=clock_timestamp() WHERE device_id='muse-vm-dev'`。应急禁用则将 `disabled_at=clock_timestamp(),changed_at=clock_timestamp()`，随后轮换设备 HMAC 密钥并审查未完任务。代理每请求读取 DB 开关，各受限设备 SQL 动作在同一事务内先取得设备控制行 SHARE 锁，再调用原有 RPC；运维禁用 UPDATE 等待在途操作结束，提交后新操作必须拒绝。**直接持有 proxy DB 登录者可绕过应用 gate 调原有 RPC**，因此数据库凭据必须高度隔离；已外发内容无法撤回。

用户独立点击授权：代理 Auth `/user` 验证 JWT、用户 RPC 核所有权与 Storage 对象版本并签发 SHA256(ticket)，仅代理用 `SET LOCAL ROLE` 激活。Muse 主动签名轮询/领取，timestamp ±60 秒、nonce 持久唯一、一次性 CAS；用户本人 JWT 撤销；设备的 `/executions/{execute_id}/access` 仅返回授权布尔值，不返回照片。领取窗 2 分钟、总期限 7 分钟、领取后最多 5 分钟租约；超时/撤销禁止访问检查和候选提交。无真人点击的密码学证明，持有本人有效 JWT 仍可调用代理 POST；正式部署前需补强最近认证/通行密钥、限速、告警和日志审计。

## 5. 真实 Muse VM 联调操作门槛

用户已选择**自行在 Muse VM 上运行脚本并回传脱敏结果**，当前尚无独立 Dev 公网 HTTPS ingress，故这些步骤**尚不能执行**。准备好域名、可信 TLS 证书和 Secret Manager 后：

1. 验证 Muse VM `443` 出站能验证代理证书；保持 VM 入站公网封闭。Device ID 与 PWA 固定 `muse-vm-dev` 相同。
2. 用两个 `example.invalid` 合成用户及合成照片创建本人餐食。PWA 在 HTTPS 页面明确点击授权，观察仅 job_id/status；不得将 JWT、密钥或照片 URL 复制到设备/对话。
3. 在设备 Secret Manager 注入 `MUSE_PROXY_URL`、`MUSE_DEVICE_ID`、`MUSE_DEVICE_HMAC_KEY_B64`，由用户在 Muse VM 的非对话执行环境运行 `python -m app.jobs.muse_device_synthetic_client revoke-disable --timeout-seconds 180`：设备签名轮询→nonce 重放拒绝→并发领取一次→访问检查成功；终端提示 `WAIT_USER_REVOKE` 后用户在 PWA 撤销，再提示 `WAIT_OPERATOR_DEVICE_DISABLE` 后 DBA 禁用；设备下一请求 403。
4. 重新启用 Dev 设备（仅测试窗口）、重新发合成授权，运行 `python -m app.jobs.muse_device_synthetic_client expiry --timeout-seconds 180`：设备等待真实租约到期（约 5 分钟），随后验证访问及合成候选提交均 403；结束后再次禁用。
5. 只回传脚本的 PASS/FAILED/OBSERVED 状态和非敏感 HTTP 码、证书是否受信、`pg_stat_ssl`/成员断言结果；**403 仅是拒绝事实，不证明原因**，需要同时核对 PWA owner 显示 revoked、运维 DB gate 显示 disabled、到期场景没有提前撤销/停用。不回传任何 Secret Manager 值、Authorization 头、原始票据、JWT、DB 密码、照片或健康数据。没有用户提供脱敏真机报告前，验收报告必须标“真实 Muse VM 未验证”。

无生产部署、无 `db reset`、无历史迁移修改、无真实 AI/照片传输。阶段3.2若 Dev TLS ingress 不具备，停止于部署准备与本机真 TLS/真 PG 验证，不能把本机发出的设备模拟请求冒充 Muse VM。
