# 阶段 2 饮食模块测试报告

执行日期：2026-12-13（Asia/Shanghai）。本阶段仅在 Supabase **Development** 项目 `jtkhpekamdwmodekufov` 以 `example.invalid` 合成账号和 1×1 合成 PNG 验证；没有真实个人健康数据、真实餐食照片、小米账号或 Muse 定时任务。

## 数据库变更

- 未修改已应用的阶段 0/1/1.5 迁移，未运行 `db reset`、DROP 或清空现有记录。
- 新增 `202612130001_meal_atomic_operations.sql`：为现有两张餐食表追加请求幂等字段和每项估算标记；撤销普通用户直接修改餐食表的权限，只允许经过身份绑定的原子 `create_meal`、`update_meal`、`delete_meal` RPC 写入。dry-run 只计划新迁移，远端 push 成功。
- 首次真实越权更新测试发现 `update_meal` 对非本人 UUID 的原始错误码映射为 HTTP 500（虽然未更改他人数据）。以第二份**增量迁移** `202612130002_meal_owner_error.sql` 将其改为授权拒绝 HTTP 403；未重写已执行迁移。两份迁移均通过 CLI 远端版本检查。
- 安全边界：`SECURITY DEFINER` 函数显式验证 `auth.uid()` 和 authenticated 角色、固定空 search_path；Service Role 不用于 RLS 权限测试。创建/编辑采用单个数据库 RPC 原子事务，失败时无半条主表残留。Storage 仍为私有 bucket。

## 模拟测试与前端构建

| 命令 | 结果 | 覆盖 |
| --- | --- | --- |
| `backend`: `python -m pytest -q` | **15 passed** | 模型字段/时区/负数、模拟早餐午餐多食物、修改重量与营养、每日总量、删除、双用户隔离、同请求幂等、HTTPX RPC 合同、私有照片路径和链接时效，以及原有阶段测试 |
| `frontend`: `npm test` | **11 passed，2 skipped** | demo 餐食、双用户 mock/RPC、列表时间范围、图片权限与错误处理；跳过项为需实际 JWT 的云端用例和原阶段云端登录用例 |
| `frontend`: `npm run build` | **通过** | Vue/TypeScript 构建、PWA manifest 与 service worker |

前端日期边界及显示统一以默认 `Asia/Shanghai` 计算，不随测试机或浏览器时区漂移。构建仅使用前端公开 publishable key，不向客户端写入 Secret Key。

## 实际 Supabase 双用户 JWT 测试

执行 `backend`: `python -m app.jobs.verify_meal_cloud`。首次完整成功轮次标识：`a83f7297062b`，测试用户 A UUID `3dcde507-4a86-4429-9ad3-e416eb5fd67d`，B UUID `a1ef19d7-b833-4e6c-88d2-56e2e3ee9a1f`。加入直接主表写入权限测试后最终复测轮次：`38c95c085d29`，用户 A UUID `88fa17ae-4059-479d-b275-12f427b2341d`，B UUID `3166895c-f499-4516-be2e-5a82463732a3`。用户密码和 JWT 只存在运行内存，没有写入报告、日志或仓库。

| 验证项 | 真实结果 |
| --- | --- |
| A 创建早餐和午餐、每餐两种合成食物 | 通过；早餐 170 kcal、午餐 270 kcal，餐次及明细均可查询 |
| 相同请求重复创建 | 通过；返回原餐食 `duplicate=true`，未新增主表或明细 |
| 修改早餐重量 50→65 g、热量 100→130 kcal | 通过；该餐更新为 200 kcal，日期总量 440→470 kcal |
| 编辑后重放原创建请求 | 通过；返回冲突而非误返回已修改的餐食 |
| 删除午餐 | 通过；明细级联删除，当日 A 合计降为 200 kcal |
| 同一请求 ID 跨两个用户 | 通过；B 可独立创建，A/B 仅见本人记录 |
| 按 B 的 `meal_id` 查询、A 修改或删除 B 的餐食/明细 | 通过；读取 0 条、修改 HTTP 403、删除 false；B 原值保持 370 kcal |
| 直接写入主表或食物明细试图绕过原子 RPC | 通过；authenticated 均被拒绝 |
| 两项中第二项营养为负的数据库 RPC | 通过；完整事务回滚，主表未残留 |
| B 上传合成私有图片并获取 30 秒签名链接；A 申请链接/下载 B 图片 | 通过；B 可操作，A 均被拒绝 |
| B 删除餐食和对应私有图片 | 通过；图片随后不能读取 |
| 前端官方 Supabase JS SDK 使用 A 的普通 JWT 查询餐食及明细 | **1 passed**：`vitest run src/services/meals.smoke.test.ts --mode integration`，两张表返回行均属于 A |

第一次真实测试在越权更新断言处停止，创建了另外两名合成用户及 A/B 合成餐食但未接触个人数据；第二次完整测试也保留了未删除的合成早餐记录。测试失败时未删除原有数据库或健康记录。成功轮次仅删除**本次脚本明确创建并用于删除验证**的午餐、B 的餐食与其合成照片，保留合成早餐和用户用于审计。

## 限制与待验收项

- 签名照片 URL 是短时 bearer 链接：只有本人 JWT 可以生成，但拿到链接的人在过期前也能访问。不可在日志、聊天或公开站点转发。
- PostgreSQL 和 Storage 不能跨服务原子提交；照片删除失败会提示并记录本人路径以供重试，提交响应不确定时保留上传照片、提示核对，避免删除已成功保存记录引用的图片。孤儿照片长期清理需要后续后台审计策略。
- 去重键保证记录**存在期间**的重复创建抑制；主动删除后可重新使用同一键。复杂隔离级别/网络重试断线时序、真机 PWA 图片体验、实际 Muse 上传和 AI 食物识别仍未测试。
- 本阶段未接入真实小米账号、未创建 Muse 正式定时任务、未部署生产环境。完成后停在此阶段等待验收。
