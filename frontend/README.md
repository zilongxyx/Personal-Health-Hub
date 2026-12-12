# Personal Health Hub — frontend（阶段 2）

Vue 3 + TypeScript + Vite + Tailwind CSS + PWA，移动优先。登录后可查看健康概览、按日期/餐次管理饮食、多食物营养明细和近 7 日热量趋势，并通过用户 JWT 管理私有照片。

```sh
npm ci
npm test
npm run build
npm run dev
```

未配置凭证时自动使用离线 demo。真实模式将空白 `.env.example` 复制为**不提交 Git** 的 `.env.local`，由本机填入 `VITE_SUPABASE_URL` 和 `VITE_SUPABASE_PUBLISHABLE_KEY`；浏览器变量公开可见，绝不放 Secret/Service Role Key。真实数据库需先应用阶段 2 增量迁移，餐食写入只能调用 `create_meal`／`update_meal`／`delete_meal` RPC；前端 user_id 筛选不替代 RLS。

普通 `npm test` 使用 mock，不接触真实数据。云端只读 smoke 用例需临时提供已创建的**合成用户 JWT** 并以 `--mode integration` 单独运行，不要把 JWT 写进源文件、模板或命令行参数。签名图片链接 60 秒过期，视作短期 bearer 凭据；不能公开分享。Development 云端读写及跨用户权限测试结果见根目录 `docs/MEAL_MODULE_TEST_REPORT.md`。PWA 真机安装体验尚未验收。
