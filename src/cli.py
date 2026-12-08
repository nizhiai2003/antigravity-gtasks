#!/usr/bin/env python3
"""Command-line interface for the Google Tasks Antigravity plugin.

Supports interactive OAuth 2.0 login, credential import, listing, single &
concurrent batch task creation, status toggling, and deletion.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_SRC_DIR = str(Path(__file__).resolve().parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from __init__ import __version__
from auth import (
    AuthError,
    get_auth_status,
    import_credentials_file,
    login_interactive,
    logout,
)
from client import GoogleTasksClient, GoogleTasksError, extract_due_day


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="gtasks",
        description="Zero-dependency Google Tasks CLI & batch importer.",
    )
    parser.add_argument("-v", "--version", action="version", version=f"gtasks {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    # --- auth ---
    p_auth = sub.add_parser("auth", help="Manage Google OAuth 2.0 credentials and sign-in.")
    auth_sub = p_auth.add_subparsers(dest="auth_cmd", required=True)
    auth_sub.add_parser("status", help="Show OAuth configuration & token status.")

    p_import = auth_sub.add_parser("import-credentials", help="Copy downloaded OAuth client JSON into private config.")
    p_import.add_argument("path", help="Path to Google Cloud Desktop OAuth credentials JSON.")

    p_login = auth_sub.add_parser("login", help="Authorize Google Tasks via browser (OAuth 2.0 + PKCE).")
    p_login.add_argument("--no-browser", action="store_true", help="Print auth URL without auto-opening browser.")
    p_login.add_argument("--timeout", type=int, default=300, help="Callback timeout in seconds (default 300).")

    auth_sub.add_parser("logout", help="Delete local OAuth token (keeps credentials.json).")

    # --- lists ---
    p_lists = sub.add_parser("lists", help="List all Google Tasks lists.")
    p_lists.add_argument("--create", dest="create_title", help="Create a new task list with this title.")

    # --- list ---
    p_list = sub.add_parser("list", help="List tasks in a task list.")
    p_list.add_argument("--tasklist", default="@default", help="Task list ID (default @default).")
    p_list.add_argument("--due-min", help="Filter tasks due on/after YYYY-MM-DD.")
    p_list.add_argument("--due-max", help="Filter tasks due on/before YYYY-MM-DD.")
    p_list.add_argument("--incomplete-only", action="store_true", help="Exclude completed tasks.")

    # --- create ---
    p_create = sub.add_parser("create", help="Create a single Google Task.")
    p_create.add_argument("--title", required=True, help="Task title.")
    p_create.add_argument("--due", help="Due date (YYYY-MM-DD).")
    p_create.add_argument("--notes", help="Optional notes.")
    p_create.add_argument("--completed", action="store_true", help="Mark completed immediately.")
    p_create.add_argument("--tasklist", default="@default", help="Task list ID (default @default).")

    # --- batch-create ---
    p_batch = sub.add_parser("batch-create", help="Concurrently create tasks from a JSON file or stdin ('-').")
    p_batch.add_argument("file", help="Path to JSON file containing an array of {title, due?, notes?, completed?}, or '-' for stdin.")
    p_batch.add_argument("--tasklist", default="@default", help="Task list ID (default @default).")
    p_batch.add_argument("--no-dedup", action="store_true", help="Disable duplicate skipping.")
    p_batch.add_argument("--concurrency", type=int, default=5, help="Parallel worker count 1-10 (default 5).")

    # --- batch-update ---
    p_bupd = sub.add_parser("batch-update", help="Concurrently update tasks from a JSON file or stdin ('-').")
    p_bupd.add_argument("file", help="Path to JSON file containing an array of {task_id, title?, due?, notes?, completed?}, or '-' for stdin.")
    p_bupd.add_argument("--tasklist", default="@default", help="Task list ID (default @default).")
    p_bupd.add_argument("--concurrency", type=int, default=5, help="Parallel worker count 1-10 (default 5).")

    # --- complete / uncomplete ---
    for verb in ("complete", "uncomplete"):
        p_st = sub.add_parser(verb, help=f"Mark one or more task IDs as {verb}d.")
        p_st.add_argument("task_ids", nargs="+", help="One or more Google Task IDs.")
        p_st.add_argument("--tasklist", default="@default", help="Task list ID (default @default).")

    # --- delete ---
    p_del = sub.add_parser("delete", help="Permanently delete one or more task IDs.")
    p_del.add_argument("task_ids", nargs="+", help="One or more Google Task IDs.")
    p_del.add_argument("--tasklist", default="@default", help="Task list ID (default @default).")

    # --- clear ---
    p_clear = sub.add_parser("clear", help="Clear (hide) completed tasks in a task list.")
    p_clear.add_argument("--tasklist", default="@default", help="Task list ID (default @default).")

    args = parser.parse_args(argv)

    try:
        if args.command == "auth":
            if args.auth_cmd == "status":
                _print_json(get_auth_status())
                return 0
            if args.auth_cmd == "import-credentials":
                dest = import_credentials_file(args.path)
                _print_json({"imported": True, "credentials_path": str(dest)})
                return 0
            if args.auth_cmd == "login":
                tok = login_interactive(open_browser=not args.no_browser, timeout_seconds=args.timeout)
                client = GoogleTasksClient()
                lists = client.list_tasklists()
                _print_json(
                    {
                        "authenticated": True,
                        "scope": tok.get("scope"),
                        "tasklists": [{"id": l.get("id"), "title": l.get("title")} for l in lists],
                    }
                )
                return 0
            if args.auth_cmd == "logout":
                removed = logout()
                _print_json({"logged_out": True, "token_removed": removed})
                return 0

        client = GoogleTasksClient()

        if args.command == "lists":
            if args.create_title:
                _print_json(client.create_tasklist(args.create_title))
            else:
                lists = client.list_tasklists()
                _print_json([{"id": l.get("id"), "title": l.get("title")} for l in lists])
            return 0

        if args.command == "list":
            tasks = client.list_tasks(
                tasklist=args.tasklist,
                show_completed=not args.incomplete_only,
                show_hidden=not args.incomplete_only,
                due_min=args.due_min,
                due_max=args.due_max,
            )
            _print_json(
                [
                    {
                        "id": t.get("id"),
                        "title": t.get("title"),
                        "due": extract_due_day(t.get("due")),
                        "status": t.get("status"),
                        "notes": t.get("notes", ""),
                    }
                    for t in tasks
                ]
            )
            return 0

        if args.command == "create":
            res = client.create_task(
                title=args.title,
                due=args.due,
                notes=args.notes,
                completed=args.completed,
                tasklist=args.tasklist,
            )
            _print_json(res)
            return 0

        if args.command == "batch-create":
            raw_text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
            items = json.loads(raw_text)
            if isinstance(items, dict) and "tasks" in items:
                items = items["tasks"]
            if not isinstance(items, list):
                raise ValueError("Input JSON must be a list of task objects (or {'tasks': [...]}).")
            res = client.batch_create_tasks(
                tasks=items,
                tasklist=args.tasklist,
                deduplicate=not args.no_dedup,
                concurrency=args.concurrency,
            )
            _print_json(res)
            return 0

        if args.command == "batch-update":
            raw_text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
            items = json.loads(raw_text)
            if isinstance(items, dict) and "updates" in items:
                items = items["updates"]
            if not isinstance(items, list):
                raise ValueError("Input JSON must be a list of update objects (or {'updates': [...]}).")
            res = client.batch_update_tasks(
                updates=items,
                tasklist=args.tasklist,
                concurrency=args.concurrency,
            )
            _print_json(res)
            return 0

        if args.command in ("complete", "uncomplete"):
            res = client.batch_set_status(
                task_ids=args.task_ids,
                completed=(args.command == "complete"),
                tasklist=args.tasklist,
            )
            _print_json(res)
            return 0

        if args.command == "delete":
            res = client.batch_delete_tasks(task_ids=args.task_ids, tasklist=args.tasklist)
            _print_json(res)
            return 0

        if args.command == "clear":
            _print_json(client.clear_completed(tasklist=args.tasklist))
            return 0

    except (AuthError, GoogleTasksError, ValueError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
