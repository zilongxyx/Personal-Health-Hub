# 阶段 0／1 开发与测试记录

日期：2026-12-11（Asia/Shanghai）。本地环境：Windows，Python 3.12.1，Node 25.8.0，npm 11.11.0；目标 Muse VM 的 Ubuntu/Python 3.12.3 **未执行本仓库测试**。

## 阶段 0：工程与设计

- 在原先为空的 `E:\study\health` 内创建独立 `Personal-Health-Hub`，未删除或修改 `health_mvp`（本次检查未发现该目录）。已形成 README、配置模板、忽略规则、模块目录和 5 份设计文档。
- 编写 8 张业务表的单次版本迁移及 RLS／私有 Storage 策略。SQL 静态审查和 Python 契约测试通过；**没有目标 Supabase 项目与 PostgreSQL CLI，未实际应用迁移，不能声称数据库权限已经实测**。迁移依赖 Supabase 的 `auth`/`storage` schema，且按版本只执行一次。
- 审查后加固：餐食图片路径限制在本人 UUID 目录；既有 `meal-photos` bucket 显式设为 private；睡眠和运动的幂等键限制非空长度。部署时仍须复核已存在 bucket 的对象权限与历史数据。

## 阶段 1：运行结果

| 命令（在对应目录运行） | 结果 | 验证范围 |
| --- | --- | --- |
| `python -m pip install -r requirements.txt`（backend） | 成功 | 安装测试依赖；当前机器而非 Muse VM |
| `$env:PYTHONPATH='.'; python -m pytest -q`（backend） | **7 passed** | Pydantic 输入校验、模拟仓库去重和按用户筛选、HTTPX MockTransport 模拟 PostgREST 成功／重复／503、迁移静态 RLS 合同 |
| `python -m app.jobs.demo_read_write`（backend） | 成功：首次写入 true，重复 false，按用户读回 1 条 | 全内存模拟，不接入真实 Supabase、不写个人记录 |
| `npm test`（frontend） | **2 文件、3 tests passed** | 无凭证 demo 服务及 Auth 页面门禁 |
| `npm run build`（frontend） | 成功；生成 manifest、service worker | Vue/TypeScript 编译与 PWA 静态构建 |

前端概览查询与迁移对齐：`health_samples` 最新步数和心率、`sleep_records` 最近睡眠；无云端凭证时使用明确标记的 demo 数据。显示时间以 `Asia/Shanghai` 格式化。Python DAL 使用服务端 HTTPX/PostgREST；前端只允许 anon/publishable key。模拟测试不是实际跨用户 Supabase RLS 测试。

## 未完成／尚待验证

- Supabase 项目创建、SQL 迁移真实执行、Auth 双账号交叉读写与 Storage 隔离、实际 PostgREST 联调、云端回滚/备份演练均未做；`psql` 与 Supabase CLI 在本机不可用。**不要将静态 SQL 测试当成权限测试通过。**
- 当前 Python 只实现健康样本最小 DAL，未实现 MealService、餐食确认保存、真实数据写入、睡眠/运动仓库、AI 食物识别、健康趋势等业务页面。前端概览是骨架，不是完整 Dashboard。
- 未研究 mifit 许可证与协议，未接入小米 Band 5 NFC／Watch S1，未触发真实云端同步、Muse 定时任务、AI 日周报告或真实照片；之前 Muse 平台的单次定时验证不属于本项目验证，连续执行仍待确认。
- 服务端密钥隔离、Muse VM 文件权限与 Secrets Manager、PWA 真机安装/离线行为和长期持续运行尚未验收；开发机以模拟数据工作，没有收集或存储小米 passToken。

## 下一阶段（须获用户确认）

阶段 2 先在隔离 Supabase 测试项目备份后应用 migration，以 anon、用户 A、用户 B 及服务端角色分别验证权限矩阵；再扩展餐食结构化写入/读取与最小页面，完善本地模拟端到端测试。不得提前启动真实设备授权或 AI 照片自动入库。
