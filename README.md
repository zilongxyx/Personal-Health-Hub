# Personal Health Hub

Muse VM 的 Python 出站任务（无公网入站地址）→ Supabase PostgreSQL/PostgREST/Auth/RLS/私有 Storage → Vue3 移动优先 PWA。阶段 0、1、1.5 已完成；**阶段 2 饮食记录模块已实现，待验收**。未接入真实小米账号、Muse 照片识别或正式定时任务。

## 本地无凭证测试

```powershell
cd backend
python -m pip install -r requirements.txt
$env:PYTHONPATH='.'
python -m pytest -q
cd ../frontend
npm ci
npm test
npm run build
```

Supabase Development 的迁移采用 `supabase/migrations/` 中的版本化 SQL。不要修改已应用的迁移，不要执行 `db reset`。饮食模块由 `MealService` 统一校验 Pydantic JSON 并以普通用户 JWT 调用原子 RPC；前端可手动录入/编辑多种食物、查看营养统计并管理私有图片。详细设计和真实双用户验证见 `docs/MEAL_MODULE_DESIGN.md` 与 `docs/MEAL_MODULE_TEST_REPORT.md`。

真实凭证只存本地被 Git 忽略的 `backend/.env` 与 `frontend/.env.local`；服务端 Secret Key 不进入前端。生产环境应使用 Muse Secrets Manager。本地 `python -m app.jobs.verify_meal_cloud` **会在 Development 项目创建合成测试用户与记录**，只有明确计划运行真实云端测试时才执行。普通单元测试不需要凭证，也不会接触个人健康数据。
