# 数据库设计（阶段 0／1）

> 本文区分目标设计与已执行迁移。字段、表和约束必须以 `supabase/migrations` 中最终 SQL 为实施依据；尚无迁移时，下列仅是实现要求。

## 身份与数据归属

使用 Supabase Auth 的用户 UUID（`auth.uid()`）标识归属。所有由用户创建的业务数据都必须有不可为空的 `user_id`，外键指向认证用户或受控用户资料，并建立归属与时间索引。默认拒绝匿名访问；任何共享、管理员跨用户访问须另有明确需求与审计设计，不从“服务端持有密钥”自动推导权限。

## 初始迁移：8 张业务表

| 表 | 关键字段／约束 | 普通用户访问 |
| --- | --- | --- |
| `health_samples` | 指标、非负值、`unit`、`measured_at`、`source`、缺省 `device_name='unknown'`；`(user_id,idempotency_key)` 唯一 | 本人只读；后台导入由受控服务端执行 |
| `sleep_records` | 起止时刻、时长、原始阶段；`(user_id,idempotency_key)` 唯一，结束晚于开始 | 本人只读 |
| `workout_records` | 运动类型、起止时刻、时长及可选测量值；`(user_id,idempotency_key)` 唯一 | 本人只读 |
| `meal_records` | 餐别、`eaten_at`、营养汇总、可选私有图片路径、`analysis_status` | 本人读写 |
| `meal_items` | 餐食明细；`(meal_id,user_id)` 复合外键引用所属餐食的 `(id,user_id)` | 本人读写 |
| `water_records` | `recorded_at`、`amount_ml`（1–10000）、饮品类型 | 本人读写 |
| `daily_reports` | 日期、`report_period` 仅 `daily`／`weekly`；`(user_id,report_date,report_period)` 唯一 | 本人只读；自动生成未实现 |
| `sync_runs` | 来源、起止时刻、状态及处理计数 | 本人只读；真实定时同步未实现 |

全部业务表均有 `user_id`，时间点采用 `timestamptz`，应用入库规范为 UTC，展示时区为 `Asia/Shanghai`。`report_date` 是日历日期而非 UTC 瞬时点；按当地日统计时明确上海时区边界。设备未知时用 `unknown`，不要凭空推断品牌；`source` 与 `device_name` 不可混同。餐食状态字段存在不表示照片识别和人工确认流程已实现，候选识别结果不得自动当成已确认摄入。

## Supabase RLS 设计与验证

初始迁移对 8 表执行 `ENABLE ROW LEVEL SECURITY`，未执行 `FORCE ROW LEVEL SECURITY`；Supabase service-role 仍会绕过 RLS，不能把 RLS 当成服务端高权限请求的授权替代。迁移先撤销 anon／authenticated 的原有业务表权限，随后给 authenticated 授予上述 5 张只读表的 SELECT，给餐食与饮水 3 张表授予 SELECT／INSERT／UPDATE／DELETE。只读表只设本人 `SELECT USING ((select auth.uid()) = user_id)`；可写表还设本人 `INSERT WITH CHECK`、`UPDATE USING/WITH CHECK`、`DELETE USING`。私有 `meal-photos` bucket 的对象策略按对象名第一段等于本人 UUID 限制 CRUD；仅 bucket `public=false` 不足以证明完整权限隔离。

迁移应校验 `user_id` 不可空、外键、必要的 CHECK 约束和索引。验证至少覆盖未登录、用户 A 自己的行、用户 B 的行、修改 `user_id` 的越权尝试，以及高权限服务端路径的鉴权逻辑。**编写 SQL 或在本地跑测试不能证明生产 Supabase RLS 已启用**；须在实际目标项目以受限账户实测，且不可在报告中暴露 token 或真实健康数据。

## 凭证及迁移限制

服务端密钥不写进迁移、种子数据或客户端 bundle。迁移执行权与应用运行权分离；没有目标 Supabase 项目访问权时，应标注“待部署／待权限验证”，不可声称已完成云端权限审计。
