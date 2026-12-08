"""Zero-dependency Google Tasks REST API v1 client with concurrent batch engine."""

from __future__ import annotations

import concurrent.futures
import datetime
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

from auth import AuthError, build_ssl_context, get_valid_access_token

DEFAULT_API_BASE = "https://tasks.googleapis.com/tasks/v1"
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


class GoogleTasksError(RuntimeError):
    """Raised when a Google Tasks API request fails."""

    def __init__(self, message: str, status_code: int | None = None, body: str = "") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.body = body


def normalize_due_date(due: str | None) -> str | None:
    """Normalize YYYY-MM-DD or RFC3339 date strings into Google Tasks RFC3339 UTC midnight."""
    if due is None:
        return None
    text = due.strip()
    if not text:
        return None
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        # Validate calendar date
        datetime.date.fromisoformat(text)
        return f"{text}T00:00:00.000Z"
    # Validate RFC3339-like timestamp (handle trailing Z)
    iso_check = text[:-1] + "+00:00" if text.endswith("Z") else text
    dt = datetime.datetime.fromisoformat(iso_check)
    return f"{dt.date().isoformat()}T00:00:00.000Z"


def extract_due_day(due: str | None) -> str:
    """Extract YYYY-MM-DD prefix from a Google Tasks due timestamp (or empty string)."""
    if not due:
        return ""
    return due.strip()[:10]


