#!/usr/bin/env python3
"""Zero-dependency MCP Stdio Server for Google Tasks.

Speaks MCP JSON-RPC 2.0 over stdin/stdout (newline-delimited by default, with
automatic Content-Length framing fallback). Never writes diagnostics to stdout.
"""

from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path
from typing import Any

# Ensure sibling modules resolve regardless of CWD
_SRC_DIR = str(Path(__file__).resolve().parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from __init__ import __version__
from auth import AuthError, get_auth_status
from client import GoogleTasksClient, GoogleTasksError, extract_due_day

SUPPORTED_PROTOCOL_VERSIONS = {
    "2024-11-05",
    "2025-03-26",
    "2025-06-18",
}

SERVER_INFO = {
    "name": "gtasks",
    "version": __version__,
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "gtasks_auth_status",
        "description": (
            "Check whether Google Tasks OAuth credentials and token are configured and ready. "
            "Call this first if authentication fails or before running batch operations."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "gtasks_list_tasklists",
        "description": "List all Google Tasks lists in the user's account (including their IDs and titles).",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "gtasks_create_tasklist",
        "description": "Create a new Google Tasks list.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Title of the new task list."},
            },
            "required": ["title"],
            "additionalProperties": False,
        },
    },
    {
        "name": "gtasks_list_tasks",
        "description": (
            "List Google Tasks in a task list (defaults to '@default' / My Tasks). "
            "Supports filtering by due date range (YYYY-MM-DD) and completion visibility."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "tasklist": {
                    "type": "string",
                    "description": "Task list ID (default '@default').",
                    "default": "@default",
                },
                "show_completed": {
                    "type": "boolean",
                    "description": "Include completed tasks (default true).",
                    "default": True,
                },
                "show_hidden": {
                    "type": "boolean",
                    "description": "Include hidden/cleared completed tasks (default true).",
                    "default": True,
                },
                "due_min": {
                    "type": "string",
                    "description": "Optional lower bound due date (YYYY-MM-DD or RFC3339).",
                },
                "due_max": {
                    "type": "string",
                    "description": "Optional upper bound due date (YYYY-MM-DD or RFC3339).",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "gtasks_create_task",
        "description": (
            "Create a single native Google Task (appears with a checkbox in Google Calendar). "
            "For multiple tasks, prefer gtasks_batch_create_tasks."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Task title."},
                "due": {
                    "type": "string",
                    "description": "Optional due date as YYYY-MM-DD (or RFC3339). Shows as an all-day task in Google Calendar.",
                },
                "notes": {"type": "string", "description": "Optional task description/notes."},
                "completed": {
                    "type": "boolean",
                    "description": "Whether to mark the task completed immediately (default false).",
                    "default": False,
                },
                "tasklist": {
                    "type": "string",
                    "description": "Task list ID (default '@default').",
                    "default": "@default",
                },
                "parent": {
                    "type": "string",
                    "description": "Optional parent task ID to create a subtask.",
                },
            },
            "required": ["title"],
            "additionalProperties": False,
        },
    },
    {
        "name": "gtasks_batch_create_tasks",
        "description": (
            "Concurrently create many native Google Tasks in one call (ideal for importing schedules, "
            "screenshots, or checklists into Google Calendar Tasks in 1-2 seconds). Supports automatic "
            "deduplication on (title, due date) and marking already-done items as completed."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "tasks": {
                    "type": "array",
                    "description": "List of tasks to create.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "description": "Task title."},
                            "due": {
                                "type": "string",
                                "description": "Optional due date (YYYY-MM-DD or RFC3339).",
                            },
                            "notes": {"type": "string", "description": "Optional notes."},
                            "completed": {
                                "type": "boolean",
                                "description": "Mark completed immediately (default false).",
                                "default": False,
                            },
                            "parent": {"type": "string", "description": "Optional parent task ID."},
                        },
                        "required": ["title"],
                        "additionalProperties": False,
                    },
                },
                "tasklist": {
                    "type": "string",
                    "description": "Task list ID (default '@default').",
                    "default": "@default",
                },
                "deduplicate": {
                    "type": "boolean",
                    "description": "Skip tasks whose (title, due date) already exist in the list (default true).",
                    "default": True,
                },
                "concurrency": {
                    "type": "integer",
                    "description": "Parallel worker threads, 1-10 (default 5).",
                    "default": 5,
                    "minimum": 1,
                    "maximum": 10,
                },
            },
            "required": ["tasks"],
            "additionalProperties": False,
        },
    },
    {
        "name": "gtasks_update_task",
        "description": "Update an existing Google Task's title, due date, notes, or completion status.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "Google Task ID to update."},
                "title": {"type": "string", "description": "New task title."},
                "due": {
                    "type": "string",
                    "description": "New due date (YYYY-MM-DD) or empty string '' to clear due date.",
                },
                "notes": {"type": "string", "description": "New task notes."},
                "completed": {
                    "type": "boolean",
                    "description": "True to check off (complete), false to uncheck (needsAction).",
                },
                "tasklist": {
                    "type": "string",
                    "description": "Task list ID (default '@default').",
                    "default": "@default",
                },
            },
            "required": ["task_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "gtasks_batch_update_tasks",
        "description": (
            "Concurrently update multiple Google Tasks (title, due date, notes, or completion status) in one call. "
            "Ideal for bulk renaming, adding emoji category prefixes, or rescheduling many tasks."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "updates": {
                    "type": "array",
                    "description": "List of task update objects.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "task_id": {"type": "string", "description": "Google Task ID to update."},
                            "title": {"type": "string", "description": "New task title."},
                            "due": {
                                "type": "string",
                                "description": "New due date (YYYY-MM-DD) or empty string '' to clear.",
                            },
                            "notes": {"type": "string", "description": "New task notes."},
                            "completed": {
                                "type": "boolean",
                                "description": "True to mark completed, false to uncheck.",
                            },
                        },
                        "required": ["task_id"],
                        "additionalProperties": False,
                    },
                },
                "tasklist": {
                    "type": "string",
                    "description": "Task list ID (default '@default').",
                    "default": "@default",
                },
                "concurrency": {
                    "type": "integer",
                    "description": "Parallel worker threads, 1-10 (default 5).",
                    "default": 5,
                    "minimum": 1,
                    "maximum": 10,
                },
            },
            "required": ["updates"],
            "additionalProperties": False,
        },
    },
    {
        "name": "gtasks_batch_set_status",
        "description": "Concurrently check off (complete) or uncheck multiple Google Tasks by their IDs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of task IDs to update.",
                },
                "completed": {
                    "type": "boolean",
                    "description": "True to mark completed, false to mark incomplete (default true).",
                    "default": True,
                },
                "tasklist": {
                    "type": "string",
                    "description": "Task list ID (default '@default').",
                    "default": "@default",
                },
                "concurrency": {
                    "type": "integer",
                    "description": "Parallel worker threads, 1-10 (default 5).",
                    "default": 5,
                    "minimum": 1,
                    "maximum": 10,
                },
            },
            "required": ["task_ids"],
            "additionalProperties": False,
        },
    },
    {
        "name": "gtasks_delete_task",
        "description": "Permanently delete a single Google Task by ID. Confirm with the user before deleting.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "Google Task ID to delete."},
                "tasklist": {
                    "type": "string",
                    "description": "Task list ID (default '@default').",
                    "default": "@default",
                },
            },
            "required": ["task_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "gtasks_batch_delete_tasks",
        "description": "Concurrently delete multiple Google Tasks by ID. Confirm with the user before deleting.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of Google Task IDs to delete.",
                },
                "tasklist": {
                    "type": "string",
                    "description": "Task list ID (default '@default').",
                    "default": "@default",
                },
                "concurrency": {
                    "type": "integer",
                    "description": "Parallel worker threads, 1-10 (default 5).",
                    "default": 5,
                    "minimum": 1,
                    "maximum": 10,
                },
            },
            "required": ["task_ids"],
            "additionalProperties": False,
        },
    },
    {
        "name": "gtasks_clear_completed",
        "description": "Clear (hide) all completed tasks from a task list.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tasklist": {
                    "type": "string",
                    "description": "Task list ID (default '@default').",
                    "default": "@default",
                },
            },
            "additionalProperties": False,
        },
    },
]


