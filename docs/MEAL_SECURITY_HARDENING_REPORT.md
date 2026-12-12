# 阶段 2 餐食安全加固审查与测试报告

执行日期：2026-12-13（Asia/Shanghai）。目标项目：Supabase Development `jtkhpekamdwmodekufov`；测试仅使用新建 `example.invalid` 合成用户、模拟食物和 1×1 PNG。没有读取真实个人健康数据，没有执行 `db reset` 或修改任何已应用的旧 Migration。

## 1. 原有保障与已发现的不足

| 检查项 | 审查结论 |
| --- | --- |
| 餐次 | 既有 `meal_records.meal_type NOT NULL CHECK IN ('breakfast','lunch','dinner','snack')` 是**数据库级约束**；直接 JWT RPC 使用 `brunch` 被拒绝。 |
| 单项营养与重量 | 既有 `meal_items` 中 `calories`、`protein`、`carbs`、`fat` 均 `NOT NULL CHECK >=0`；`estimated_weight_g` 可 NULL 但非 NULL 时 `CHECK >=0`；`confidence` 可 NULL 但非 NULL 时 `CHECK BETWEEN 0 AND 1`。主表四项合计也均 `NOT NULL CHECK >=0`。负重量、负营养、越界 confidence 均无法绕过 Pydantic 通过直接 RPC 入库。 |
| 非有限数字 | PostgreSQL `numeric 'NaN'`、`'Infinity'` 可作为 JSON **字符串**由 `jsonb_to_recordset` 转换为 numeric；部分原 `>=0` 检查无法拦截。部署前读取计数：现有单项非有限值 **0**、合计非有限值 **0**。新约束补足这条绕过路径。 |
| 图片路径 | 旧主表 `LIKE user_id::text || '/%'` 保证记录所有者 UUID 前缀，但容许 `uuid/../x`、多层路径和空尾段；Storage 原策略也仅检查第一层。阶段 2 的客户端本来拒绝 `..`，直接 RPC 却可能保存导致页面无法处理的坏数据。部署前扫描现有非空餐食 `image_path` **0** 条。新迁移要求严格单层 `<owner UUID>/<random UUIDv4>.<jpg|jpeg|png|webp|heic>`，并在 create/update RPC **直接针对 `auth.uid()`** 验证；表 CHECK 再针对稳定的行 `user_id` 验证。 |
| 原子写入和身份 | 主记录、食物项和合计仍在同一数据库 RPC/事务中写入，重复请求仍按 `(user_id,client_request_id)` 去重，修改后旧创建请求冲突。JWT `auth.uid()` 必须非空且 role 为 authenticated；修改和删除仍检查拥有者。普通 authenticated 的餐食主表/明细直写权限被撤销。 |
| SECURITY DEFINER | 实际 PostgreSQL catalog 核查三函数 `create_meal`、`update_meal`、`delete_meal` 的所有者均为 **postgres**，均 `SECURITY DEFINER=true`，`proconfig` 均是 **`search_path=""`**；anon EXECUTE=false、authenticated=true、service_role=false。新增迁移还加入事务内 catalog 守卫，防止替换函数时无意扩大 ACL/owner/search_path。 |
| Service Role | 直接以服务端 Secret Key 调用餐食 RPC **被拒绝**，catalog 的 `has_function_privilege('service_role',...,'EXECUTE')` 均为 false。**这不意味着 Service Role 完全不能访问餐食表：**它仍保留历史授予的可信服务端表级 DML/RLS 绕过能力，必须只保存在服务端，不能交给浏览器或 Muse 对话。 |

## 2. 增量修复

新增并已应用 `supabase/migrations/202612130003_meal_security_hardening.sql`，其 Development 远端迁移历史与本地一致；`db push --dry-run` 只列出这一份新迁移，旧 Migration 文件未改动。迁移内容：

