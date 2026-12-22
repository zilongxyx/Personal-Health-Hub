# Muse 原生连接器设备 API Key：本地实现与受控联调（未部署）

> 文档编写时 Render Live commit 是 `b434209d49185bf921da7f531741fbf250b6cac2`（HMAC-only）。下述 API Key 适配可被受控提交到 feature 分支，但**不会因此自动部署 Render**；未创建真实 Muse 连接器、未启用 Development 设备 gate。不使用真实数据、Service Role Key、数据库密码或用户 JWT，旧 Migration 均未修改。通过本地合成测试不等于 Muse 平台实测完成。

## 已核实的平台约束与选定协议

Muse 确认 HTTPS 连接器支持 `custom_header:X-Muse-Device-Key`、精确 Host 绑定、动态 GET/POST 路径与 JSON、普通动态 Header、状态码/JSON 响应。`/opt/muse/skills/custom-connector-setup/bin/dynamic_credentials.py` 提供 `add_surrogate_to_request(request, credential_name, *, entry_name='access_token', allowed_hosts=...)`（**原地**修改同一个 urllib Request）和 `read_json_response(response)`。Python 本身不持有 API Key 明文；平台原生连接器注入。**本地无法访问真实 Muse VM helper，使用同签名的合成替身做了离线验证；首次真实授权/定时无人值守能力仍需后续实测。**

- 设备路由只接受其一：现有四个 `X-Device-*` HMAC 头；或 `X-Muse-Device-Key` + `X-Device-Id` + Unix 秒 `X-Device-Timestamp` + 22–128 字符新 `X-Device-Nonce`。**缺失、错误、重复头、两种设备凭据混合或设备路由出现用户 Authorization 头，直接 403，不会回退。**PWA 用户接口保持精确 Origin + Supabase 用户 Bearer JWT；携带设备 Key/签名时拒绝，不以 Key 替代 JWT。设备 API Key 不获得 DB 登录、用户身份、照片 URL、原始 Ticket 或任何用户令牌。
- Render Secret `MUSE_DEVICE_API_KEYS_JSON` **只含摘要**；配置一旦存在但为空/不合规，启动失败。仅 Render Development `edge_tls_only` 接受此配置。每个 Key 必须属于既有 HMAC 设备 ID；保留 `MUSE_DEVICE_KEYS_JSON` 不变。启动的 Pooler TLS/LOGIN/角色/ACL/gate 检查、实时 DB gate、持久 nonce、短期授权票据、原子领取/单次提交、撤销/RLS/审计仍经过原实现。设备 gate 继续默认禁用。`MUSE_DEV_DEVICE_TEST_MODE=allow_enabled` 是既有短时联调的显式选择，不改变请求级数据库 ACL/gate 检查。
- Render JSON 结构（**占位符不是可直接部署值**，时间为严格 UTC 秒精度 `...Z`）：

```json
[{"key_id":"dev-rotation-1","device_id":"muse-vm-dev","sha256":"<64 lowercase hex characters of SHA-256(secret)>","not_before":"<YYYY-MM-DDTHH:MM:SSZ>","expires_at":"<YYYY-MM-DDTHH:MM:SSZ>","revoked":false}]
```

最多 16 个元数据记录；Key ID 和摘要均不可重复，`expires_at` 必须晚于 `not_before`。Key 由**独立密码管理器**产生至少 32 字节均匀随机值，建议 48 字节 base64url（64 字符，`A-Za-z0-9_-`）；不要复用 HMAC/JWT/Ticket/DB 密钥。明文只在 Muse 连接器 Secret UI 保存，不写 Render、Git、聊天、命令参数或日志。Render 接收其 SHA-256 十六进制摘要；可在操作人本机**私密终端**运行下方示例，输入时不回显、只打印摘要：

```python
from getpass import getpass
from hashlib import sha256
import re
key = getpass('Paste NEW independent device API Key (hidden): ')
if not re.fullmatch(r'[A-Za-z0-9_-]{43,128}', key):
    raise SystemExit('key must be randomly generated base64url with >=32 bytes entropy')
print(sha256(key.encode('ascii')).hexdigest())
```

> 上述语法检查不能证明随机性；由密码管理器保证。若希望**一次性本地生成**，可在**独占、无录屏的私密终端**执行下列命令：它不会把 Key 放在命令参数、仓库或文件中，但会把 Key **仅一次显示在该终端**，请立刻录入 Muse Secret UI/私密密码管理器，绝不回传聊天或日志；只把摘要和 JSON 填进 Render。它默认设置 7 天 UTC 有效期，执行时务必保持 gate 禁用。
>
> ```bash
> python -c "import secrets,hashlib,json,datetime; k=secrets.token_urlsafe(48); now=datetime.datetime.now(datetime.timezone.utc); stamp=lambda t:t.strftime('%Y-%m-%dT%H:%M:%SZ'); d=hashlib.sha256(k.encode('ascii')).hexdigest(); print('MUSE_SECRET_ONLY=',k); print('RENDER_SHA256_ONLY=',d); print('RENDER_JSON_ONLY=',json.dumps([{'key_id':'muse-vm-dev-k1','device_id':'muse-vm-dev','sha256':d,'not_before':stamp(now-datetime.timedelta(minutes=1)),'expires_at':stamp(now+datetime.timedelta(days=7)),'revoked':False}],separators=(',',':')))"
> ```
>
> 真正配置时始终保持数据库 gate 禁用：取得另行部署批准后，在 Render 仅保存摘要配置（选 **Save only**，注意环境保存可能触发平台部署，先核实），再受控手动部署获批 commit；新入口 Live 后才创建 Muse 原生连接器。

