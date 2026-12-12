# Personal Health Hub — frontend (阶段 1)

Vue 3 + TypeScript + Vite + Tailwind CSS + PWA 的移动优先基础框架。仅包含 Auth 门禁与模拟数据概览；不实现阶段 2 业务。

```sh
npm install
npm run dev
npm test
npm run build
```

未配置凭证时自动进入 demo 模式：点击「进入演示面板」查看模拟数据，退出后返回门禁。要连接 Supabase，请复制 `.env.example` 为 `.env.local`，设置 `VITE_SUPABASE_URL` 和 **public anon/publishable key** `VITE_SUPABASE_PUBLISHABLE_KEY`；不要使用 service role key（浏览器构建变量公开可见）。可用 `VITE_DEMO_MODE=true` 强制本地演示。配置真实连接后使用邮箱/密码登录，概览读取当前迁移的 `health_samples`（步数与心率）和 `sleep_records`（睡眠时长），各自取最新一条。真实环境须先应用 migration 并创建 Auth 用户；前端 user_id 过滤不替代 RLS。真实云端尚未执行验证。

PWA 资源由 `vite-plugin-pwa` 在生产构建时生成；安装能力与离线静态页面缓存需 HTTPS 或 localhost。演示数值不是医疗建议。
