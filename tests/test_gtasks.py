"""Automated unit and end-to-end tests for the zero-dependency gtasks plugin."""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
sys.path.insert(0, str(SRC_DIR))

from auth import (  # noqa: E402
    AuthError,
    generate_pkce_pair,
    get_auth_status,
    import_credentials_file,
)
from client import GoogleTasksClient, extract_due_day, normalize_due_date  # noqa: E402


class MockGoogleTasksServer:
    """In-memory HTTP server mocking Google Tasks API v1 (including 429 simulation)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.lists: dict[str, dict[str, Any]] = {
            "@default": {"id": "@default", "title": "My Tasks"},
        }
        self.tasks: dict[str, dict[str, dict[str, Any]]] = {"@default": {}}
        self.next_id = 1
        self.fail_next_429 = 0
        self.ignore_status_on_insert = True

        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _send(self, code: int, payload: Any = None) -> None:
                raw = b"" if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                if raw:
                    self.wfile.write(raw)

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0:
                    return {}
                return json.loads(self.rfile.read(length).decode("utf-8"))

            def _check_auth(self) -> bool:
                if self.headers.get("Authorization") != "Bearer test-token":
                    self._send(401, {"error": {"code": 401, "message": "Invalid token"}})
                    return False
                with parent.lock:
                    if parent.fail_next_429 > 0:
                        parent.fail_next_429 -= 1
                        self._send(429, {"error": {"code": 429, "message": "Rate limit"}})
                        return False
                return True

            def do_GET(self) -> None:  # noqa: N802
                if not self._check_auth():
                    return
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path == "/tasks/v1/users/@me/lists":
                    with parent.lock:
                        self._send(200, {"items": list(parent.lists.values())})
                    return
                if parsed.path.startswith("/tasks/v1/lists/") and parsed.path.endswith("/tasks"):
                    tl = urllib.parse.unquote(parsed.path.split("/")[4])
                    with parent.lock:
                        items = list(parent.tasks.get(tl, {}).values())
                    self._send(200, {"items": items})
                    return
                self._send(404, {"error": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                if not self._check_auth():
                    return
                parsed = urllib.parse.urlparse(self.path)
                body = self._read_json()
                if parsed.path == "/tasks/v1/users/@me/lists":
                    with parent.lock:
                        lid = f"list-{parent.next_id}"
                        parent.next_id += 1
                        item = {"id": lid, "title": body["title"]}
                        parent.lists[lid] = item
                        parent.tasks[lid] = {}
                    self._send(200, item)
                    return
                if parsed.path.startswith("/tasks/v1/lists/") and parsed.path.endswith("/tasks"):
                    tl = urllib.parse.unquote(parsed.path.split("/")[4])
                    with parent.lock:
                        tid = f"task-{parent.next_id}"
                        parent.next_id += 1
                        status = "needsAction" if parent.ignore_status_on_insert else body.get("status", "needsAction")
                        task = {
                            "id": tid,
                            "title": body["title"],
                            "status": status,
                        }
                        if "due" in body:
                            task["due"] = body["due"]
                        if "notes" in body:
                            task["notes"] = body["notes"]
                        parent.tasks.setdefault(tl, {})[tid] = task
                    self._send(200, task)
                    return
                if parsed.path.startswith("/tasks/v1/lists/") and parsed.path.endswith("/clear"):
                    tl = urllib.parse.unquote(parsed.path.split("/")[4])
                    with parent.lock:
                        parent.tasks[tl] = {
                            k: v for k, v in parent.tasks.get(tl, {}).items() if v.get("status") != "completed"
                        }
                    self._send(204, None)
                    return
                self._send(404, {"error": "not found"})

            def do_PATCH(self) -> None:  # noqa: N802
                if not self._check_auth():
                    return
                parsed = urllib.parse.urlparse(self.path)
                parts = parsed.path.split("/")
                if len(parts) == 7 and parts[3] == "lists" and parts[5] == "tasks":
                    tl = urllib.parse.unquote(parts[4])
                    tid = urllib.parse.unquote(parts[6])
                    body = self._read_json()
                    with parent.lock:
                        task = parent.tasks.get(tl, {}).get(tid)
                        if not task:
                            self._send(404, {"error": "task not found"})
                            return
                        task.update(body)
                        if body.get("status") == "completed":
                            task["completed"] = "2026-12-08T00:00:00.000Z"
                        elif body.get("status") == "needsAction":
                            task.pop("completed", None)
                        updated = dict(task)
                    self._send(200, updated)
                    return
                self._send(404, {"error": "not found"})

            def do_DELETE(self) -> None:  # noqa: N802
                if not self._check_auth():
                    return
                parsed = urllib.parse.urlparse(self.path)
                parts = parsed.path.split("/")
                if len(parts) == 7 and parts[3] == "lists" and parts[5] == "tasks":
                    tl = urllib.parse.unquote(parts[4])
                    tid = urllib.parse.unquote(parts[6])
                    with parent.lock:
                        if tid not in parent.tasks.get(tl, {}):
                            self._send(404, {"error": "not found"})
                            return
                        del parent.tasks[tl][tid]
                    self._send(204, None)
                    return
                self._send(404, {"error": "not found"})

            def log_message(self, fmt: str, *args: Any) -> None:
                return

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self.httpd.server_address[1]}/tasks/v1"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class TestGTasksCore(unittest.TestCase):
    def setUp(self) -> None:
        self.mock = MockGoogleTasksServer()
        self.client = GoogleTasksClient(
            api_base=self.mock.base_url,
            token_provider=lambda _force: "test-token",
            max_retries=3,
        )

    def tearDown(self) -> None:
        self.mock.close()

    def test_date_normalization(self) -> None:
        self.assertEqual(normalize_due_date("2026-12-08"), "2026-12-08T00:00:00.000Z")
        self.assertEqual(normalize_due_date("2026-12-08T09:30:00+09:00"), "2026-12-08T00:00:00.000Z")
        self.assertIsNone(normalize_due_date(""))
        self.assertIsNone(normalize_due_date(None))
        self.assertEqual(extract_due_day("2026-12-08T00:00:00.000Z"), "2026-12-08")
        with self.assertRaises(ValueError):
            normalize_due_date("2026-02-30")

    def test_pkce_s256(self) -> None:
        verifier, challenge = generate_pkce_pair()
        expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
        self.assertEqual(challenge, expected)
        self.assertGreaterEqual(len(verifier), 43)

    def test_ssl_context_loads_ca_without_env(self) -> None:
        from auth import build_ssl_context

        old_ca = os.environ.pop("SSL_CERT_FILE", None)
        try:
            ctx = build_ssl_context()
            self.assertGreater(len(ctx.get_ca_certs()), 0)
        finally:
            if old_ca is not None:
                os.environ["SSL_CERT_FILE"] = old_ca

    def test_credentials_import_and_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old_cfg = os.environ.get("GTASKS_CONFIG_DIR")
            os.environ["GTASKS_CONFIG_DIR"] = tmp
            try:
                src_good = Path(tmp) / "downloaded.json"
                src_good.write_text(
                    json.dumps({"installed": {"client_id": "abc.apps.googleusercontent.com", "client_secret": "xyz"}}),
                    encoding="utf-8",
                )
                dest = import_credentials_file(src_good)
                self.assertTrue(dest.is_file())
                if os.name != "nt":
                    self.assertEqual(oct(dest.stat().st_mode & 0o777), "0o600")
                status = get_auth_status()
                self.assertTrue(status["credentials_present"])
                self.assertFalse(status["ready"])

                src_bad = Path(tmp) / "bad.json"
                src_bad.write_text(json.dumps({"installed": {}}), encoding="utf-8")
                with self.assertRaises(AuthError):
                    import_credentials_file(src_bad)
            finally:
                if old_cfg is None:
                    os.environ.pop("GTASKS_CONFIG_DIR", None)
                else:
                    os.environ["GTASKS_CONFIG_DIR"] = old_cfg

    def test_batch_create_dedup_and_completed_patch(self) -> None:
        batch = [
            {"title": f"任务-{i}", "due": f"2026-12-{(i % 28) + 1:02d}", "completed": (i % 2 == 0)}
            for i in range(45)
        ]
        res1 = self.client.batch_create_tasks(batch, deduplicate=True, concurrency=6)
        self.assertEqual(res1["summary"]["created"], 45)
        self.assertEqual(res1["summary"]["skipped"], 0)
        self.assertEqual(res1["summary"]["failed"], 0)

        # Verify completed fallback PATCH actually marked even-indexed tasks completed
        completed_count = sum(1 for item in res1["created"] if item["status"] == "completed")
        self.assertEqual(completed_count, 23)

        # Re-run same batch with deduplicate=True -> all 45 skipped!
        res2 = self.client.batch_create_tasks(batch, deduplicate=True, concurrency=6)
        self.assertEqual(res2["summary"]["created"], 0)
        self.assertEqual(res2["summary"]["skipped"], 45)

    def test_retry_on_429(self) -> None:
        self.mock.fail_next_429 = 2
        created = self.client.create_task(title="Retry Task", due="2026-12-10")
        self.assertEqual(created["title"], "Retry Task")
        self.assertEqual(self.mock.fail_next_429, 0)

    def test_batch_status_and_delete(self) -> None:
        r = self.client.batch_create_tasks(
            [{"title": "A", "due": "2026-12-08"}, {"title": "B", "due": "2026-12-09"}]
        )
        ids = [x["id"] for x in r["created"]]
        upd = self.client.batch_update_tasks(
            [
                {"task_id": ids[0], "title": "🔵 A"},
                {"task_id": ids[1], "title": "🟡 B", "due": "2026-12-10"},
            ]
        )
        self.assertEqual(upd["summary"]["updated"], 2)
        self.assertEqual(upd["updated"][0]["title"], "🔵 A")
        self.assertEqual(upd["updated"][1]["due"], "2026-12-10")

        done = self.client.batch_set_status(ids, completed=True)
        self.assertEqual(done["summary"]["updated"], 2)
        self.assertTrue(all(x["status"] == "completed" for x in done["updated"]))

        deleted = self.client.batch_delete_tasks(ids)
        self.assertEqual(deleted["summary"]["deleted"], 2)
        self.assertEqual(len(self.client.list_tasks()), 0)

    def test_mcp_stdio_end_to_end(self) -> None:
        env = os.environ.copy()
        env["GTASKS_API_BASE"] = self.mock.base_url
        env["GTASKS_ACCESS_TOKEN"] = "test-token"

        proc = subprocess.Popen(
            [sys.executable, "-u", str(SRC_DIR / "mcp_server.py")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        assert proc.stdin and proc.stdout

        def rpc(req: dict[str, Any]) -> dict[str, Any]:
            proc.stdin.write((json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8"))
            proc.stdin.flush()
            line = proc.stdout.readline().decode("utf-8")
            return json.loads(line)

        try:
            init_resp = rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}})
            self.assertEqual(init_resp["result"]["serverInfo"]["name"], "gtasks")

            # Send notification (no response expected)
            proc.stdin.write((json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n").encode("utf-8"))
            proc.stdin.flush()

            tools_resp = rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
            self.assertIn("gtasks_batch_create_tasks", tool_names)
            self.assertIn("gtasks_batch_set_status", tool_names)

            call_resp = rpc(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "gtasks_batch_create_tasks",
                        "arguments": {
                            "tasks": [
                                {"title": "Prepare weekly report", "due": "2026-12-08", "completed": False},
                                {"title": "Language practice", "due": "2026-12-02", "completed": True},
                            ]
                        },
                    },
                }
            )
            self.assertFalse(call_resp["result"]["isError"])
            payload = json.loads(call_resp["result"]["content"][0]["text"])
            self.assertEqual(payload["summary"]["created"], 2)
        finally:
            proc.stdin.close()
            proc.wait(timeout=5)
            stderr_out = proc.stderr.read().decode("utf-8") if proc.stderr else ""
            proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
            self.assertEqual(proc.returncode, 0, f"MCP server exited non-zero: {stderr_out}")

    def test_cli_batch_create_stdin(self) -> None:
        env = os.environ.copy()
        env["GTASKS_API_BASE"] = self.mock.base_url
        env["GTASKS_ACCESS_TOKEN"] = "test-token"
        proc = subprocess.run(
            [sys.executable, str(SRC_DIR / "cli.py"), "batch-create", "-"],
            input=json.dumps([{"title": "Book train ticket", "due": "2026-12-10"}]),
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["summary"]["created"], 1)


if __name__ == "__main__":
    unittest.main()
