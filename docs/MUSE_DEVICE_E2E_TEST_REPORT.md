# Muse 授权代理阶段 3.2 Development 联调报告

> 范围：仅合成用户、合成照片、Development Supabase 项目 `jtkhpekamdwmodekufov`。**真实 Muse VM 远程联调尚待用户在设备上执行脚本并回传脱敏结果；当前没有独立公网 HTTPS ingress，绝不将本机设备模拟冒充 Muse 真机。** 执行日期：2026-12-14（Asia/Shanghai）；本机真 TLS/真 PostgreSQL 证据与真实 Muse VM 验收分开记录；阶段 3.1 已应用历史迁移 `202612140001`/`002` 保持不变，没有 db reset/生产操作/真实模型/照片传输。

## 基线与代码

- `main`/`origin/main` 仍为阶段 2 冻结提交 `fe22c35`，标签 `v0.2.0-meal-management` 未改。原阶段 3.1 未提交代码保留；新增阶段 3.2 设备 gate Migration `202612140003_muse_device_gate.sql`（**仅 Development** 已应用）、代理动态停用检查、只回布尔值的 device access 路由、Dev 测试脚本和部署文档。未提交/推送阶段 3.1/3.2 源码。
- `backend/app/jobs/run_muse_proxy.py` 是独立代理入口，依赖 `backend/requirements-stage3.txt`；本机 TLS 证书生成工具仅在 `backend/requirements-stage32-test.txt`。`frontend/.env.example` 增可选独立 HTTPS origin，`frontend/src/vite-env.d.ts` 补公开密钥/代理 URL 类型；默认无 URL 仍不可联网授权。
- 已确认 Supabase 托管 PostgreSQL 17.12，Development `muse_analysis_proxy` 为 NOLOGIN/NOINHERIT；设备控制表默认 `muse-vm-dev` 禁用、函数仅 proxy EXECUTE，authenticated 无权调用。Dev 项目证书来自用户提供的项目 CA 文件，并通过 `.gitignore` 的 `*.crt` 防误提交；**请部署时将 CA 放工作区外的受保护路径**，不要将数据库密码或 HMAC key 与证书放在同一公开目录。

## 真实数据库连接与角色权限

- Dev 主机 `db.jtkhpekamdwmodekufov.supabase.co:5432` IPv6 网络可达；`sslmode=verify-full` 用系统 CA 曾因签发者未受信任而**拒绝连接**，没有降级 TLS。使用用户从 Dashboard 下载的 CA 路径后，无效合成登录被数据库拒绝，证明 CA/主机名验证通过且 TCP+TLS 到达目标。
- `python -m app.jobs.verify_proxy_login_dev` 使用短期随机专用 LOGIN，在真实 Dev PostgreSQL `sslmode=verify-full` 会话验证 `pg_stat_ssl.ssl=true`，`pg_auth_members` 中 `inherit_option=false,set_option=true,admin_option=false`；登录身份不能继承代理 claim EXECUTE，也不能 SELECT `meal_records`/`analysis_grants`/`health_samples`/`storage.objects`；**仅** `SET LOCAL ROLE muse_analysis_proxy` 后可调用代理 RPC，且实际 `SELECT` 上述四表逐项返回权限拒绝；代理每连接还检查 public/auth/storage/vault 敏感表及列的有效 ACL/所有权、额外代理函数直接授权与额外角色成员资格，发现越权即拒绝。临时 LOGIN 结束撤销成员、CONNECT 并 DROP；没有用 postgres、superuser 或 service_role 作为代理登录。
- 真实负向权限测试：仅对一次性测试 LOGIN 故意授予 `analysis_grants` 直接 SELECT，`PostgresJobStore` 随即拒绝该错误配置；测试 finally 撤销授权并 DROP 临时角色（exit 0）。实时 Dev ACL 审计：`muse_analysis_proxy.rolcanlogin=false`、代理 claim 函数 EXECUTE=true，而 authenticated/service_role EXECUTE=false；代理对 `meal_records`/`analysis_grants` 的 SELECT=false。部署时需另行经 Secret Manager 运维 provision 持续 Dev LOGIN/DSN；当前测试 LOGIN 已清理，工作树/对话没有任何密码或原始票据。

