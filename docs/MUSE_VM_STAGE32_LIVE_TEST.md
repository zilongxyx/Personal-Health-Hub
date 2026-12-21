# 阶段 3.2 Render Development → Muse VM 合成联调操作卡

> 当前 live commit：`7575dd6d73278edeed2e663273dc35fc317067e0`（用户报告），设备保持禁用；本文件与后述新脚本目前只在本地，**不得拿当前 live 版本直接启用设备**。使用专门测试账号、专门的**纯合成**餐食及合成 PNG；不上传真实健康数据或照片，不使用 Service Role Key，VM 绝不持用户 JWT、DB DSN、Ticket secret。旧的数据库静态权限检查无需重做。Render Free 休眠可能触发重启，必须先修复当前 live 入口“设备启用后拒绝重启”的问题。

## 已观察与未验证

- 用户提供：Render Live `7575dd6...`，业务 Start、Uvicorn 端口 10000、`/healthz` OK。以此入口且 `MUSE_TRANSPORT_MODE=edge_tls_only` 为前提，进程开始监听前已实测 libpq 的 `verify-full` 客户端→Pooler TLS/CA/hostname、PG 版本≥16、专用 `session_user`、`SET LOCAL ROLE` 的代理函数 EXECUTE/分析表 SELECT 拒绝、`ROLLBACK` 后身份复原、另一条连接的 LOGIN 成员关系与表/列/已知代理函数 ACL、当时所有配置设备的 gate **返回禁用**。真实 PASS 日志尚未由用户提供；`/healthz` 本身始终只是常量 liveness，后续断线不反馈。
- 本机安全外网检查：`/healthz` 200；用户无 Bearer 401；错误 Origin 403；无效用户 JWT 403；设备无 HMAC 403；伪造 HMAC 403；错误 Host 返回 404（**Render 边缘层**可能先拒绝，不能据此认定应用 Host 守卫已被触发）。这些负测不证明有效 JWT/有效 HMAC、动态 gate、持久 nonce、数据库实际任务消费、候选写入/撤销或 PWA 能工作。

## 修复关口：先继续保持设备禁用

当前部署的 [run_muse_proxy.py](../backend/app/jobs/run_muse_proxy.py)一旦 DB gate 启用，Render Free 冷启动或重新部署会失败。新的**本地待审核改动**增加仅 Development 的 `MUSE_DEV_DEVICE_TEST_MODE=allow_enabled` 显式运维选择；默认行为仍拒绝启用设备。上线此改动之前**绝不启用** gate。新改动还补充 [无凭据外网负测](../backend/app/jobs/verify_render_proxy_public.py)、[VM 合成客户端](../backend/app/jobs/muse_device_synthetic_client.py)的 `disabled-check` / `result-submit`、[本机测试用户客户端](../backend/app/jobs/muse_owner_synthetic_client.py)及测试。任何推送/Render 变更另待授权。

经批准把新代码推送 feature 分支后，Auto-Deploy 保持 Off；**DB gate 仍 disabled 时**在 Render 设置 `MUSE_DEV_DEVICE_TEST_MODE=allow_enabled`，若配置 `MUSE_DISABLED_DEVICES=muse-vm-dev` 则移除该静态禁用项，核对其他敏感配置不变，再执行受控部署。发布成功、启动探针 PASS 后仍不启用 DB gate。先让 VM 持与 Render 中 `MUSE_DEVICE_KEYS_JSON.muse-vm-dev` 一致的 **base64 独立设备密钥**，只限 VM 私密 Secret Manager，绝不发聊天或写 Git；由 VM 仅 HTTPS 出站连接精确代理 URL，不开放入站。VM 时间需同步（签名允差 ±60 秒）。

### VM 端只需一次准备（Ubuntu，待新代码可获取且经审批后）

从获批 feature commit 获取项目源码；VM 侧此脚本仅用 Python 标准库，不必安装数据库客户端或 `backend/requirements-stage3.txt` 的服务端依赖。在 `backend/` 目录运行命令。不要把密钥直接放 shell 命令行、`.bash_history`、仓库文件或 Docker 镜像。优先由现有 VM Secret Manager 注入；若仅为一次性私密交互，可在**不录屏的独立终端**使用下列隐藏输入（该进程/同用户仍可见环境，结束立即 `unset`）：

