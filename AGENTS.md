# AGENTS.md — Codex Engineering Guide for `momontum/office` (`v5.8.0` Windows candidate, P1–P419)

This repository contains the complete **Windows 10 x64 Desktop Operations & Maintenance Workbench (`momontum/office`)**, its **200-endpoint LAN Governance & Streamable HTTP MCP Core Server**, its **Zero-Install LAN Read-Only Web Dashboard (`/dashboard`)**, and historical ArkTS/ArkUI compatibility sources. **Only Windows desktop is an active deliverable; do not develop/build HarmonyOS or block Windows release on mobile validation.**

Before making any edits, read this file and `docs/CODEX_MASTER_HANDOVER.md`.

---

## 1. Quick Verification Commands (Run Before & After Every Change)

```bash
# 1. Zero-dependency full offline gatekeeper (558 matrix cases + 154 smoke checks = 712 live checks)
python scripts/run_all_tests_offline.py

# 2. Independent subprocess --headless daemon launch & SQLite bootstrap probe
python scripts/verify_headless_launch.py

# 3. Full pytest suite (requires pytest installed; including first-run and support bundle checks)
pytest

# 4. Syntax preflight across all Python modules
python -m compileall -q .

# 5. Re-generate performance SLA baseline & SHA-256 release manifests after editing files
python scripts/generate_perf_baseline.py
python scripts/generate_release_manifest.py
```

Windows packaging & verification:
```powershell
pyinstaller --clean --noconfirm packaging/momontum_office.spec
pwsh ./scripts/verify_windows_exe.ps1 -ExePath dist/MomontumOpsWorkbench.exe -Port 18765
# Inno Setup 6 installer (Windows CI release gate):
iscc packaging\momontum_office_setup.iss
```

---

## 2. Hard Architectural Invariants (DO NOT VIOLATE)

1. **Non-Reentrant SQLite Lock (`OpsRepository._lock`)**:
   - `OpsRepository._lock` is a standard `threading.Lock()` (NOT `RLock`).
   - **NEVER** acquire `self._lock` inside a helper or HTTP route and then call another `OpsRepository` method, `self.server.notifier.list_channels()`, `RunbookWorkflowEngine.execute()`, or `generate_ops_digest_markdown()` that also acquires `_lock`. Doing so causes immediate deadlock.
   - Always compose multi-query operations either inside a single `with self._lock:` block calling pure SQLite functions `(conn, ...)`, or release the lock before invoking higher-level services.

2. **Camera Ledger "Remark-Last" Rule (`备注` 置尾强约束)**:
   - In `ledger_import_service.py` and Excel/CSV templates, custom extension fields (`custom_attrs_json`) MUST be inserted BEFORE the final `备注` column. `备注` MUST always remain the last column.

3. **200-Endpoint Governance Contract Synchronization**:
   - Every REST endpoint MUST be declared in `governance_catalog.py` (`GOVERNANCE_ENDPOINTS`).
   - `EndpointContract` uses field name `domain` (NOT `category`).
   - When adding endpoints, you MUST update ALL of the following in sync:
     1. `governance_catalog.py` (`GOVERNANCE_ENDPOINTS` + description count)
     2. `mcp_http_server.py` (route handler + `SERVER_VERSION` + internal smoke catalog count check)
     3. `tests/test_p221_p225_full_45_endpoints.py` (provide valid body/path params for any non-GET or parameterized path)
     4. `tests/test_p241_p248_244_milestone_matrix.py` (update expected count in `get_governance_summary` assertion + payload for any non-GET/parameterized path)
     5. `smoke_gatekeeper.py` (update endpoint count, MCP tool count, schema version assertions, and append new check tuple right before the closing `):` of `for name, fn in (`)
     6. `packaging/momontum_office.spec` (`hiddenimports` for every newly added `.py` module)
     7. `upgrade_preflight.py`, `desktop/main_app.py`, `web_dashboard.py`, `milestone_signoff.py`, `pyproject.toml`, `packaging/momontum_office_setup.iss`, `.github/workflows/build-windows-exe.yml`, `scripts/generate_release_manifest.py`, `scripts/generate_perf_baseline.py`
     8. Re-run `scripts/generate_release_manifest.py` so `SHA256SUMS.txt` and `release_manifest.json` match the workspace (verified by `ga_release_manifest_sha256_verify` in `smoke_gatekeeper.py`).

4. **SQLite Schema Migrations (`schema_migrator.py`)**:
   - Never mutate existing migration functions `#1`–`#24`.
   - Always append new schema changes as `(25, "025_...", _m025_...)` using idempotent DDL (`CREATE TABLE IF NOT EXISTS`, `CREATE INDEX IF NOT EXISTS`, `INSERT OR IGNORE`).

5. **Security & Offline-First Principles**:
   - Keep core backend dependencies strictly Python 3.10+ standard library (optional `PySide6`, `openpyxl`, `cryptography` only where guarded by graceful fallback).
   - Never weaken `SecurityPolicy` (LAN CIDR allowlist, DNS Rebinding `Origin`/`Host` guard, payload size limit, security headers, SSRF checks in `multi_node_aggregator.py` and `outbound_notifier.py`).
   - Never log plaintext passwords, Bearer tokens, or sync passphrases.
   - All new MCP tools exposed over `POST /mcp` MUST remain read-only unless explicitly designed with admin Bearer enforcement.

6. **Clean Shutdown of Background Threads**:
   - Any new daemon scheduler MUST be stopped in `OpsGovernanceHttpServer.server_close()` and registered in `scheduler_orchestrator.py` and `GET /api/v1/system/schedulers`.

---

## 3. Repository Layout Map

- **Core HTTP + MCP Server**: `mcp_http_server.py` (200 REST routes, 38 MCP tools, 5 resources, 3 prompts, 5 daemon schedulers)
- **API Contract & OpenAPI 3.1.0**: `governance_catalog.py`, `docs/openapi_v5_7_0.json`
- **Database Migrations (24 steps, 33 tables)**: `schema_migrator.py`
- **Domain Services (74 root Python modules)**: see `docs/CODEX_MASTER_HANDOVER.md` Section 3
- **Windows 10 x64 PySide6 Desktop App (10 tabs)**: `desktop/main_app.py`, `desktop/ops_dashboard_widgets.py`, `desktop/app_config.py`, `desktop/win_autostart.py`
- **Zero-Install Web Dashboard (`/dashboard`)**: `web_dashboard.py`
- **Historical HarmonyOS compatibility source (retained, not an active deliverable)**: `harmonyos/entry/src/main/ets/`
- **Automated Verification & Release Tooling**: `smoke_gatekeeper.py`, `scripts/run_all_tests_offline.py`, `scripts/verify_headless_launch.py`, `scripts/verify_windows_exe.ps1`, `scripts/generate_perf_baseline.py`, `scripts/generate_release_manifest.py`
- **Tests (including 40 milestone suites)**: `tests/test_p206_p210_*.py` through `tests/test_p406_p410_*.py`
- **Packaging & CI**: `packaging/momontum_office.spec`, `packaging/momontum_office_setup.iss`, `scripts/manage_windows_service.ps1`, `.github/workflows/build-windows-exe.yml`

---

## 4. Local account setup (RBAC)

- 首次在桌面端设置管理员密码，或运行 `python -m desktop.main_app --init-admin`。其他账号由管理员创建。测试账号仅在隔离的测试数据库中随机生成。

---

## 5. Recommended Next Development Backlog (`v5.8.0` / P411+)

See `docs/CODEX_MASTER_HANDOVER.md` Section 9 for detailed task specifications ready for autonomous Codex execution.
