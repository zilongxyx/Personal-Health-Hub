# API 与数据访问设计（阶段 0／1）

> 本文规定应遵循的 REST 契约和已实现的数据访问层边界。**路由表是目标契约，不表示这些 HTTP 路由已经实现。** 当前 Python 仓库若只实现 `HealthRepository`，不得把仓库方法写成已发布的 HTTP 端点；交付时以代码和测试为准。

## 入口与身份

第一版客户端经 HTTPS 直接调用 Supabase Auth／PostgREST，持有公开 anon/publishable key 和用户 JWT，由数据库 RLS 依 `auth.uid()` 确定用户归属；不另建公网 API。浏览器不得持有 service-role key、小米 token 或 Muse VM 凭证。Muse VM 后台任务发起出站 HTTPS，目标用户 UUID 来自可信服务端配置，不能把具备 RLS 绕过权限的 DAL 直接暴露给任意请求者。若未来引入自有 HTTP API，须先验证 JWT 签名、发行方、受众和有效期，再检查对象权限。

当前 `SupabaseHealthRepository` 通过服务端 service-role 向 PostgREST `health_samples` 写入／读取：`upsert_sample(sample)` 依据 `(user_id,idempotency_key)` 忽略重复，返回表示是否插入；`list_samples(user_id)` 按 `measured_at` 降序，限制最多 100 条。`MockHealthRepository` 用于无云凭证测试；模拟结果不能证明真实 RLS 或网络访问。若新增对外路由，必须先将身份验证与用户归属约束置于服务端入口，不应直接把 `user_id` 参数透传到高权限仓库。

## 可选自有 REST 路由草案（第一版不用；优先 Supabase PostgREST）

| 方法及路径 | 所需权限 | 返回／写入要点 |
| --- | --- | --- |
| `GET /api/health/samples` | 已登录，仅本人 | 可按类型和时间分页，返回数值／单位／UTC 时间及来源；不能返回他人 raw payload。 |
| `GET /api/sleep`、`GET /api/workouts` | 已登录，仅本人 | 时间范围查询，UTC 传输，设备缺失标 `unknown`。 |
| `GET /api/reports`、`GET /api/sync-runs` | 已登录，仅本人 | 报告可按 `daily`／`weekly` 过滤；阶段 1 不自动生成报告，也不执行真实定时同步。 |
| `GET /api/meals`、`POST /api/meals` | 已登录，仅本人 | 写入前明确餐食归属和输入约束；图片上传遵循私有 bucket 路径规则。 |
| `GET /api/water`、`POST /api/water` | 已登录，仅本人 | `amount_ml` 为正且不超过数据库上限，记录时刻使用带时区 ISO 8601。 |

上述路线仅为接口设计，不承诺对应前端交互已经接通；若阶段 1 只完成健康样本 DAL 和 mock 骨架，则其余路由全部标记“未实现”，不能按规划表宣称交付。

## 数据结构、错误与幂等

- 统一使用 ISO 8601 带时区时间；入库转换 UTC，展示用 `Asia/Shanghai`；不能把无时区字符串作为 UTC 猜测。按日／周统计须明确当地日期边界，数据库 `daily_reports.report_date` 与 `report_period` (`daily`／`weekly`) 不是自动调度功能。
- 样本指标目前限定为 `steps`、`heart_rate`、`resting_heart_rate`、`spo2`、`calories`、`distance`、`stress`、`weight`；带明确 `unit`、`source`、缺省 `device_name='unknown'`，且 `(user_id,idempotency_key)` 唯一。睡眠及运动记录也有各自的用户级 `idempotency_key` 唯一约束。重复导入不应产生额外记录；幂等命中与成功插入应可区分。
- 400／422 表示格式或业务字段无效，401 未认证，403 已认证但无权限，404 资源不存在或不可见，409 幂等／业务冲突，5xx 为服务端故障；错误体不包含密钥、第三方 token、原始健康隐私或内部网络地址。
- `meal_records.analysis_status` 含 `pending`、`confirmed`、`rejected` 只是数据库状态设计。**照片识别与餐食确认／校正工作流尚未实现**；不得提供暗示自动识别已可用的“确认识别结果”接口，也不得自动将候选值计入已确认摄入。

## 测试与环境限制

mock 测试覆盖模型验证、幂等性、本人数据筛选及接口错误边界；真实 Supabase 的认证、RLS、Storage 权限须在有权限的目标环境单独做双用户测试。Muse VM 无公网 HTTP 入口，不将其列为浏览器可访问 API；未获云端部署权限时仅记录“未验证／未部署”，不要求 Muse VM 私网入站连接。
