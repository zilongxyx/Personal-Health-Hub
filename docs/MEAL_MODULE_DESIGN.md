# 阶段 2 饮食管理模块设计

## 模块边界

- `backend/app/schemas/meal.py` 定义与 AI 模型无关的 `MealInput` / `MealItemInput` 结构化 JSON；Pydantic 校验餐次、时区、食物数量、重量、营养、估算标记及置信度。未来 Muse、其他 AI 或手动录入均应先向用户展示候选并确认，再通过相同接口写入。**本阶段不实现 Muse 对话或照片识别**。
- `backend/app/services/meal_service.py` 提供 JWT 绑定的 `MealService`（创建、查询/筛选、更新、删除、逐日合计）、`MealPhotoService` 和纯内存 `MockMealService`。服务接收普通用户 JWT + publishable key，不接受 service-role key；PostgREST RPC 以 `auth.uid()` 认定真正身份，不能信任请求体的 `user_id`。
- `frontend/src/services/meals.ts` 及 `frontend/src/views/MealsView.vue` 提供手动录入、编辑、删除、多食物、餐次筛选、按日读取、七日热量趋势和照片上传／限时访问。前端额外 `.eq('user_id', userId)` 是查询优化，**不是**授权边界；Supabase Auth JWT + RLS/RPC 是授权边界。

## 数据结构与数据库原子性

沿用已存在的 `meal_records` / `meal_items`，不修改旧迁移。增量迁移 `202612130001_meal_atomic_operations.sql` 为主表增加 `client_request_id`（用户范围内唯一）、`request_hash`；为食物明细增加 `estimated` 布尔值，并添加备注与非空白食物名约束。营养字段按每件食物保存，单餐 `total_calories`、`total_protein`、`total_carbs`、`total_fat` 由数据库函数从明细 `SUM` 重新计算。

- `create_meal(p_payload jsonb)`：每餐 1–50 项；用 `(auth.uid(),client_request_id)` 唯一索引抑制同时重复创建，相同内容返回现有餐食及 `duplicate=true`，不同内容冲突。创建主表、插入明细、汇总 totals 均在**同一个 PostgREST 请求／数据库事务**中，任一项无效则整体回滚。
- `update_meal(p_meal_id uuid,p_payload jsonb)`：先锁定本人的主表记录，完整替换明细并重算 totals，保证并发更新串行。更新后旧创建请求的哈希被清空，旧请求重放返回冲突，不会误把已修改记录当作原创建结果。
- `delete_meal(p_meal_id uuid)`：仅删除 `auth.uid()` 的记录，外键级联删除明细；其他用户 ID 返回 false，不泄露明细。用户 JWT 对餐食及明细表的直接 INSERT/UPDATE/DELETE 已撤销，客户端写入只能通过 RPC。函数是 `SECURITY DEFINER`，固定空 `search_path`，显式检查 `auth.uid()` 与 authenticated 角色，默认执行权撤销后仅授予 authenticated；后台 service-role 仍需另行约束可信用户映射，不能把此函数作为任意提权入口。
- 每日合计根据用户日期范围（默认 `Asia/Shanghai`）读取本人的餐食后求和。数据库仍以 UTC `timestamptz` 存时点。`client_request_id` 的去重作用范围是**记录存在期间**；主动删除记录后同一请求 ID 可作为新记录再次提交，不承诺跨删除永久 tombstone。PostgREST 默认 READ COMMITTED 下处理并发冲突；更强隔离级别不在本轮验证范围。

`p_payload` 示例（仅模拟数据）：

```json
{"meal_type":"breakfast","eaten_at":"2026-12-13T08:00:00+08:00","client_request_id":"unique-client-id","analysis_status":"confirmed","estimated":true,"items":[{"food_name":"示例食物","estimated_weight_g":50,"calories":100,"protein":4,"carbs":16,"fat":2,"estimated":true,"confidence":0.7}]}
```

## 照片与失败恢复

私有 `meal-photos` bucket 保持 private，路径是 `<user_uuid>/<random_uuid>.<ext>`。上传、签发限时 URL（后端最多 60 秒／前端 60 秒）及删除都使用普通 JWT，客户端/服务端拒绝他人 UUID 路径；Storage RLS 还会独立验证。签名链接**仅在签发时检查权限**，链接本身是短时 bearer 凭据，持有者可在有效期内访问，不能记录到日志或公开分享。

Storage 与 PostgreSQL 不能跨服务形成原子事务：删除时先删数据库餐食，再删私有对象；若后者失败，用户收到“已删除，照片清理待处理”，前端以本人命名空间 localStorage 暂存路径供重试。修改照片时先提交记录，再清理旧图；提交响应不确定时保留新图，避免删掉可能已被成功提交引用的对象。清理队列存储的是路径而非真实图片或凭证，仍应视作敏感元数据并限制浏览器使用。

## 尚未实现

真实 Muse 照片识别与人工确认对话、医学分析、真实穿戴设备和定时任务均不属于阶段 2。历史趋势目前为近七日热量；多指标图表和跨设备照片孤儿后台审计可后续扩展。任何新增字段必须新增迁移，不修改已应用文件。