class GoogleTasksClient:
    """Thread-safe Google Tasks API v1 client using Python standard library only."""

    def __init__(
        self,
        api_base: str | None = None,
        token_provider: Callable[[bool], str] | None = None,
        timeout: float = 20.0,
        max_retries: int = 3,
    ) -> None:
        self.api_base = (api_base or os.environ.get("GTASKS_API_BASE") or DEFAULT_API_BASE).rstrip("/")
        self._token_provider = token_provider or get_valid_access_token
        self.timeout = timeout
        self.max_retries = max_retries
        self._ssl_context = build_ssl_context()

    def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{self.api_base}{path}"
        if params:
            filtered = {
                k: ("true" if v is True else "false" if v is False else str(v))
                for k, v in params.items()
                if v is not None
            }
            if filtered:
                url = f"{url}?{urllib.parse.urlencode(filtered)}"

        payload = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        force_refresh = False

        parsed_host = urllib.parse.urlparse(url).hostname
        is_loopback = parsed_host in ("127.0.0.1", "localhost", "::1")
        opener = (
            urllib.request.build_opener(urllib.request.ProxyHandler({}))
            if is_loopback
            else urllib.request.build_opener(urllib.request.HTTPSHandler(context=self._ssl_context))
        )

        for attempt in range(self.max_retries + 1):
            token = self._token_provider(force_refresh)
            force_refresh = False
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
            }
            if payload is not None:
                headers["Content-Type"] = "application/json; charset=utf-8"

            req = urllib.request.Request(url, data=payload, headers=headers, method=method)
            try:
                with opener.open(req, timeout=self.timeout) as resp:
                    raw = resp.read().decode("utf-8").strip()
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="replace")
                status_code = exc.code
                exc.close()
                if status_code == 401 and attempt == 0:
                    force_refresh = True
                    continue
                if status_code in RETRYABLE_STATUS_CODES and attempt < self.max_retries:
                    time.sleep(0.5 * (2**attempt))
                    continue
                raise GoogleTasksError(
                    f"Google Tasks API error ({method} {path} -> HTTP {status_code}): {err_body}",
                    status_code=status_code,
                    body=err_body,
                ) from exc
            except urllib.error.URLError as exc:
                if attempt < self.max_retries:
                    time.sleep(0.5 * (2**attempt))
                    continue
                raise GoogleTasksError(f"Network error ({method} {path}): {exc}") from exc

        raise GoogleTasksError(f"Request exhausted retries ({method} {path})")

    # --- Task Lists ---

    def list_tasklists(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            resp = self._request(
                "GET",
                "/users/@me/lists",
                params={"maxResults": 100, "pageToken": page_token},
            )
            items.extend(resp.get("items", []))
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        return items

    def create_tasklist(self, title: str) -> dict[str, Any]:
        if not title or not title.strip():
            raise ValueError("Task list title must not be empty.")
        return self._request("POST", "/users/@me/lists", body={"title": title.strip()})

    # --- Tasks ---

    def list_tasks(
        self,
        tasklist: str = "@default",
        show_completed: bool = True,
        show_hidden: bool = True,
        due_min: str | None = None,
        due_max: str | None = None,
    ) -> list[dict[str, Any]]:
        tl = urllib.parse.quote(tasklist, safe="@")
        items: list[dict[str, Any]] = []
        page_token: str | None = None
        norm_min = normalize_due_date(due_min) if due_min else None
        norm_max = normalize_due_date(due_max) if due_max else None
        while True:
            resp = self._request(
                "GET",
                f"/lists/{tl}/tasks",
                params={
                    "maxResults": 100,
                    "showCompleted": show_completed,
                    "showHidden": show_hidden,
                    "dueMin": norm_min,
                    "dueMax": norm_max,
                    "pageToken": page_token,
                },
            )
            items.extend(resp.get("items", []))
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        return items

    def create_task(
        self,
        title: str,
        due: str | None = None,
        notes: str | None = None,
        completed: bool = False,
        tasklist: str = "@default",
        parent: str | None = None,
    ) -> dict[str, Any]:
        if not title or not title.strip():
            raise ValueError("Task title must not be empty.")
        tl = urllib.parse.quote(tasklist, safe="@")
        body: dict[str, Any] = {"title": title.strip()}
        if notes is not None:
            body["notes"] = notes
        norm_due = normalize_due_date(due)
        if norm_due:
            body["due"] = norm_due
        if completed:
            body["status"] = "completed"

        params = {"parent": parent} if parent else None
        created = self._request("POST", f"/lists/{tl}/tasks", params=params, body=body)

        # Ensure completed status is applied even if the API ignores status on insert.
        if completed and created.get("status") != "completed" and created.get("id"):
            created = self.update_task(
                task_id=created["id"],
                completed=True,
                tasklist=tasklist,
            )
        return created

    def update_task(
        self,
        task_id: str,
        title: str | None = None,
        due: str | None = None,
        notes: str | None = None,
        completed: bool | None = None,
        tasklist: str = "@default",
    ) -> dict[str, Any]:
        tl = urllib.parse.quote(tasklist, safe="@")
        tid = urllib.parse.quote(task_id, safe="")
        body: dict[str, Any] = {}
        if title is not None:
            body["title"] = title.strip()
        if notes is not None:
            body["notes"] = notes
        if due is not None:
            body["due"] = normalize_due_date(due) if due.strip() else None
        if completed is not None:
            if completed:
                body["status"] = "completed"
            else:
                body["status"] = "needsAction"
                body["completed"] = None
        if not body:
            raise ValueError("At least one field (title, due, notes, completed) must be provided.")
        return self._request("PATCH", f"/lists/{tl}/tasks/{tid}", body=body)

    def delete_task(self, task_id: str, tasklist: str = "@default") -> dict[str, Any]:
        tl = urllib.parse.quote(tasklist, safe="@")
        tid = urllib.parse.quote(task_id, safe="")
        self._request("DELETE", f"/lists/{tl}/tasks/{tid}")
        return {"deleted": True, "id": task_id, "tasklist": tasklist}

    def clear_completed(self, tasklist: str = "@default") -> dict[str, Any]:
        tl = urllib.parse.quote(tasklist, safe="@")
        self._request("POST", f"/lists/{tl}/clear")
        return {"cleared": True, "tasklist": tasklist}

    # --- Concurrent Batch Operations ---

    def batch_create_tasks(
        self,
        tasks: list[dict[str, Any]],
        tasklist: str = "@default",
        deduplicate: bool = True,
        concurrency: int = 5,
    ) -> dict[str, Any]:
        """Concurrently create many tasks with optional (title, due_day) deduplication."""
        if not tasks:
            return {"created": [], "skipped": [], "failed": [], "summary": {"created": 0, "skipped": 0, "failed": 0}}

        existing_keys: set[tuple[str, str]] = set()
        if deduplicate:
            existing = self.list_tasks(tasklist=tasklist, show_completed=True, show_hidden=True)
            for item in existing:
                existing_keys.add((str(item.get("title", "")).strip(), extract_due_day(item.get("due"))))

        to_create: list[tuple[int, dict[str, Any]]] = []
        skipped: list[dict[str, Any]] = []
        seen_in_batch: set[tuple[str, str]] = set()

        for idx, raw in enumerate(tasks):
            title = str(raw.get("title", "")).strip()
            due_raw = raw.get("due")
            norm_due = normalize_due_date(due_raw) if due_raw else None
            due_day = extract_due_day(norm_due)
            key = (title, due_day)
            if deduplicate and (key in existing_keys or key in seen_in_batch):
                skipped.append({"index": idx, "title": title, "due": due_day, "reason": "duplicate"})
                continue
            seen_in_batch.add(key)
            to_create.append(
                (
                    idx,
                    {
                        "title": title,
                        "due": norm_due,
                        "notes": raw.get("notes"),
                        "completed": bool(raw.get("completed", False)),
                        "parent": raw.get("parent"),
                    },
                )
            )

        created: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        workers = max(1, min(int(concurrency), 10, len(to_create) or 1))

        def _worker(pair: tuple[int, dict[str, Any]]) -> tuple[int, dict[str, Any] | None, str | None]:
            idx, item = pair
            try:
                res = self.create_task(
                    title=item["title"],
                    due=item["due"],
                    notes=item["notes"],
                    completed=item["completed"],
                    tasklist=tasklist,
                    parent=item["parent"],
                )
                return idx, res, None
            except Exception as exc:
                return idx, None, str(exc)

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for idx, res, err in pool.map(_worker, to_create):
                if err is not None:
                    failed.append({"index": idx, "title": tasks[idx].get("title"), "error": err})
                elif res is not None:
                    created.append(
                        {
                            "index": idx,
                            "id": res.get("id"),
                            "title": res.get("title"),
                            "due": extract_due_day(res.get("due")),
                            "status": res.get("status"),
                        }
                    )

        created.sort(key=lambda x: x["index"])
        failed.sort(key=lambda x: x["index"])
        return {
            "tasklist": tasklist,
            "summary": {
                "requested": len(tasks),
                "created": len(created),
                "skipped": len(skipped),
                "failed": len(failed),
            },
            "created": created,
            "skipped": skipped,
            "failed": failed,
        }

    def batch_set_status(
        self,
        task_ids: list[str],
        completed: bool = True,
        tasklist: str = "@default",
        concurrency: int = 5,
    ) -> dict[str, Any]:
        """Concurrently mark multiple tasks completed or uncompleted."""
        updated: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        workers = max(1, min(int(concurrency), 10, len(task_ids) or 1))

        def _worker(tid: str) -> tuple[str, dict[str, Any] | None, str | None]:
            try:
                res = self.update_task(task_id=tid, completed=completed, tasklist=tasklist)
                return tid, res, None
            except Exception as exc:
                return tid, None, str(exc)

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for tid, res, err in pool.map(_worker, task_ids):
                if err is not None:
                    failed.append({"id": tid, "error": err})
                elif res is not None:
                    updated.append(
                        {
                            "id": res.get("id"),
                            "title": res.get("title"),
                            "status": res.get("status"),
                            "due": extract_due_day(res.get("due")),
                        }
                    )

        return {
            "tasklist": tasklist,
            "completed": completed,
            "summary": {"requested": len(task_ids), "updated": len(updated), "failed": len(failed)},
            "updated": updated,
            "failed": failed,
        }

    def batch_update_tasks(
        self,
        updates: list[dict[str, Any]],
        tasklist: str = "@default",
        concurrency: int = 5,
    ) -> dict[str, Any]:
        """Concurrently update title, due date, notes, or completion status for many tasks."""
        if not updates:
            return {"tasklist": tasklist, "summary": {"requested": 0, "updated": 0, "failed": 0}, "updated": [], "failed": []}

        updated: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        workers = max(1, min(int(concurrency), 10, len(updates) or 1))

        def _worker(pair: tuple[int, dict[str, Any]]) -> tuple[int, dict[str, Any] | None, str | None]:
            idx, item = pair
            tid = str(item.get("task_id") or item.get("id") or "").strip()
            if not tid:
                return idx, None, "Missing task_id"
            try:
                res = self.update_task(
                    task_id=tid,
                    title=item.get("title"),
                    due=item.get("due"),
                    notes=item.get("notes"),
                    completed=item.get("completed"),
                    tasklist=tasklist,
                )
                return idx, res, None
            except Exception as exc:
                return idx, None, str(exc)

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for idx, res, err in pool.map(_worker, enumerate(updates)):
                if err is not None:
                    failed.append({"index": idx, "id": updates[idx].get("task_id") or updates[idx].get("id"), "error": err})
                elif res is not None:
                    updated.append(
                        {
                            "index": idx,
                            "id": res.get("id"),
                            "title": res.get("title"),
                            "due": extract_due_day(res.get("due")),
                            "status": res.get("status"),
                        }
                    )

        updated.sort(key=lambda x: x["index"])
        failed.sort(key=lambda x: x["index"])
        return {
            "tasklist": tasklist,
            "summary": {"requested": len(updates), "updated": len(updated), "failed": len(failed)},
            "updated": updated,
            "failed": failed,
        }

    def batch_delete_tasks(
        self,
        task_ids: list[str],
        tasklist: str = "@default",
        concurrency: int = 5,
    ) -> dict[str, Any]:
        """Concurrently delete multiple tasks by ID."""
        deleted: list[str] = []
        failed: list[dict[str, Any]] = []
        workers = max(1, min(int(concurrency), 10, len(task_ids) or 1))

        def _worker(tid: str) -> tuple[str, str | None]:
            try:
                self.delete_task(task_id=tid, tasklist=tasklist)
                return tid, None
            except Exception as exc:
                return tid, str(exc)

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for tid, err in pool.map(_worker, task_ids):
                if err is not None:
                    failed.append({"id": tid, "error": err})
                else:
                    deleted.append(tid)

        return {
            "tasklist": tasklist,
            "summary": {"requested": len(task_ids), "deleted": len(deleted), "failed": len(failed)},
            "deleted": deleted,
            "failed": failed,
        }


__all__ = [
    "AuthError",
    "GoogleTasksClient",
    "GoogleTasksError",
    "extract_due_day",
    "normalize_due_date",
]
