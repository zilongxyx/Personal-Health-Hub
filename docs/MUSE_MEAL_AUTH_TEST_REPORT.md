# 阶段 2 冻结与阶段 3.1 Muse 授权测试报告

> 环境：Supabase **Development** 项目 `jtkhpekamdwmodekufov`；合成双用户与 1×1 PNG，未调用真实 AI/真实健康数据/生产环境。2026-12-13（Asia/Shanghai）。

## 阶段 2 冻结验收

冻结前 Git 状态：暂存区空，**恰好 20 个**待提交文件；已跟踪修改 4 个、未跟踪 16 个。逐一暂存这 20 个，`git diff --cached --check` 无异常，单独提交 `fe22c35`，经用户明确批准后原子推送 `main` 和带注释的 `v0.2.0-meal-management`。远端 `main`/标签剥离后的目标均为 `fe22c35`。阶段 3 新文件没有进入阶段 2 提交/标签。

**冻结清单（原待提交、现已纳入 Git）**：

1. `README.md`
2. `backend/requirements.txt`
3. `frontend/README.md`
4. `frontend/src/views/DashboardView.vue`
5. `backend/app/jobs/verify_meal_cloud.py`
6. `backend/app/schemas/meal.py`
7. `backend/app/services/meal_service.py`
8. `backend/tests/test_meal_service.py`
9. `docs/MEAL_MODULE_DESIGN.md`
10. `docs/MEAL_MODULE_TEST_REPORT.md`
11. `docs/MEAL_SECURITY_HARDENING_REPORT.md`
12. `docs/MUSE_MEAL_AUTH_DESIGN.md`
13. `frontend/src/services/meals.cloud.test.ts`
14. `frontend/src/services/meals.smoke.test.ts`
15. `frontend/src/services/meals.test.ts`
16. `frontend/src/services/meals.ts`
17. `frontend/src/views/MealsView.vue`
18. `supabase/migrations/202612130001_meal_atomic_operations.sql`
19. `supabase/migrations/202612130002_meal_owner_error.sql`
20. `supabase/migrations/202612130003_meal_security_hardening.sql`

`git diff HEAD` 确认两份已应用历史迁移 `202612110001_initial_schema.sql` 和 `202612120001_service_role_table_grants.sql` 无修改。`.gitignore` 跟踪且未改；`backend/.env`、`frontend/.env.local`、`supabase/.temp` 被忽略，已跟踪敏感配置文件名模式仅命中三份 `.env.example` 示例。未读取/输出任何真实密钥。冻结审计实跑后端 **15 passed**、前端 **11 passed、2 skipped**、PWA 生产构建成功。此轮只读冻结审计没有复跑云端用例，阶段 3 验证时已新跑下述 Dev 合成云端测试。

## 阶段 3.1 静态和本地测试

- `backend/tests/test_muse_authorization.py`：合成 A/B 用户越权、明确授权、设备独立 HMAC（方法/路径/体/nonce/时钟）、错误签名、错误设备、nonce 重放、四线程竞争只一次领取、撤销/过期禁止结果、候选不修改正式餐食、Supabase/数据库明文连接拒绝与超大请求体拒绝。后端回归：**22 passed**（其中阶段 3 新增 7 测试；FastAPI TestClient 的第三方弃用警告 1 条，无失败）。
- 前端 `npm test`：**19 passed、2 skipped**（阶段 3 服务/组件新增 8 测试）；验证 HTTPS 独立 origin、demo/未配置禁用、用户 access token 只发往固定代理 API、无重定向/cookie、显式按钮、候选文本转义、旧餐食请求丢弃、撤销和零自动餐食写入。`npm run build`（Vue typecheck + Vite/PWA）通过。
- 默认浏览器构建不含真实 Service Role Key、设备 HMAC Key 或 ticket。`backend/requirements-stage3.txt` 与 Stage 3 新文件未纳入 Stage 2 标签。

## Development 数据库迁移与合成双用户验证