## 真实 HTTPS/合成设备请求

`python -u -m app.jobs.verify_proxy_https_dev`：用临时 CA 验证的独立 localhost HTTPS listener、实际 Dev Supabase 两个普通合成用户 JWT、短期专用 LOGIN 和真实 PostgreSQL SET LOCAL ROLE 执行 HTTPX 协议级测试。首次并发阶段因 async 路由同步阻塞/30 秒超时触发 ReadTimeout，已将阻塞设备调用移入线程池并延长测试超时；修复后扩展领取窗口、租约与总授权期限，并以最终加强版角色/ACL/清理检查全套复跑 **exit 0**。首次失败如实保留，不冒称第一次通过。

| 本机真实 HTTPS + Dev DB 场景 | 最近一次已完成复跑 |
| --- | --- |
| 普通用户 A 自己合成餐食授权、B 对 A 餐食签发/查询拒绝 | 通过（HTTP 201/403/404） |
| 默认禁用、错签名拒绝、签名轮询、同一 nonce 二次重放 | 通过（403/200/403） |
| 三个并发设备 HTTPS claim 原子单领取 | 通过（1×200、2×403） |
| 领取后访问、用户 JWT 撤销、后续访问与合成候选提交拒绝 | 通过（200→revoked→403/403） |
| 领取窗口到期拒领并对本人显示 expired | 通过（403、expired） |
| 人工调整仅合成任务租约/总授权期限后拒绝访问与提交 | 通过（租约 403/403；总期限 403/403） |
| DB operator 禁用设备后不重启，下次签名请求/新授权/旧任务提交 | 通过（403/403/403） |
| 关闭本机 HTTPS listener、清理合成照片/餐食/Auth 用户、禁用设备、DROP 临时 LOGIN | 最终复跑 exit 0；后续独立 Dev SQL 确认 disabled=true、合成 Auth 用户/餐食/临时 LOGIN 数量均为 0 |

超时测试使用仅合成任务的 Dev DBA 时间戳推进，没有改历史 migration 或触碰真人数据；**这些请求由本机 HTTPX 发出，不等于真实浏览器 PWA 点击或真实 Muse VM 出站。** 本机 TLS 证书仅临时生成、由测试客户端显式信任，不是公网受信 ingress。

## 回归与泄漏检查

- `python -m pytest -q -p no:cacheprovider`：24 passed（另有第三方 Starlette/httpx 弃用警告），设备禁用、签名、重放、并发、拒绝跳转均覆盖。`npm test`：19 passed、2 skipped；`npm run build` 成功（阶段 3.2 前端环境类型变更之后）。
- 临时 LOGIN 密码通过 Supabase CLI **stdin** 而非进程命令行发送；无密钥、JWT、票据或照片出现在代码/报告/CLI 输出。临时 CA 测试文件自动删除；项目 CA `.crt` 已 Git 忽略，正式部署应转移到工作区外。

## 尚未验收的真实设备及部署门槛

用户选择自行在 Muse VM 运行 `python -m app.jobs.muse_device_synthetic_client` 并回传脱敏状态；2026-12-14 再次确认独立 Development HTTPS ingress **仍未就绪**。由于 Dev 代理没有独立公网上游 TLS 域名和 Secret Manager 实际配置，此脚本尚不能从 Muse VM 触达本机 listener；**真实设备签名/轮询/并发/撤销/过期、Muse VM 无公网入站的运行时验证均未完成**。本机测试只证明同协议客户端经真实 HTTPS 和真实数据库可行，不证明公网 TLS ingress、浏览器 PWA 点击或 Muse VM 本体已运行。

部署前需：可信独立域名/证书、TLS ingress→loopback 代理、Dev 专用 LOGIN 和 CA 的 Secret Manager、Muse VM 设备密钥分发及出站 allowlist、PWA 的 `VITE_MUSE_AUTH_API_URL` 配置、日志脱敏/WAF限速、用户在设备实际执行两组场景并给出不含凭证的状态报告。仅收到真机报告后更新本文件相应证据，才可声称阶段3.2完整通过；不得由 Mock/本机请求推断已完成真实设备验收。