def _compact_task(t: dict[str, Any]) -> dict[str, Any]:
    out = {
        "id": t.get("id"),
        "title": t.get("title"),
        "status": t.get("status"),
        "due": extract_due_day(t.get("due")),
    }
    if t.get("notes"):
        out["notes"] = t["notes"]
    if t.get("completed"):
        out["completed"] = t["completed"]
    if t.get("parent"):
        out["parent"] = t["parent"]
    return out


class GTasksMCPServer:
    def __init__(self, client: GoogleTasksClient | None = None) -> None:
        self.client = client or GoogleTasksClient()

    def call_tool(self, name: str, args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        try:
            if name == "gtasks_auth_status":
                return get_auth_status(), False

            if name == "gtasks_list_tasklists":
                lists = self.client.list_tasklists()
                return {
                    "count": len(lists),
                    "tasklists": [{"id": l.get("id"), "title": l.get("title")} for l in lists],
                }, False

            if name == "gtasks_create_tasklist":
                res = self.client.create_tasklist(args["title"])
                return {"id": res.get("id"), "title": res.get("title")}, False

            if name == "gtasks_list_tasks":
                tasks = self.client.list_tasks(
                    tasklist=args.get("tasklist", "@default"),
                    show_completed=bool(args.get("show_completed", True)),
                    show_hidden=bool(args.get("show_hidden", True)),
                    due_min=args.get("due_min"),
                    due_max=args.get("due_max"),
                )
                return {
                    "tasklist": args.get("tasklist", "@default"),
                    "count": len(tasks),
                    "tasks": [_compact_task(t) for t in tasks],
                }, False

            if name == "gtasks_create_task":
                res = self.client.create_task(
                    title=args["title"],
                    due=args.get("due"),
                    notes=args.get("notes"),
                    completed=bool(args.get("completed", False)),
                    tasklist=args.get("tasklist", "@default"),
                    parent=args.get("parent"),
                )
                return _compact_task(res), False

            if name == "gtasks_batch_create_tasks":
                res = self.client.batch_create_tasks(
                    tasks=args["tasks"],
                    tasklist=args.get("tasklist", "@default"),
                    deduplicate=bool(args.get("deduplicate", True)),
                    concurrency=int(args.get("concurrency", 5)),
                )
                return res, False

            if name == "gtasks_update_task":
                res = self.client.update_task(
                    task_id=args["task_id"],
                    title=args.get("title"),
                    due=args.get("due"),
                    notes=args.get("notes"),
                    completed=args.get("completed"),
                    tasklist=args.get("tasklist", "@default"),
                )
                return _compact_task(res), False

            if name == "gtasks_batch_update_tasks":
                res = self.client.batch_update_tasks(
                    updates=args["updates"],
                    tasklist=args.get("tasklist", "@default"),
                    concurrency=int(args.get("concurrency", 5)),
                )
                return res, False

            if name == "gtasks_batch_set_status":
                res = self.client.batch_set_status(
                    task_ids=args["task_ids"],
                    completed=bool(args.get("completed", True)),
                    tasklist=args.get("tasklist", "@default"),
                    concurrency=int(args.get("concurrency", 5)),
                )
                return res, False

            if name == "gtasks_delete_task":
                res = self.client.delete_task(
                    task_id=args["task_id"],
                    tasklist=args.get("tasklist", "@default"),
                )
                return res, False

            if name == "gtasks_batch_delete_tasks":
                res = self.client.batch_delete_tasks(
                    task_ids=args["task_ids"],
                    tasklist=args.get("tasklist", "@default"),
                    concurrency=int(args.get("concurrency", 5)),
                )
                return res, False

            if name == "gtasks_clear_completed":
                res = self.client.clear_completed(tasklist=args.get("tasklist", "@default"))
                return res, False

            return {"error": f"Unknown tool: {name}"}, True

        except (AuthError, GoogleTasksError, ValueError, KeyError) as exc:
            return {"error": str(exc)}, True
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            return {"error": f"Internal error: {exc}"}, True

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}

        # Notifications have no id and expect no response.
        if req_id is None:
            return None

        if method == "initialize":
            client_proto = params.get("protocolVersion", "2025-03-26")
            negotiated = client_proto if client_proto in SUPPORTED_PROTOCOL_VERSIONS else "2025-03-26"
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": negotiated,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": SERVER_INFO,
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

        if method == "tools/call":
            tool_name = params.get("name", "")
            tool_args = params.get("arguments") or {}
            payload, is_err = self.call_tool(tool_name, tool_args)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(payload, ensure_ascii=False, indent=2),
                        }
                    ],
                    "isError": is_err,
                },
            }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }


def _read_message(stream: Any) -> tuple[dict[str, Any] | None, str]:
    """Read one JSON-RPC message. Returns (msg, framing) where framing is 'jsonl' or 'lsp'."""
    while True:
        line = stream.readline()
        if not line:
            return None, "jsonl"
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith(b"content-length:"):
            length = int(stripped.split(b":", 1)[1].strip())
            # Drain remaining headers until blank line
            while True:
                hdr = stream.readline()
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break
            body = stream.read(length)
            return json.loads(body.decode("utf-8")), "lsp"
        return json.loads(stripped.decode("utf-8")), "jsonl"


def _write_message(stream: Any, payload: dict[str, Any], framing: str) -> None:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if framing == "lsp":
        header = f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii")
        stream.write(header + raw)
    else:
        stream.write(raw + b"\n")
    stream.flush()


def main() -> int:
    server = GTasksMCPServer()
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    while True:
        try:
            msg, framing = _read_message(stdin)
        except Exception as exc:
            print(f"[gtasks-mcp] failed to parse message: {exc}", file=sys.stderr)
            continue
        if msg is None:
            break
        resp = server.handle_message(msg)
        if resp is not None:
            _write_message(stdout, resp, framing)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
