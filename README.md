# Personal Health Hub

阶段 0/1 骨架：Muse VM 的 Python 服务端任务（无公网入站地址）→ Supabase PostgreSQL/PostgREST/Auth/RLS → Vue3 移动优先 PWA。**目前只验证模拟数据；没有真实设备、账号、图片分析或云项目接入。**

## 本地验证

```powershell
cd backend
python -m pip install -r requirements.txt
$env:PYTHONPATH='.'
python -m pytest -q
python -m app.jobs.demo_read_write
cd ../frontend
npm install
npm test -- --run
npm run build
```

数据库迁移文件位于 `supabase/migrations/`，需使用 Supabase CLI 在**已备份的测试项目**手动应用；本项目不会自行创建云端项目或持有真实服务密钥。服务端采用 Supabase PostgREST 接口，前端只能配置 Publishable/Anon Key。本地 Python 配置位置是 `backend/.env`，可参考 `backend/.env.example` 手动创建；根目录模板仅说明配置字段。`pydantic-settings` 从 `backend/.env` 加载，进程环境变量优先。真实服务端 Secret Key 优先放 Muse Secrets Manager，切勿复制到前端或 Git。未来实际写入任务须用 `HEALTH_USER_ID` 指定已存在的 Auth 用户 UUID，不接受任意客户端传入的身份作为云端数据写入授权。

设计约定与风险见 `docs/`；阶段报告见 `docs/STAGE_0_1_TEST_REPORT.md`。下一阶段需获用户确认后才开始。
