# Changelog

All notable changes to this project will be documented in this file.

## [0.1.1] - 2026-12-08

### Added
- Cross-platform GitHub Actions CI workflow (Ubuntu, macOS, Windows).
- Explicit `license`, `keywords`, and `mcp-integrations` secondary category metadata for AGY Market catalog indexing.

## [0.1.0] - 2026-12-08

### Added
- Zero-dependency Google Tasks MCP stdio server (`src/mcp_server.py`) exposing 12 `gtasks_*` tools.
- Concurrent batch engine (`src/client.py`) supporting `batch_create_tasks` (with automatic `(title, due_date)` deduplication), `batch_update_tasks`, `batch_set_status`, and `batch_delete_tasks`, plus HTTP 429/5xx exponential backoff retries.
- OAuth 2.0 Desktop App + PKCE (`S256`) loopback authentication (`src/auth.py`) with private `0600` credential/token storage outside the repo and automatic macOS/Linux system CA root fallback.
- Standalone CLI (`src/cli.py`), Antigravity Agent Skill (`skills/gtasks/SKILL.md`), bilingual READMEs, and automated unit + MCP stdio integration tests (`tests/test_gtasks.py`).
