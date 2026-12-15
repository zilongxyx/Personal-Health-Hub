# Muse 饮食授权基础设施：阶段 3.1 实现

> **范围：** Development 数据库中的授权/队列/审计及独立 HTTPS 代理代码、PWA 单独授权入口。没有部署代理、配置 Muse VM、传输餐食照片、连接真实模型或上线生产；未经授权服务实际部署，PWA 默认不可发起分析。

## 冻结基线

阶段 2 的 20 个文件单独提交为 `fe22c35`，`v0.2.0-meal-management` 标签指向该提交；`main` 和标签已一起推送。旧迁移 `202612110001`、`202612120001` 未更改，阶段 2 三份迁移 `202612130001`～`003` 已入 Git。阶段 3 的实现发生在标签之后，不属于该版本。

## 信任边界与协议

- PWA 在已有餐食照片详情中单独点击“明确授权分析此餐一次”。只有非 demo、登录用户、单独配置 `VITE_MUSE_AUTH_API_URL` 为不同于 Supabase 的 HTTPS 域名才可发起；未部署时显式禁用。PWA 将普通 Supabase access JWT 仅随 POST/GET/DELETE 授权代理请求发送，不写入 Muse 对话、任务记录或额外浏览器存储。代理用 `/auth/v1/user` 验证 token，并用原用户 JWT 调用 user-only RPC，由数据库重新确认餐食和照片归属。
- 代理为每次授权生成随机 grant UUID，计算 `ticket = HMAC-SHA256(代理独占密钥, phh-meal-v1|grant_uuid|device_id|analyze_existing_meal)`；DB 仅存 `SHA256(ticket)`。签发 RPC 返回非秘密 `job_id`；只有受限代理 DB 角色用 ticket 激活后任务才进入设备轮询队列。直接用户 JWT 签发的任务不会被 Muse 轮询或领取；同一用户同时未到期授权最多三份，数据库事务锁控制并发。票据原值不返回 PWA/Muse。
- Muse VM 仅以独立的设备 HMAC 密钥向代理发起 **HTTPS 出站** 请求。签名覆盖版本、设备 ID、时间戳、nonce、HTTP 方法、准确路径、原始请求体 SHA-256；代理校验设备允许列表/禁用状态、±60 秒时间窗口、签名后，将 nonce 写入 DB 唯一索引防跨实例/重启重放。普通对话只接触可公开的任务编号/状态，不持用户 JWT、长期 refresh token、Service Role Key、代理数据库登录或 ticket。
- 设备先 `GET /v1/device/jobs/next`，再 `POST /v1/device/jobs/{job_id}/claim`；代理用仅限该设备的 grant UUID 重算 ticket，在数据库事务内独占 `issued → claimed`，生成不可重用 execute ID。签发后 2 分钟内才可领取，总有效期 7 分钟，领取租约最多 5 分钟；撤销、照片删除/替换、餐食行 revision 变化或过期均阻止领取、访问检查与结果提交，不自动重复领取。
- 设备提交严格白名单候选 `foods`（1～20 个扁平食物估计）及 `summary`；代理 Pydantic 与 DB 分别校验，SQL 仅写 `analysis_jobs.candidate` 和追加审计，不写 `meal_records`/`meal_items`、不改变 confirmed。PWA 显示“待确认”，用户若需要采纳，仍需自己手动在正常餐食编辑界面核对输入；本阶段未实现自动候选确认或自动写入。

## 数据库与权限

新增的 `supabase/migrations/202612140001_muse_meal_authorization.sql` 已在 **Development** 项目 `jtkhpekamdwmodekufov` 应用；另有独立增量 `supabase/migrations/202612140002_muse_job_display_expiry.sql` 将已失效/餐食变更的任务状态安全地显示为 expired/failed（不改历史 001、不放松实际领取检查）。001 创建 `analysis_grants`、`analysis_jobs`、`analysis_audit`、`analysis_device_nonces` 和 `NOLOGIN muse_analysis_proxy`，只开放 authenticated 用户签发/本人撤销/本人查询 RPC；激活、轮询、lookup、nonce、领取、访问复核、候选提交只开放 proxy 角色。新表 RLS 开启、无直连策略/表 DML；Service Role、authenticated 都不能执行设备领取 RPC。迁移给餐食行增加单调 revision、绑定 Storage 对象 id/version/eTag/updated_at，去除已有照片同路径覆盖的 `meal_photo_update` 策略（不影响新增路径的 insert-only 上传）。餐食和照片在关键操作中加锁、锁后重新判断 TTL。

