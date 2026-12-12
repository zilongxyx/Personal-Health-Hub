# 安全设计与验证边界

> 阶段 0／1 的安全基线；策略写入迁移不等于目标云项目已经应用并验证。

## 资产、主体和入口

| 资产／主体 | 边界与约束 |
| --- | --- |
| 浏览器／Vue 3 PWA | 仅使用 Supabase URL、可公开的 anon/publishable key 和用户会话；不得注入 service-role、数据库管理密钥、小米 token 或 Muse VM 私网凭证。 |
| Muse VM Python 出站任务／DAL | 仅操作预先配置且已授权的用户 UUID；若日后增加接收请求的 API，须先校验身份与对象权限。service-role 仅作为服务端密钥管理项，绝不能随响应或日志外泄。 |
| Supabase Auth / Postgres | 8 张业务表全部有 `user_id`；anon 无业务表授权，authenticated 的 SELECT 由 RLS 限制为本人；只有餐食及饮水允许本人写入。 |
| Supabase Storage | `meal-photos` 是私有 bucket；对象名以本人用户 UUID 加 `/` 开头，按对象级策略限制读写。仅有 bucket 设为 private 不能替代对象授权测试。 |
| Muse VM | 不暴露公网 HTTP，不建立公网反代或临时公开端口；通过自身任务/工作流主动向 Supabase 发 HTTPS 出站请求。 |

## 数据库最小权限

迁移 `supabase/migrations/202612110001_initial_schema.sql` 为 8 表开启 RLS：`health_samples`、`sleep_records`、`workout_records`、`daily_reports`、`sync_runs` 仅向 authenticated 授予 SELECT，且仅可读取自己的行；`meal_records`、`meal_items`、`water_records` 对 authenticated 提供本人记录的 SELECT／INSERT／UPDATE／DELETE。`meal_items` 通过 `(meal_id,user_id)` 复合外键绑定餐食归属，避免通过同名 `user_id` 挂靠他人餐食。service-role 可绕过常规 RLS，因此不能直接转发客户端提供的 `user_id` 而不作身份与归属校验。

**权限验证矩阵：** 未认证不能查业务表；用户 A 不可读写用户 B 的数据；用户 A 不能把自己的记录 `user_id` 改成 B；健康／报告／同步日志的用户写操作应被拒绝；餐食明细不得关联其他用户的餐食；用户 A 不可访问 B 命名空间下的图片。验证时同时检查数据库 GRANT、RLS 和 Storage 策略，不能只看 API 返回码。

## 敏感数据、日志及传输

- 仅 HTTPS 公开应用入口；认证 token 不写入 URL、浏览器永久明文存储或分析日志。密钥在服务端最小权限环境托管并定期轮换；`.env` 模板只放占位符。
- 小米凭证或 token 不入前端、不入 Git、不入日志；阶段 0／1 不进行真实小米设备接入。
- 健康记录、餐食照片属于敏感信息；限制错误响应和运行日志中的原始健康数据、raw payload、照片路径与第三方鉴权细节；日志至少脱敏并设置保留期。
- 设备来源缺失时使用 `unknown`，不得凭空赋予设备品牌；状态 `pending`、`confirmed` 等字段存在，不代表照片识别／餐食人工确认工作流已实现。

## 部署与验证限制

代码检查／mock 测试可验证预期逻辑，无法替代对目标 Supabase 项目的迁移与双账户交叉访问测试；无目标项目访问凭证、无 Muse VM 网络权限时，分别记作“云端 RLS／Storage 未验证”和“私网访问未验证”。不能声称已完成公网暴露检测、真实小米授权、生产部署或真实个人健康数据的端到端验收。每阶段保存执行命令、结果和未验证项，不在报告中存放真实密钥。
