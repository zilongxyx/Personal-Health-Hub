# Render Free Development 适配测试报告

执行目标：`feature/muse-proxy-render-dev` 的代码/文档适配，不部署生产、不真实传输照片、不接 AI、不执行 db reset。阶段3.1/3.2已应用迁移 001、002、003 未被修改；阶段2 main/tag 不改。**未创建 Render Web Service；没有实际 onrender.com URL/Session Pooler Host/长期 Dev LOGIN 凭据。**

## 已执行与结果

| 测试 | 结果 | 证据范围 |
| --- | --- | --- |
| 后端原有回归与 Render 入口新增测试 | `python -m pytest -q -p no:cacheprovider`：32 passed（第三方弃用 warning 1） | 本地合成 TestClient；非 Render 服务 |
| 前端回归与生产 PWA 构建 | `npm test`：19 passed/2 skipped；`npm run build`：通过 | 本地构建；非 Render/PWA 实际公网安装 |
| PORT/0.0.0.0/无容器 TLS | 入口源码 + PORT 单测 | Render 官方要求 `$PORT` 绑定公网服务容器端口 |
| `/healthz` | TestClient HTTP 200，固定 status JSON | 不查询数据库、不返回任何 secret/config |
| 不可信对端伪造 X-Forwarded-Proto | 本地 TestClient 403 | 未验证 Render 边缘实际覆盖/清洗客户端原始头 |
| 可信 peer 单一 HTTPS 头/错误 Host | 本地 TestClient | 需要平台实际 peer /32 或 /128 和真实 onrender.com Host |
| CORS allow/deny | 本地 TestClient | 精确 HTTPS Origins；JWT/HMAC 才是认证 |
| >64KiB 分块 POST/GET / 请求限速 | 本地 TestClient 413/429 | Render Free 单实例应用内计数；共享 ingress peer 可能被未认证流量耗尽，真实边缘防护待验 |
| 缺少必需环境变量/错误 pooler 端口 | 本地 TestClient fail closed | 没有使用真实机密 |
| 本机直连真实 Dev PostgreSQL verify-full + SET LOCAL ROLE | 阶段3.2已通过 | IPv6 direct；**不等于** Session Pooler 真实连接 |
| 真 Session Pooler `5432`/自定义用户名/SSL/ACL | **未验证** | 需要 Dashboard 真 Host、CA、用户安全配置的长期 LOGIN |
| Render HTTPS 入口/客户端假冒头真实测试 | **未验证** | 需要实际 Render URL/运行环境观测 |
| Render 休眠后恢复 | **未验证** | Free 实例需真实空闲、冷启动后实际请求 |
| Muse VM 真实出站 | **未验证** | 只有用户自行在 VM 执行后才能验收 |

此前的本机真 HTTPS/Dev 直连数据库测试见 `MUSE_DEVICE_E2E_TEST_REPORT.md`；只能证明协议与已审核函数路径。部署 Runbook 见 `MUSE_RENDER_DEPLOYMENT.md`，安全阻断项见 `MUSE_RENDER_SECURITY_CHECKLIST.md`。无法取得 Render URL、Pooler Host、真实证书和受控运行环境时不可用 Mock 凑齐结果；用户完成安全配置后运行 `python -m app.jobs.verify_render_pooler_dev`，再实际测试公网 HTTPS、恶意转发头及休眠恢复，更新本报告。