`NOLOGIN` 角色**不能**供 PostgREST/Muse 使用。正式部署代理时需运维在独立环境中创建专用 PostgreSQL LOGIN，以最小 `CONNECT` 权限和 PG16+ `GRANT muse_analysis_proxy TO dedicated_login WITH INHERIT FALSE, SET TRUE` 授权，严格检查实际成员图；登录凭证只在代理 Secret Manager，DSN 强制 `sslmode=verify-full` 并校验数据库证书/主机名；Supabase Auth URL 也强制 HTTPS，代理每次连接 `SET LOCAL ROLE muse_analysis_proxy`，严禁使用 postgres/superuser/service-role 登录。**目前没有配置这个 LOGIN/DSN，也没有启动 HTTPS 服务；实际端到端代理数据库连接尚不可用。**

## 代码与配置

- `backend/app/services/muse_authorization.py`：ticket 衍生、HMAC 设备签名验证、候选校验和用户身份验证。
- `backend/app/services/muse_store.py`：只允许固定参数化 SQL、独立代理角色连接及用户 JWT 的 Supabase RPC；签发后激活失败时尽力撤销（未激活任务不能被领取）。
- `backend/app/api/muse_auth_api.py`：FastAPI 独立代理端点，Origin/CORS 允许列表、HTTPS 检查、签名验证和无敏感回包；设备端点不接受用户 JWT 作为设备身份。
- `backend/app/jobs/run_muse_proxy.py`：仅为独立部署时使用的入口，默认未运行，监听 localhost、依赖受信 HTTPS ingress。需环境变量 `SUPABASE_URL`、`MUSE_AUTH_PUBLISHABLE_KEY`、`MUSE_PROXY_DATABASE_DSN`、`MUSE_TICKET_SECRET_B64`、`MUSE_DEVICE_KEYS_JSON`（设备 ID 到 base64 独立密钥映射）、`MUSE_AUTH_ALLOWED_ORIGINS`；可用 `MUSE_DISABLED_DEVICES` 禁用设备。密钥长度至少 32 字节，必须由各环境的 Secret Manager 提供，**绝不写入仓库、PWA、Muse 聊天或模型调用参数**。依赖单独列于 `backend/requirements-stage3.txt`，不污染阶段 2 标签。
- `frontend/src/services/museAnalysis.ts`、`frontend/src/components/MuseConsentPanel.vue` 与 `frontend/src/views/MealsView.vue`：用户登录后餐食详情处单独授权/撤销/查询与候选预览，默认配置缺失或 demo 不可用，不发送签名 URL 给 Muse。

## 未覆盖边界与上线门槛

1. **本阶段不做模型/照片传输。** 尚无只允许单张图片的受限流式数据代理、每次网络操作前后 DB 复核、实际模型调用或候选自动写回；不能把现有照片短时签名 URL 当作可撤销访问令牌。设备领取目前只回传 job/execute/action，不返回图片、用户 JWT、票据或数据库凭证。
2. DB 无法证明一次 HTTP 请求来自用户实际点击 UI：持有有效用户 JWT 者可绕过 PWA 直调用户 RPC 创建**未激活**授权；也可直接调用代理用户 POST 接口触发有效激活，不能把按钮点击作为密码学认证。同用户三份上限降低滥用，不等于 HTTP WAF/账号限频。Origin/CORS 控制浏览器来源，不是持有 bearer 的服务器客户端的身份认证；对更严格的人在场同意需后续近期重新认证/通行密钥挑战，另需独立限速和异常告警。
3. 验签/nonce 在 HTTPS 代理，数据库 RPC 不识别设备 HMAC；只能给隔离代理角色最小权限、部署时核查角色成员；密钥泄漏、代理自身攻陷、DB 管理员仍是高价值风险。candidate 的自由文本和正则不能数学上证明绝无编码秘密；生产启用模型前需进一步脱敏/DLP、限制日志及数据留存。
4. 日志必须关闭 SQL 参数、HTTP 请求体、Authorization 和错误上下文的敏感输出；配置 TLS、固定可信反向代理来源、外部频率限制、请求体尺寸限制、设备密钥轮换/禁用、nonce 过期清理、审计留存和告警。撤销不能追回已经向设备/模型披露的数据。此次没有生产部署或真实模型调用。
