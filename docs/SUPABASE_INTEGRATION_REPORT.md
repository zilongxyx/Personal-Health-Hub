# Supabase Development 联调报告（阶段 1.5）

执行日期：2026-12-12，Asia/Shanghai。目标：`jtkhpekamdwmodekufov`（West US / Oregon）。仅使用合成测试数据；未进行 `db reset`、DROP、真实小米授权或 Muse VM 部署。下述结果区分数据库实际验证、SDK 验证与尚未完成的真实设备／图形界面验收。

## 配置和 Git 安全

- `scripts/check_integration_readiness.py` 返回 0，前后端 URL 均匹配目标项目、前端使用 `VITE_SUPABASE_PUBLISHABLE_KEY`、后端从 `backend/.env` 读取 `SUPABASE_SECRET_KEY`，两种 key 不同，前端 demo 模式关闭。检查只输出布尔状态，未打印密钥。
- 初始检查时两个本地文件缺失，后按用户要求从已清空凭证字段的模板复制，再由用户在本机填入配置。此前模板中曾出现已填写的值，已清空；如果该值曾是有效 Secret Key，仍应确认已经轮换。
- 根 `.gitignore` 忽略 `.env`/`.env.*`、`backend/.env` 和 `supabase/.temp/`，前端 `.gitignore` 忽略 `.env.local`。当前项目**不是 Git 仓库**，没有可检查的暂存区，也没有执行提交。
- 前端生产 bundle 仅包含 Supabase SDK 内部用于识别 key 类型的 `sb_secret_` 字面前缀（后接字符长度为 0）；未发现实际 Secret Key 字符串。浏览器仅配置 publishable key；真实服务端密钥未放入前端源码。

## Migration 与云端状态

1. 静态检查 `202612110001_initial_schema.sql`：8 表均为 UUID 主键、`user_id` 外键 `auth.users(id)`；`meal_items` 的 `(meal_id,user_id)` 复合外键；健康／睡眠／运动用户级幂等唯一约束；报告用户+日期+周期唯一约束；相应索引与 CHECK。8 表全部开启 RLS；anon 无表权限；authenticated 对健康、睡眠、运动、报告、同步日志只读，对本人餐食/饮水可读写。私有 `meal-photos` bucket 按用户 UUID 首层路径授权。
2. Supabase CLI **3.6.0**：用户在本地终端完成登录和 project link；目标 ref 经本地 marker 核对。迁移前官方 SDK 真正 GET 八表均返回 `404/PGRST205`；`HEAD 204` 会造成误判，不能单独用作表存在性依据。
3. 执行 `supabase db push --remote --dry-run` 只计划初始迁移；随后 `db push --remote --yes` 成功应用。CLI 的 migration list 确认初始版本本地/远端均存在。应用后匿名 GET 八表均 `401/42501`；服务端 Secret Key 最初读取健康表为 `403/42501`，说明项目的新表没有自动向 service_role 授予表级权限。
4. 新建**增量迁移** `202612120001_service_role_table_grants.sql`，仅向 service_role 授予八表 SELECT/INSERT/UPDATE/DELETE；dry-run 只计划此迁移，push 成功。此权限不代替 RLS；service_role 仍绕过 RLS，务必只在可信后台使用。此后服务端对八张表分别执行 `GET select=id&limit=0`，全部返回 **HTTP 200**，确认实际可访问。无旧表删除、重建或数据清理。

## 真实双用户权限和读写测试

执行 `python -m app.jobs.verify_cloud_integration`，用 Admin API 创建两位 `example.invalid` 合成用户（不打印密码），分别通过 publishable key 获取**普通用户 JWT**，以下 RLS/Storage 验证均使用该 JWT，不使用 service_role 绕过权限。首个成功 run tag：`cb86a4508101`（用户 A UUID `0f2c44ef-85ca-4c88-b523-ba0efd404bf5`，用户 B UUID `e4f6c7a7-2457-4495-a2e4-ae3192f47ec0`）。为了增加真实 Vue 组件登录/退出测试又运行一次，第二个成功 run tag：`3100d1132935`（用户 A UUID `2fb5a173-2511-448e-a3b1-a744dcd8ef91`，用户 B UUID `d12aeded-338b-4672-86dd-edade0c0aa6b`）。

