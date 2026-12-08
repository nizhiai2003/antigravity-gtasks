---
name: gtasks
description: Create, batch-import, check off, list, and manage native Google Tasks (which appear as checkable tasks inside Google Calendar). Use whenever the user asks to add tasks/todos to Google Tasks or Google Calendar as checkable tasks, import tasks from a screenshot or checklist, check off completed tasks, or clean up task lists. Do NOT use for Calendar Events with start/end times or meeting guests (use gcalendar for those).
---

# Google Tasks (`gtasks`)

Manage native Google Tasks directly through the `gtasks` MCP server (and companion zero-dependency CLI in `src/cli.py`). Tasks with a `due` date automatically appear as native checkable tasks in Google Calendar.

## Prerequisites & Authentication

Before performing mutations — or whenever a tool returns an auth error — call `gtasks_auth_status`:

1. **If `ready: true`**: Proceed directly with the MCP tools.
2. **If `credentials_present: false`**: Guide the user through the one-time Google Cloud Console setup:
   - Open [Google Cloud Console](https://console.cloud.google.com/), create/select a project, and enable **Google Tasks API**.
   - Configure **OAuth consent screen** (External) and add the user's Google account email under **Test users**.
   - Under **Credentials → Create Credentials → OAuth client ID**, choose **Desktop app**, download the JSON file, and either place it at the `credentials_path` reported by `gtasks_auth_status` or pass its path so you can import it via:
     ```bash
     python3 "<plugin-dir>/src/cli.py" auth import-credentials "/path/to/client_secret.json"
     ```
3. **If `credentials_present: true` and `token_present: false`**: Run interactive OAuth 2.0 + PKCE login as a background command (so the user can approve in their browser):
   ```bash
   python3 "<plugin-dir>/src/cli.py" auth login
   ```
   Show the user the authorization URL printed to stderr if their browser did not auto-open, wait for completion, then re-verify with `gtasks_auth_status`.

> Never read, print, or commit `credentials.json` or `token.json`. They live outside the repository under `~/.config/gtasks-plugin/` (or `%APPDATA%\gtasks-plugin\` on Windows).

## Core Workflows

### 1. One-Click Batch Import (Screenshots, Lists, Schedules)

When importing multiple tasks (e.g., from a monthly planner screenshot or markdown checklist):

1. Parse every task with its exact `title`, `due` (`YYYY-MM-DD`), optional `notes`, and `completed` (`true` for already checked-off items, `false` for pending items).
2. Confirm scope with the user if ambiguous (e.g., whether to include already-completed past items or truncated titles).
3. Call **`gtasks_batch_create_tasks`** once with the full array:
   - Keep `deduplicate: true` (default) so re-running an import never creates duplicate tasks on the same date.
   - Use `concurrency: 5` (default) to finish 40–50 tasks in ~1–2 seconds safely without tripping API rate limits.
4. Report the summary (`created`, `skipped`, `failed`) and verify with `gtasks_list_tasks` if needed.

### 2. Checking Off / Updating Tasks

- Look up task IDs first via `gtasks_list_tasks` (optionally filtering by `due_min` / `due_max`).
- Use `gtasks_update_task` for editing a single task (`title`, `due`, `notes`, `completed`).
- Use `gtasks_batch_update_tasks` to concurrently rename, reschedule, or add emoji category prefixes to many tasks in one call.
- Use `gtasks_batch_set_status` to check off (`completed: true`) or uncheck (`completed: false`) multiple tasks in parallel.

### 3. Deleting Tasks (Destructive)

- `gtasks_delete_task` and `gtasks_batch_delete_tasks` permanently delete tasks with no undo.
- Always list the exact tasks you are about to delete and obtain explicit user confirmation before deleting.

## Important Google Tasks API Notes

- **Date-only due dates**: Google Tasks API v1 stores only the calendar date for `due` (`YYYY-MM-DDT00:00:00.000Z`). Pass simple `YYYY-MM-DD` strings; the plugin normalizes them automatically.
- **No per-task colors**: Google Tasks share their task list's color in Google Calendar. If the user wants categorized lists, offer to create separate task lists with `gtasks_create_tasklist`.
- **Completed items in Google Calendar**: Tasks created with `completed: true` are immediately marked done and appear checked off in Google Tasks / Google Calendar (when "Show completed tasks" is enabled).
