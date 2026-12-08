# Google Tasks Plugin for Antigravity (`gtasks`)

[English](./README.en.md) | 简体中文

一个**零外部依赖（纯 Python 3 标准库）**的 Google Antigravity 插件，通过本地 **MCP 服务器 + CLI + Skill** 直接调用 Google 官方 Tasks API（`tasks.googleapis.com`），支持 **1–2 秒一键并发批量添加、去重导入、批量打勾与管理原生 Google Tasks**——所有带日期的任务会自动同步显示在你的 **Google 日历** 中，自带原生勾选框！

---

## 核心特性

- **真正一键批量写入**：`gtasks_batch_create_tasks` 内置并发线程池（默认 5 并发 + 429/5xx 指数退避重试），40–50 条任务 1–2 秒即可全部写入 Google 日历原生任务，彻底告别浏览器逐条点击。
- **自动去重防重复**：默认按 `(标题, 日期)` 自动跳过已存在任务，反复导入同一张计划表截图也不会产生重复条目。
- **支持直接创建已完成任务**：从旧日程表迁移时，已打勾项可自动以 `completed: true` 状态写入。
- **零第三方依赖**：仅依赖 Python 3.10+ 标准库，无需 `pip install` 或 `npm install`，跨平台支持 macOS / Linux / Windows。
- **安全凭证隔离**：OAuth 凭证与 Token 默认保存在仓库外部的用户私有目录（`~/.config/gtasks-plugin/`，权限 `0600`），开源上传 GitHub 时零泄露风险。
- **原生适配 Antigravity & AGY Market**：包含完整 `plugin.json`、`mcp_config.json`、`agy-market.json` 与 `SKILL.md`。

---

## 安装方式

### 方式一：通过 AGY Market 从 GitHub 链接安装（推荐）

打开 Antigravity 右侧边栏的 **AGY Market** → 点击顶部 **「链接添加」** → 粘贴你的 GitHub 仓库地址即可完成预检与安装；或命令行执行：

```bash
npx --yes github:azwosile/agy-market add https://github.com/nizhiai2003/antigravity-gtasks
```

### 方式二：手动克隆到 Antigravity 插件目录

```bash
git clone https://github.com/nizhiai2003/antigravity-gtasks.git ~/.gemini/config/plugins/gtasks
```

> **Windows 用户提示**：如果系统中 Python 命令是 `python` 而不是 `python3`，请将 `mcp_config.json` 中的 `"command": "python3"` 改为 `"command": "python"`。

---

## 一次性 Google Cloud OAuth 授权配置（免费，约 3 分钟）

由于 Google 要求个人应用使用 OAuth 2.0 授权访问 Google Tasks，请按以下 4 步完成一次配置（之后永久自动刷新 Token，无需重复操作）：

1. **启用 Google Tasks API**
   - 打开 [Google Cloud Console](https://console.cloud.google.com/)，新建或选择一个项目。
   - 左侧菜单进入 **API 和服务 → 库（Library）**，搜索 **Google Tasks API** 并点击 **启用（Enable）**。
2. **配置 OAuth 同意屏幕**
   - 进入 **API 和服务 → OAuth 同意屏幕（Google Auth Platform → Audience）**。
   - 用户类型选 **外部（External）**，填写应用名称（如 `Antigravity GTasks`）与邮箱保存。
   - 在 **测试用户（Test users）** 中添加你自己的 Gmail 邮箱地址。
3. **创建桌面端 OAuth 客户端并下载密钥**
   - 进入 **API 和服务 → 凭据（Credentials） → 创建凭据 → OAuth 客户端 ID**。
   - 应用类型选择 **桌面应用（Desktop app）**，创建后点击 **下载 JSON**。
4. **导入凭证并完成登录**
   ```bash
   # 1) 将下载的 JSON 安全复制到 ~/.config/gtasks-plugin/credentials.json
   python3 ~/.gemini/config/plugins/gtasks/src/cli.py auth import-credentials ~/Downloads/client_secret_xxx.json

   # 2) 启动浏览器完成 OAuth 2.0 (PKCE) 授权
   python3 ~/.gemini/config/plugins/gtasks/src/cli.py auth login

   # 3) 验证状态
   python3 ~/.gemini/config/plugins/gtasks/src/cli.py auth status
   ```

> 也可以通过环境变量配置无头模式：`GTASKS_CLIENT_ID`、`GTASKS_CLIENT_SECRET`、`GTASKS_REFRESH_TOKEN`，或通过 `GTASKS_CONFIG_DIR` 自定义凭证目录。

---

## 提供的 MCP 工具一览

| 工具名 | 说明 |
| :--- | :--- |
| `gtasks_auth_status` | 检查 OAuth 凭证与 Token 状态 |
| `gtasks_list_tasklists` | 列出所有 Google Tasks 任务列表与 ID |
| `gtasks_create_tasklist` | 新建任务列表 |
| `gtasks_list_tasks` | 查询任务列表（支持按日期范围 `due_min`/`due_max` 与完成状态过滤） |
| `gtasks_create_task` | 创建单条原生 Google 任务（支持 `YYYY-MM-DD` 日期、备注、子任务与完成状态） |
| `gtasks_batch_create_tasks` | **一键并发批量创建任务**（支持自动去重与批量设置已完成状态） |
| `gtasks_update_task` | 修改单条任务的标题、日期、备注或勾选状态 |
| `gtasks_batch_update_tasks` | **一键并发批量修改任务**（批量改名、加彩色圆点前缀、改期或改备注） |
| `gtasks_batch_set_status` | **一键并发批量打勾 / 取消打勾** |
| `gtasks_delete_task` | 删除单条任务 |
| `gtasks_batch_delete_tasks` | 并发批量删除任务 |
| `gtasks_clear_completed` | 清理/隐藏列表中的已完成任务 |

---

## 命令行（CLI）快捷用法

除了让 Antigravity Agent 自动调用 MCP 外，也可以在终端直接使用 CLI：

```bash
# 从 JSON 文件一键批量导入任务
python3 src/cli.py batch-create tasks.json

# 查看任务列表
python3 src/cli.py list --due-min 2026-12-01 --due-max 2026-12-31

# 批量打勾完成
python3 src/cli.py complete <task_id_1> <task_id_2>
```

`tasks.json` 示例：
```json
[
  { "title": "🔵 准备周报", "due": "2026-12-08", "completed": false },
  { "title": "🟡 提交实验报告", "due": "2026-12-08", "completed": false },
  { "title": "🟠 预订高铁票", "due": "2026-12-10", "completed": false },
  { "title": "🩵 英语听力练习", "due": "2026-12-02", "completed": true }
]
```

---

## 开发测试与发版打包

```bash
# 运行完整单元测试与 MCP Stdio 端到端集成测试
python3 -m unittest discover -s tests -v

# 打包 GitHub Release 压缩包与 SHA256 校验文件
bash scripts/package.sh
```

打包产物将生成在 `dist/` 目录中（`gtasks.tar.gz`、`gtasks-v0.1.0.tar.gz` 与 `SHA256SUMS.txt`），可直接上传到 GitHub Releases。

---

## 许可证

[MIT License](./LICENSE)
