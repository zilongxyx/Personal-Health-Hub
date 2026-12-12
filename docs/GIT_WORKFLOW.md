# Git 版本管理工作流

本项目本地仓库默认分支 `main`。远端计划为用户提供的私有仓库 `https://github.com/zilongxyx/Personal-Health-Hub.git`；仓库是否私有以及远端内容须在 GitHub 账户中确认。**任何 push 必须先向用户展示 `git status` 和待推送文件清单，并获得明确确认。**

## 密钥与个人数据

- 仅提交三个空值模板：根目录、`backend/` 和 `frontend/` 的 `.env.example`；本地 `backend/.env`、`frontend/.env.local`、任意 `.env` / `.env.*` 均被 `.gitignore` 排除。不要在 issue、commit message、日志或聊天中粘贴 Supabase Secret Key、数据库密码、小米账号 passToken。
- 本地数据库（如 `health.db`、SQLite）、运行缓存、Supabase CLI `.temp`、个人健康导出数据、上传目录以及常见餐食照片格式均忽略。新增其他敏感格式或路径时，先补忽略规则并审查，再执行 `git add`。
- 本地预检：`git check-ignore -v backend/.env frontend/.env.local health.db data/example.csv photos/meal.jpg`；`git diff --cached --name-only` 检查暂存路径；`git diff --cached --check` 检查空白错误；对暂存文件执行保密扫描（不得打印匹配行内容）。**忽略规则不能保护已被强制跟踪的文件**，发现敏感文件已被暂存时先停止提交并处理；若真实密钥曾被提交，需轮换密钥并考虑清理历史。
- Service Key 只用于 Muse/Python 服务端；前端构建只能包含 Supabase publishable key。不要强制添加受忽略文件，也不要在 Git 远端 URL 中嵌入访问令牌。

## 本地开发与提交

1. 从已确认安全的工作树开始：`git status --short --untracked-files=all`。
2. 精确暂存所需源码及文档（避免 `git add -f`）；运行 Python 与前端测试。
3. 复核 `git diff --cached --name-only`、`git diff --cached --stat`，确认没有 `.env`、凭证、数据库、测试健康数据或照片。
4. 用清晰的提交说明记录阶段与迁移，不改写已经应用的 SQL Migration；后续数据库变更须新增版本迁移。不要运行 `db reset` 清库。
5. 推送前再次展示 `git status` 与待推送提交/文件清单并等待用户确认；第一次推送 `git push -u origin main`。若远端已有提交，先读取历史、协商合并策略，**不得强制推送**。

## 已完成的项目阶段

初始提交涵盖阶段 0/1 工程骨架与设计文档，以及阶段 1.5 Development 云端联调的增量迁移、普通用户 JWT/RLS/Storage 安全测试及报告。实际结果见 `STAGE_0_1_TEST_REPORT.md` 和 `SUPABASE_INTEGRATION_REPORT.md`。合成用户与测试数据留在 Supabase Development，不进入 Git。
