# Google Tasks Plugin for Antigravity (`gtasks`)

English | [简体中文](./README.md)

A **zero-dependency (Python 3 standard library only)** Google Antigravity plugin that provides a local **MCP stdio server + CLI + Agent Skill** talking directly to the official **Google Tasks API v1** (`tasks.googleapis.com`). Batch-create, deduplicate, check off, and manage native Google Tasks—automatically appearing as checkable tasks inside **Google Calendar**—in 1–2 seconds.

---

## Features

- **Fast Concurrent Batch Creation**: `gtasks_batch_create_tasks` runs a controlled thread pool (default 5 workers with exponential backoff on HTTP 429/5xx) to import 40–50 tasks in ~1–2 seconds—no slow browser UI clicking.
- **Built-in Deduplication**: Skips existing `(title, due_date)` pairs by default so re-importing a schedule never creates duplicate tasks.
- **Native Checkmarks & Completed Imports**: Supports creating already-completed tasks (`completed: true`) as well as batch checking/unchecking via `gtasks_batch_set_status`.
- **Zero External Dependencies**: Pure Python 3.10+ stdlib (`urllib`, `http.server`, `concurrent.futures`, `ssl`). No `pip install` or `npm install` required; works on macOS, Linux, and Windows.
- **Safe Secret Isolation**: Stores `credentials.json` and `token.json` outside the repository in `~/.config/gtasks-plugin/` (`0600` permissions on POSIX) so you never accidentally commit secrets to Git.
- **Antigravity & AGY Market Ready**: Ships with `plugin.json`, `mcp_config.json`, `agy-market.json`, SVG icon, and `skills/gtasks/SKILL.md`.

---

## Installation

### Option 1: Install via AGY Market (from GitHub URL)

Open **AGY Market** in the Antigravity sidebar → click **Add URL** → paste the repository URL, or run:

```bash
npx --yes github:azwosile/agy-market add https://github.com/nizhiai2003/antigravity-gtasks
```

### Option 2: Manual Clone into Antigravity Plugins Directory

```bash
git clone https://github.com/nizhiai2003/antigravity-gtasks.git ~/.gemini/config/plugins/gtasks
```

> **Windows note**: If your Python executable is `python` instead of `python3`, change `"command": "python3"` to `"command": "python"` in `mcp_config.json`.

---

## One-Time Google Cloud OAuth 2.0 Setup (~3 Minutes, Free)

1. **Enable Google Tasks API**
   - Go to [Google Cloud Console](https://console.cloud.google.com/) and create or select a project.
   - Navigate to **APIs & Services → Library**, search for **Google Tasks API**, and click **Enable**.
2. **Configure OAuth Consent Screen**
   - Go to **APIs & Services → OAuth consent screen** (or **Google Auth Platform → Audience**).
   - Select **External**, fill in an app name (e.g., `Antigravity GTasks`), and add your own Google account email under **Test users**.
3. **Create a Desktop App OAuth Client**
   - Go to **APIs & Services → Credentials → Create Credentials → OAuth client ID**.
   - Choose **Desktop app** and download the JSON file.
4. **Import Credentials & Authorize**
   ```bash
   python3 ~/.gemini/config/plugins/gtasks/src/cli.py auth import-credentials ~/Downloads/client_secret_xxx.json
   python3 ~/.gemini/config/plugins/gtasks/src/cli.py auth login
   python3 ~/.gemini/config/plugins/gtasks/src/cli.py auth status
   ```

> Headless env-var mode is also supported via `GTASKS_CLIENT_ID`, `GTASKS_CLIENT_SECRET`, and `GTASKS_REFRESH_TOKEN` (plus optional `GTASKS_CONFIG_DIR`).

---

## MCP Tools

- `gtasks_auth_status` — Verify OAuth credentials and token status
- `gtasks_list_tasklists` / `gtasks_create_tasklist` — List or create Google Task lists
- `gtasks_list_tasks` — List tasks with optional `due_min` / `due_max` (`YYYY-MM-DD`) filters
- `gtasks_create_task` — Create a single native Google Task
- `gtasks_batch_create_tasks` — Concurrently batch-create tasks with deduplication
- `gtasks_update_task` — Update title, due date, notes, or completion status
- `gtasks_batch_update_tasks` — Concurrently batch-update titles, emoji category prefixes, due dates, notes, or statuses
- `gtasks_batch_set_status` — Concurrently mark multiple tasks completed or incomplete
- `gtasks_delete_task` / `gtasks_batch_delete_tasks` — Delete one or many tasks
- `gtasks_clear_completed` — Clear/hide completed tasks in a list

---

## Testing & Release Packaging

```bash
# Run unit & end-to-end MCP stdio integration tests
python3 -m unittest discover -s tests -v

# Build release tarballs and SHA256SUMS.txt in dist/
bash scripts/package.sh
```

---

## License

[MIT](./LICENSE)