1. `meal_records.meal_image_path_canonical`：NULL 或唯一单层 UUIDv4 图片路径；拒绝跨用户前缀、`../`、`//`、反斜杠、多级目录、非图片扩展名及绝对 URL。原主表 owner-prefix CHECK 仍保留。
2. `meal_items.meal_item_finite_nutrition`：为重量、四项营养及可选置信度附加小于 PostgreSQL `Infinity` 的条件，与原非负/区间检查合用以排除 NaN/±Infinity；`meal_records.meal_record_finite_totals` 对四个总计字段做同样防护。所有新增约束在数据库 catalog 中 **convalidated=true**。
3. 仅以 `CREATE OR REPLACE FUNCTION` 修订 `create_meal`、`update_meal`：在写入/更新前，根据当前 `auth.uid()` 对 image_path 进行锚定格式验证；保留现有角色检查、原子事务、主从汇总、用户隔离和幂等逻辑；`delete_meal` 不修改。函数所有者与已授予的执行权限已由实际 catalog 再次验证。
4. Python `MealInput` / `MealPhotoService` 和 Vue 服务端调用前验证与数据库格式对齐，Python 还拒绝非有限营养，形成防御纵深。**这些客户端/Pydantic 检查不能替代 SQL 约束。**

## 3. 恶意请求、隔离与回归验证

真实 Development 的最终完整测试轮次 `9ede7c2c50c9`；合成用户 A `d92b8f7b-ddaf-409d-8558-8bacc60006f8`，B `c05930ff-a46a-4e2e-abc7-4ff1f4c0e2a3`。用户密码/JWT 与服务端密钥未写入文件或测试报告。

- 以 **A 的普通用户 JWT 直接请求 PostgREST RPC**，分别对 create 与 update 提交：B 的 UUID 图片路径、A 的 `../` 穿越路径、多级路径、反斜杠路径、`estimated_weight_g=-1`、`confidence=1.25`、JSON 字符串重量 `"NaN"`、热量 `"Infinity"`、非法餐次 `brunch`。**全部被拒绝**；每个失败的创建请求均无残留主记录，每个失败的更新请求后主表内容、`request_hash` 与食物明细快照均与之前相同。另以 A 的 JWT 提交 **B 实际已上传的合成私有图片路径**，同样被拒绝且无主记录残留。
- Service Role Secret Key 直接调用餐食 RPC 被拒绝；普通 JWT 直接 INSERT 餐食主表或食物明细也被拒绝。A 通过 B 的 meal_id 看不到食物明细，修改 B 餐食返回 HTTP 403，删除返回 false，B 数据不变。
- 正常回归：两食物早餐 170 kcal、午餐 270 kcal；相同请求重试返回同一餐食；编辑重量/热量后日合计 440→470 kcal；旧请求重放冲突；删除午餐后仅剩 200 kcal；B 可独立使用相同请求 ID；B 的私有 PNG 上传、签发 30 秒链接和随餐删除成功，A 无法签发或下载 B 的图片。前端官方 Supabase JS SDK 使用 A 的普通 JWT 真实查询餐食和明细 **1 项通过**。
- 本地回归：`backend` 下 `python -m pytest -q` **15 passed**；`frontend` 下 `npm test` **11 passed、2 skipped**（云端用例默认不持 JWT），`npm run build` **通过**。两个默认跳过的云端用例中，餐食只读 smoke 已在合成 JWT 隔离运行中单独通过。

## 4. 剩余边界与下一阶段

- `storage.objects` 的历史 RLS 仍按用户 UUID 首段控制，允许**本人独立上传**多层对象（例如既有阶段 1.5 合成对象）；本轮未更改 Storage 策略，以免使既有对象失去读取或清理能力。**餐食记录现在不能引用**多层或穿越路径。若未来要求整个 Storage bucket 也只收单层图片，须先盘点旧对象、制定迁移/清理策略并新增单独版本化 Migration；RLS policy 默认 OR，不能只增加一条 permissive policy 假装收紧。
- 正则只验证命名与归属，不证明对象确实存在或图片内容安全；图片 MIME/大小、解码与长期孤儿清理仍需专门治理。签名链接仅签发时校验权限，短时内可作为 bearer 凭据转发，不能视作单次授权。
- Service Role 的表 DML 权限与 `SECURITY DEFINER` 所有者是高价值边界；密钥误泄漏可绕普通用户 RLS，必须持续限制到可信服务端。当前 RPC 禁止 Service Role 调用不能代替最小化后端表权限的后续设计。
- **Muse 饮食分析授权仅形成设计，没有集成、部署、任务票据表、后台代理或真实模型调用。**方案见 `docs/MUSE_MEAL_AUTH_DESIGN.md`。本轮完成后停止，等待验收。