```bash
export MUSE_PROXY_URL='https://personal-health-hub-muse-proxy-dev.onrender.com'
export MUSE_DEVICE_ID='muse-vm-dev'
read -r -s -p 'Device HMAC key (base64): ' MUSE_DEVICE_HMAC_KEY_B64; printf '\n'
export MUSE_DEVICE_HMAC_KEY_B64
python -m app.jobs.muse_device_synthetic_client disabled-check
# 完成测试后：unset MUSE_DEVICE_HMAC_KEY_B64 MUSE_PROXY_URL MUSE_DEVICE_ID
```

`disabled-check` 必须为 403，但它不能区分数据库 gate 与静态禁用；**禁止**在取得通过结果之前擅自开启设备。VM 请求包括设备 ID、Unix 秒时间戳、随机 nonce、HTTP 方法、绝对路径、SHA-256 body hash 的 HMAC-SHA256；不传 JWT、票据、照片或数据库凭据。所有响应只输出测试状态。

### 单次受控 gate 开启、合成任务、立即回收

- 前置：新入口已 Live 并见启动探针 PASS；如曾配置 `MUSE_DISABLED_DEVICES` 已清除；VM 的 `disabled-check` 已通过；用单独 Development 测试用户在 PWA 录入**合成餐食及合成图片**并记录其 UUID（数据库 RPC 需要有效的 `storage.objects` meal-photo 快照，**没有照片无法申请授权**）。当前 PWA 不需接入 Muse 入口，使用下方本机 owner 客户端。用户密码和 Dev publishable key 仅在本机隐藏输入、JWT 仅驻留本机内存；VM 不可持有它们。
- 只有用户批准开启设备后，在 **Development SQL Editor** 执行一次最小 gate 变更（不是静态权限重复审查，不改 Migration）：

```sql
update public.analysis_device_controls
set disabled_at=null, changed_at=pg_catalog.clock_timestamp()
where device_id='muse-vm-dev' and disabled_at is not null
returning device_id, disabled_at is null as enabled;
```

- 先运行 VM `python -m app.jobs.muse_device_synthetic_client result-submit --timeout-seconds 180` 开始轮询；在本机 `backend/` 运行 `python -m app.jobs.muse_owner_synthetic_client result-submit --meal-id <合成餐食 UUID>`，本地输入 `SYNTHETIC` 和测试账号信息，按照提示按 Enter 发授权。VM 验证 HMAC 负例、轮询、四并发**恰一次成功**领取、access 校验、只提交内置的 `synthetic oats` 候选、二次提交必须 403；owner 验证只能看到未确认合成候选。2 分钟领取窗口内操作，若失败先停、不要盲目重复下发。
- 撤销场景：VM 运行 `python -m app.jobs.muse_device_synthetic_client revoke-disable --timeout-seconds 180`，本机运行 `python -m app.jobs.muse_owner_synthetic_client revoke-disable --meal-id <合成餐食 UUID>`；owner 在任务被领取后撤销，VM 应观察 access 403。候选提交完成的 `result_ready` 不可撤销，撤销场景须是**另一次**新授权。必要时独立测试 expiry 场景，同样需要新的合成授权；不能与撤销测试复用已消费任务。
- **无论成功失败，优先立即重新禁用 gate**，在 Development SQL Editor 执行一次：

```sql
update public.analysis_device_controls
set disabled_at=pg_catalog.clock_timestamp(), changed_at=pg_catalog.clock_timestamp()
where device_id='muse-vm-dev' and disabled_at is null
returning device_id, disabled_at is not null as disabled;
```

VM `revoke-disable` 观察到随后 poll 403；再运行 `disabled-check`。如果受控部署无法完成、测试账号/合成餐食无法准备、任何未预期 2xx、候选出现在真实餐食、或机密泄露：停止测试、保持禁用并回滚安全配置；不要降级 TLS，不配置 Service Role Key。只回传 HTTP 状态、PASS/FAILED 和脱敏部署 SHA；**不回传** JWT、设备密钥、图片、SQL verifier、DSN。

## PWA 后置关口

仅在上述真正正向受控验收、DB gate 重新禁用、日志/合成数据复核完成之后，另行审批将 PWA 构建配置 `VITE_MUSE_AUTH_API_URL=https://personal-health-hub-muse-proxy-dev.onrender.com` 并重新构建/部署 PWA。前端现有 [museAnalysis.ts](../frontend/src/services/museAnalysis.ts)无值时保持联网授权禁用；PWA 接入不等于允许设备常态开启或用真实数据。用户确认候选/模型照片读取不在本阶段脚本中实现，不能宣称全链路 AI/营养写入已经完成。