## Muse 侧原生配置与**获准部署后**的合成命令

1. Host 仅 `personal-health-hub-muse-proxy-dev.onrender.com`（平台绑定 HTTPS 域）；Connector Name `custom.personal-health-hub`；Placement `custom_header:X-Muse-Device-Key`；`entry_name` 使用 helper 默认 `access_token`。在 Muse 的 Secret UI 输入独立 Key；不得把它交给 Python、聊天或命令行。Device ID `muse-vm-dev`；禁止跨域重定向、入站端口及对其他目标复用该连接器。
2. 将经审查的项目 commit 放在 VM 的隔离目录；仅在其 `backend/` 目录运行。新的 [Muse 原生传输适配器](../backend/app/jobs/muse_device_connector_client.py)在固定绝对路径加载 helper，在每个同一个 urllib Request 上原地注入，再由同一个 Request 出站；Host/四个设备路径白名单、系统 CA TLS 主机名校验、无重定向。不打印 Key/Header/替身值/响应正文。**先用无凭据 `GET /healthz` 唤醒 Render Free，确认 `{"status":"ok"}` 后才生成设备时间戳与 nonce；长运行进程每隔至多 10 分钟重新预热。**预热和设备请求各自最多等待 75 秒；传输异常仅幂等 GET 最多额外重试 1 次，并生成**新 nonce**；`claim` 与 `result` POST 不重试，遇超时必须由操作人核验状态，不要盲目重发。若设备 HTTP 403 返回时本地时间戳已使用至少 45 秒，视为**时间戳可能过期的不确定结果**并中止，不得称作 gate 验证通过；服务端 ±60 秒校验不变。
3. **设备 gate 保持禁用时先运行**：

```bash
python3 -m app.jobs.muse_device_connector_client disabled-check
```

预期输出 `OBSERVED: device HTTP 403; gate NOT proven`。无效 Key、禁用 gate、平台/服务端时钟偏差等都可能产生 403，**不能仅凭 403 判定 gate 已禁用或 Key/摘要匹配**；需要独立查看 Development DB gate 状态，正向调用 200 才验证 Key 匹配。绝不在当前 HMAC-only Live 上运行此命令并当作 API Key 成功证据。
4. 仅在用户明确批准短时开启 gate、准备纯合成测试用户/餐食/Storage 假图、本机用户客户端，并安排紧急关闭 gate 后，才运行：

```bash
python3 -m app.jobs.muse_device_connector_client result-submit --timeout-seconds 180
# 第二份独立合成授权，验证撤销与最终关闭：
python3 -m app.jobs.muse_device_connector_client revoke-disable --timeout-seconds 180
```

预期缺少 Key 403；有效 Key 轮询 200；并发领取仅一个 200；access 200；合成候选第一次结果 200、第二次 403；第二次新授权在 owner 撤销后 access 403，关 gate 后轮询 403；持久 nonce 重复 403。没有真实健康图片/模型调用；PWA 仍不接入 Muse，直到独立验收。按[既有受控 gate 操作卡](MUSE_VM_STAGE32_LIVE_TEST.md)做两次最小 SQL gate 开/关，不修改 Migration。

## 轮换、撤销及不能替代 HMAC 的风险

- 短时轮换：先 gate 禁用，Render 摘要 JSON 暂存 old/new 两条各自 Key ID 与有效期，受控部署；Muse 安全连接器切至新 Key 并测试，再把旧条目标为 `revoked:true` 或删除、受控重新部署。到期由服务端每请求实时比较 UTC；过期/未生效/撤销均 403。**静态摘要变更不是瞬时吊销**：进程/Render 滚动部署的短窗口内旧 Key 可能继续可用。若泄露，首先禁用数据库 gate，之后才轮换配置并重新部署，核验旧 Key 拒绝后另行审批重开。
- 静态 API Key 不是 HMAC 请求签名。它**不绑定方法、路径或 body**；攻击者若窃取 Key，可以构造**新的 nonce**伪造请求。nonce 只能阻止**同一个 nonce 的重复使用**，不能阻止泄露 Key 后伪造，也不能声称达到 HMAC 的请求完整性。TLS、精确 Host、最小路径、有限有效期、全局/设备限流、独立用户授权与 gate 可减轻，无法消除风险。两个模式仍可分别独立使用，但**同一失败请求绝无自动降级**。

## 本地测试报告与验收边界

- 本地结果：`cd backend && python -m pytest tests -q` → **100 passed, 1 warning**（现有 Starlette/httpx deprecation warning）；`git diff --check` 通过。测试覆盖正确/缺失/错误/过期/未生效/撤销 Key、设备绑定、禁用 gate/DB 断线、nonce 重复及并发、HMAC 混用/重复头/无降级、用户 JWT 与跨用户、原子领取/重复结果、owner 撤销、Header 摘要配置拒绝明文、原有 HMAC/JWT/Render 回归，以及 mock 原生 helper 对同一个 Request 注入、域名/路径/无重定向与 GET/POST 重试边界。仅用合成用户/Key/数据，不访问真实 Render 或 Muse。
- 真正的 Muse 连接器 Secret UI、平台 helper 版本、无人值守调用、Render 冷启动、与 Supabase/数据库的受控正向联调**尚未实测**；仍需用户批准受控部署与短时 gate 测试，不能提前宣称全链路通过。