| 检查 | 结果 |
| --- | --- |
| Python 服务端为 A/B 各写入一条 `integration_mock` 步数记录并读回 | 通过；值分别为 100、200，设备来源 `unknown` |
| 相同 `(user_id,idempotency_key)` 再次写入 | 通过；被忽略，无额外记录 |
| A/B 普通 JWT 分别查询自己的健康样本、查询对方样本 | 通过；本人各 1 条、对方 0 条 |
| A/B 普通 JWT 修改只读健康样本 | 通过；均被拒绝 |
| A/B 各自创建合成餐食，B 建立餐食明细 | 通过 |
| A 读取、修改、删除 B 的 `meal_items` | 通过；均不能操作 |
| A 将自己 `meal_items` 挂到 B 的 `meal_records` | 通过；复合外键拒绝 |
| B 上传/读取私有 `meal-photos` 合成文本对象，A 跨用户读取 | 通过；B 可读，A 被拒绝 |
| 官方 `@supabase/supabase-js` 使用两个合成账号依次登录、读取本人样本、退出并切换用户 | 通过；登出后 session 为 null |
| Vue `App.vue` 在 jsdom 中使用真实 Supabase，提交 A/B 登录表单、显示对应 100/200 步概览、退出并切换用户 | 通过；`App.cloud.test.ts` 1 项云端 UI 组件集成测试（4.39s） |

第一次试跑曾创建另一对合成 Auth 用户（UUID `8f8ffe24-27a8-4d19-b679-f3406d4da2e1`、`d94c7192-81c5-4c40-a51b-f9a3e014696d`），随后在服务端写入前因缺少 service_role 表级授权停止；它们未写入健康数据。测试账号、成功轮次合成数据和对象目前保留供审计，未清理。

## Python 与前端本地验证

- `backend`: `python -m pytest -q`：**9 passed**，覆盖 Pydantic 模型、模拟去重、HTTPX 错误、迁移静态约束与 env 加载；真实云端验证另见上表。
- `frontend`: 首次配置真实 `.env.local` 后，原 demo 单元测试出现 **3 failed**（隐式依赖无配置 demo 模式）。已修正 `MODE=test` 让本地单测独立于真实配置；增加云端 Vue 组件测试后，首次 build 又因测试文件缺少 Node `process` 类型而失败，已修正。最终 `npm test`：**3 passed，1 skipped**（云端用例在默认单测中有意跳过）；`npm run build`：TypeScript 与 PWA 构建通过。云端单独执行 `vitest run src/App.cloud.test.ts --mode integration`：**1 passed**，Vue 登录 A/B、读取本人样本、退出及切换用户均通过。
- 真实登录、登出、切换已通过官方 Supabase JS Auth SDK 和 Vue 组件 jsdom 测试；**尚未在实体手机浏览器中手工点击页面或验证真机 PWA 安装行为**，不把组件测试写成真机验收。

## 仍未验证／后续

- 未以数据库管理员直接查询 `pg_policy`/`information_schema` 全部 DDL 元数据；已用 migration 版本、八表服务端访问和普通 JWT 的实测行为验证核心策略。Storage 的匿名根目录 `list` 曾返回无错误，但不代表能读取私有对象；真正跨用户对象读取已验证拒绝。
- 未测各表每一种边界 CHECK、SQL 时间范围/聚合、真实饮食 AI 流程、小米云连接、Muse 定时执行、全量移动端页面和真实设备。用户可以在本机浏览器手工使用自己的测试账号走 Vue 登录/退出流程，不能使用本次随机密码（未持久保存）。
- 此阶段只针对 Development；生产项目未迁移。之后所有 schema 修改都应新增迁移，不应重跑初始建表 SQL 或执行 `db reset`。