- 两次 `npx supabase db push --remote --dry-run` 分别仅列出 `202612140001_muse_meal_authorization.sql` 和后续独立修正 `202612140002_muse_job_display_expiry.sql`；均按顺序应用成功。迁移历史包含阶段 2 三份及阶段 3 两份新版本，旧迁移未改；**仅 Development，不是生产部署**。
- 目录检查：`muse_analysis_proxy` `rolcanlogin=false`、`rolinherit=false`；`authenticated` 和 `service_role` 对 `claim_meal_analysis_job` 无 EXECUTE，代理角色有；四张新表已启用 RLS，没有向浏览器/设备开放直连 DML。
- 运行 `python -m app.jobs.verify_muse_auth_cloud`：创建两个 `example.invalid` 合成账号、两张 1×1 PNG、各自餐食，使用本人普通用户 JWT + publishable key 签发。全部检查 PASS：A 不能签发/读取 B 餐食授权，B 不能撤销/查看 A；用户 JWT 即使附 ticket 也不能直接领取；未激活记录不入设备队列；受信 SQL 代理激活后设备 lookup 仅按指定 device_id；持久 nonce 第二次拒绝；错误设备领取拒绝，同 job 第二次领取拒绝；撤销后访问复核和结果提交拒绝；任意 `photo_url` 字段被候选白名单拒绝；B 合法候选只能提交一次且 A 不可读取；正式 confirmed 餐食未受候选影响；同路径覆盖照片被 Storage 拒绝；用户编辑餐食使旧 grant 的单调 revision 失配并转 failed。对本次合成任务在 Dev 数据库中模拟领取窗/租约到期，确认展示状态变为 expired 且领取/后续访问被拒绝。脚本尝试清理测试餐食和照片，**仅**生成合成数据，未 reset DB，未打印真实凭证/票据/照片路径。

## 尚未完成及限制

1. **独立 HTTPS 代理未部署**：尚未运维创建 `muse_analysis_proxy` 的独立专用 LOGIN/Secret Manager DSN，也没有配置 TLS ingress 或 Muse VM 出站设备密钥。因此云端 SQL 激活/领取由受信测试管理员执行，尚不能声称真实独立设备通过代理完成完整链路。设备签名的 HTTP 路由目前用隔离的内存 mock 测试；正式 DB LOGIN + HMAC + TLS 端到端验收必须在部署前补做。
2. PWA 组件已接入餐食详情，但默认无 `VITE_MUSE_AUTH_API_URL` 故不可联网授权。照片读取/字节流转发、实际 AI、用户候选确认状态机、限速/WAF、日志脱敏/审计保留策略、设备密钥轮换与登录角色隔离部署仍待下一阶段；没有真实模型输出，不能声称分析功能已上线。
3. 过期由 SQL 代码复核、本地 mock 及云端**模拟修改合成任务时间戳**覆盖，云端脚本未真的等待 2/7 分钟或并发开两个独立数据库会话；云端跨事务并发/真实过期、断线重试、Storage 后台特权写入须再测。SQL candidate 自由文本正则无法证明恶意设备不会编码任意秘密，生产前需进一步内容脱敏；照片签名 URL 原有 bearer 风险仍受阶段 2 安全报告约束。
4. 浏览器 Origin 防 CSRF 并不证明“真人点击”，持有本人有效 JWT 可直接生成**未激活**授权；SQL 对每用户同时有效签发限 3，设备队列只接受代理凭 ticket 激活的授权。正常 PWA 流程须独立点击才发起授权，但持有有效 JWT 者也能直接调用代理 POST，不具备密码学意义上的“本人亲手点击”证明；更高保障需后续近期重新认证/通行密钥确认及限速告警。

**结论：** 阶段 2 冻结/标签/推送已完成。阶段 3.1 的数据库和独立代理/PWA 代码及合成双用户安全检查达到开发验收条件；代理真实部署、设备在线端到端和模型处理均未发生，等待用户审阅本报告后再安排下一步。
