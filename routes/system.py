"""HTTP system handlers. Called only after the central request guard."""
from __future__ import annotations

from admin_auth import AccountLockedError
from chunked_backup_service import build_chunked_backup_archive
from chunked_backup_service import reassemble_and_verify_chunked_archive
from chunked_resume_service import inspect_chunk_manifest
from chunked_resume_service import repair_and_reassemble_chunks
from chunked_state_store import list_chunk_resume_states
from chunked_state_store import record_chunk_resume_state
from desktop.app_config import ConfigStore
from governance_catalog import export_openapi_spec
from governance_catalog import list_catalog_dicts
from governance_catalog import validate_catalog
from milestone_signoff import build_200_endpoints_signoff
from milestone_signoff import build_endpoint_stats
from milestone_signoff import build_full_governance_snapshot
from milestone_signoff import build_milestone_release_summary
from milestone_signoff import build_p400_grand_signoff
from retention_policy import RetentionConfig
from scheduler_orchestrator import apply_scheduler_profile
from scheduler_orchestrator import batch_configure_schedulers
from scheduler_orchestrator import list_scheduler_profiles
from scheduler_orchestrator import scheduler_statuses
from support_bundle import build_support_bundle_zip
from support_bundle import evaluate_site_health_check
from upgrade_preflight import build_system_overview
from upgrade_preflight import inspect_runtime_config
from upgrade_preflight import run_upgrade_preflight
from web_dashboard import DASHBOARD_CSP
from web_dashboard import render_readonly_dashboard_html
import json
import os
import time
from .common import MCP_PROTOCOL_VERSION, SERVER_VERSION


def handle_get(self, rid, path, qs, actor) -> bool:
    if path in ("/api/v1/healthz", "/api/v1/livez"):
        self._send_json(200, {"ok": True, "status": "alive", "uptime_sec": round(time.time() - self.server.started_at, 2), "request_id": rid}, rid)
        return True

    if path == "/api/v1/readyz":
        ready, detail = self.server.repo.check_ready()
        self._send_json(
            200 if ready else 503,
            {"ok": ready, "status": "ready" if ready else "degraded", "checks": detail, "mcp_sessions": self.server.mcp.active_session_count(), "request_id": rid},
            rid,
        )
        return True

    if path == "/api/v1/version":
        self._send_json(200, {"ok": True, "version": SERVER_VERSION, "mcp_protocol": MCP_PROTOCOL_VERSION, "request_id": rid}, rid)
        return True

    if path == "/api/v1/governance/routes":
        routes = list_catalog_dicts()
        self._send_json(200, {"ok": True, "count": len(routes), "routes": routes, "request_id": rid}, rid)
        return True

    if path == "/api/v1/governance/openapi.json":
        self._send_json(200, export_openapi_spec(version=SERVER_VERSION), rid)
        return True

    if path == "/api/v1/governance/policy":
        pol = self.server.policy
        self._send_json(
            200,
            {
                "ok": True,
                "read_only_mode": pol.read_only_mode,
                "allowed_cidrs": list(pol.allowed_cidrs),
                "allowed_origins": list(pol.allowed_origins),
                "max_body_bytes": pol.max_body_bytes,
                "csp_policy": pol.csp_policy,
                "request_id": rid,
            },
            rid,
        )
        return True

    if path == "/api/v1/governance/smoke-status":
        self._send_json(200, {"ok": True, **self.server.last_smoke_report, "request_id": rid}, rid)
        return True

    if path == "/api/v1/governance/summary":
        self._send_json(200, {"ok": True, "catalog": validate_catalog(), "cabinets": self.server.repo.query_cabinet_stats(), "request_id": rid}, rid)
        return True

    if path == "/api/v1/governance/audit-logs":
        limit = int(qs.get("limit", ["50"])[0])
        offset = int(qs.get("offset", ["0"])[0])
        since_raw = qs.get("since_ts", [None])[0]
        since_ts = float(since_raw) if since_raw not in (None, "") else None
        logs = self.server.auth.list_audit_logs(
            limit=limit,
            actor=qs.get("actor", [None])[0],
            action=qs.get("action", [None])[0],
            outcome=qs.get("outcome", [None])[0],
            since_ts=since_ts,
            offset=offset,
        )
        self._send_json(200, {"ok": True, "total": len(logs), "items": logs, "request_id": rid}, rid)
        return True

    if path == "/api/v1/governance/audit-logs/export":
        if not self._require_role("admin", actor, rid):
            return True
        limit = int(qs.get("limit", ["500"])[0])
        since_raw = qs.get("since_ts", [None])[0]
        since_ts = float(since_raw) if since_raw not in (None, "") else None
        csv_bytes = self.server.auth.export_audit_logs_csv(
            limit=limit,
            actor=qs.get("actor", [None])[0],
            action=qs.get("action", [None])[0],
            outcome=qs.get("outcome", [None])[0],
            since_ts=since_ts,
        )
        self._send_raw(
            200,
            csv_bytes,
            "text/csv; charset=utf-8",
            rid,
            extra_headers={"Content-Disposition": 'attachment; filename="ops_audit_logs.csv"'},
        )
        return True

    if path == "/api/v1/mcp/tools":
        tools = self.server.mcp.list_tools_metadata()
        self._send_json(200, {"ok": True, "total": len(tools), "tools": tools, "request_id": rid}, rid)
        return True

    if path == "/api/v1/mcp/sessions":
        sessions = self.server.mcp.list_sessions_summary()
        self._send_json(200, {"ok": True, "total": len(sessions), "sessions": sessions, "request_id": rid}, rid)
        return True

    if path == "/api/v1/backup/sqlite-meta":
        meta = self.server.repo.get_backup_meta()
        self._send_json(200, {"ok": True, **meta, "request_id": rid}, rid)
        return True

    if path == "/api/v1/storage/retention/status":
        st = self.server.repo.get_retention_status(snapshot_dir=self.server.snapshot_dir)
        self._send_json(200, {"ok": True, **st, "request_id": rid}, rid)
        return True

    if path == "/dashboard":
        html_bytes = render_readonly_dashboard_html(version=SERVER_VERSION).encode("utf-8")
        self._send_raw(
            200,
            html_bytes,
            "text/html; charset=utf-8",
            rid,
            extra_headers={"Content-Security-Policy": DASHBOARD_CSP},
        )
        return True

    if path == "/api/v1/auth/me":
        if not self._require_role("viewer", actor, rid):
            return True
        self._send_json(
            200,
            {"ok": True, "username": actor, "role": getattr(self, "_actor_role", "viewer"), "request_id": rid},
            rid,
        )
        return True

    if path == "/api/v1/auth/users":
        if not self._require_role("admin", actor, rid):
            return True
        users = self.server.auth.list_users()
        self._send_json(200, {"ok": True, "total": len(users), "items": users, "request_id": rid}, rid)
        return True

    if path == "/api/v1/security/tls-status":
        self._send_json(200, {"ok": True, **self.server.tls_info, "request_id": rid}, rid)
        return True

    if path == "/api/v1/diagnostics/health-check":
        hc = evaluate_site_health_check(self.server)
        self._send_json(200, {"ok": True, **hc, "request_id": rid}, rid)
        return True

    if path == "/api/v1/mcp/capabilities":
        self._send_json(
            200,
            {
                "ok": True,
                "protocol_version": MCP_PROTOCOL_VERSION,
                "server_version": SERVER_VERSION,
                "tools": self.server.mcp.list_tools_metadata(),
                "resources": self.server.mcp.rp.list_resources(),
                "prompts": self.server.mcp.rp.list_prompts(),
                "request_id": rid,
            },
            rid,
        )
        return True

    if path == "/api/v1/backup/scheduler":
        self._send_json(
            200,
            {
                "ok": True,
                "scheduler": self.server.backup_scheduler.status_dict(),
                "backups": self.server.backup_scheduler.list_backups(),
                "request_id": rid,
            },
            rid,
        )
        return True

    if path == "/api/v1/system/config":
        if not self._require_role("admin", actor, rid):
            return True
        self._send_json(200, {"ok": True, "config": inspect_runtime_config(self.server), "request_id": rid}, rid)
        return True

    if path == "/api/v1/system/upgrade-preflight":
        min_mb = float(qs.get("min_free_mb", ["100.0"])[0])
        res = run_upgrade_preflight(self.server, min_free_mb=min_mb)
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/system/overview":
        self._send_json(200, {"ok": True, **build_system_overview(self.server), "request_id": rid}, rid)
        return True

    if path == "/api/v1/system/tray-actions":
        actions = [
            {"id": "show_window", "label": "显示主界面", "endpoint": "local_gui"},
            {"id": "web_dashboard", "label": "打开只读 Web 大盘", "endpoint": "GET /dashboard"},
            {"id": "quality_audit", "label": "台账质量体检", "endpoint": "GET /api/v1/cameras/quality-audit"},
            {"id": "failover_plan", "label": "联邦主备评分", "endpoint": "GET /api/v1/federation/failover-plan"},
            {"id": "field_compliance", "label": "字段合规体检", "endpoint": "GET /api/v1/system/compliance-summary"},
            {"id": "quit_service", "label": "彻底退出服务", "endpoint": "local_gui"},
        ]
        self._send_json(200, {"ok": True, "total": len(actions), "actions": actions, "request_id": rid}, rid)
        return True

    if path == "/api/v1/system/migrations":
        rep = getattr(self.server.repo, "migration_report", {})
        self._send_json(200, {"ok": True, **rep, "request_id": rid}, rid)
        return True

    if path == "/api/v1/backup/resume-states":
        limit = int(qs.get("limit", ["30"])[0])
        with self.server.repo._lock:
            items = list_chunk_resume_states(self.server.repo._conn, limit=limit)
        self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
        return True

    if path == "/api/v1/system/capabilities-matrix":
        cat_rep = validate_catalog()
        mig_rep = getattr(self.server.repo, "migration_report", {})
        self._send_json(
            200,
            {
                "ok": True,
                "version": SERVER_VERSION,
                "endpoints": {"total": cat_rep["total"], "valid": cat_rep["valid"]},
                "mcp": {
                    "tools": len(self.server.mcp.list_tools_metadata()),
                    "resources": len(self.server.mcp.rp.list_resources()),
                    "prompts": len(self.server.mcp.rp.list_prompts()),
                },
                "migrations": mig_rep,
                "request_id": rid,
            },
            rid,
        )
        return True

    if path == "/api/v1/system/compliance-summary":
        comp = self.server.repo.get_compliance_summary()
        qa = comp["quality"]
        fr = comp["field_rules"]
        mig = comp["migrations"]
        self._send_json(
            200,
            {
                "ok": True,
                "quality_score": qa["quality_score"],
                "quality_issues": qa["issues_count"],
                "field_rules_compliant": fr["compliant"],
                "field_rule_violations": fr["violations_count"],
                "schema_version": mig.get("current_version"),
                "request_id": rid,
            },
            rid,
        )
        return True

    if path == "/api/v1/system/governance-snapshot":
        snap = build_full_governance_snapshot(self.server)
        self._send_json(200, {"ok": True, **snap, "request_id": rid}, rid)
        return True

    if path == "/api/v1/system/milestones":
        ms = build_milestone_release_summary(self.server)
        self._send_json(200, {"ok": True, **ms, "request_id": rid}, rid)
        return True

    if path == "/api/v1/mcp/health":
        self._send_json(
            200,
            {
                "ok": True,
                "protocol_version": MCP_PROTOCOL_VERSION,
                "server_version": SERVER_VERSION,
                "tools_count": len(self.server.mcp.list_tools_metadata()),
                "resources_count": len(self.server.mcp.rp.list_resources()),
                "prompts_count": len(self.server.mcp.rp.list_prompts()),
                "active_sessions": self.server.mcp.active_session_count(),
                "request_id": rid,
            },
            rid,
        )
        return True

    if path == "/api/v1/system/desktop-tabs":
        tabs_meta = [
            {"index": 1, "id": "camera_ledger", "title": "摄像头台账"},
            {"index": 2, "id": "ir_hotspots", "title": "红外测温 Top5"},
            {"index": 3, "id": "knowledge_base", "title": "运维知识库"},
            {"index": 4, "id": "patrol_tickets", "title": "巡检与工单"},
            {"index": 5, "id": "federation", "title": "多节点联邦"},
            {"index": 6, "id": "security_rbac", "title": "权限与审计"},
            {"index": 7, "id": "notifier_backup", "title": "外发通道与自动热备"},
            {"index": 8, "id": "shift_handover", "title": "交接班与联邦同步"},
            {"index": 9, "id": "compliance_rules", "title": "合规与字段规则"},
            {"index": 10, "id": "oncall_firmware", "title": "值班排班与固件基线"},
        ]
        self._send_json(200, {"ok": True, "total": len(tabs_meta), "tabs": tabs_meta, "request_id": rid}, rid)
        return True

    if path == "/api/v1/system/p400-signoff":
        signoff = build_p400_grand_signoff(self.server)
        self._send_json(200, {"ok": True, **signoff, "request_id": rid}, rid)
        return True

    if path == "/api/v1/system/schedulers":
        scheds = scheduler_statuses(self.server)
        running_cnt = sum(1 for v in scheds.values() if v.get("running"))
        self._send_json(
            200,
            {
                "ok": True,
                "total_schedulers": len(scheds),
                "running_count": running_cnt,
                "schedulers": scheds,
                "request_id": rid,
            },
            rid,
        )
        return True

    if path == "/api/v1/system/schedulers/profiles":
        profs = list_scheduler_profiles()
        self._send_json(200, {"ok": True, "total": len(profs), "items": profs, "request_id": rid}, rid)
        return True

    if path == "/api/v1/system/200-endpoints-signoff":
        so = build_200_endpoints_signoff(self.server)
        self._send_json(200, {"ok": True, **so, "request_id": rid}, rid)
        return True

    if path == "/api/v1/system/endpoints/stats":
        stats = build_endpoint_stats()
        self._send_json(200, {"ok": True, **stats, "request_id": rid}, rid)
        return True

    if path == "/api/v1/mcp/tools/catalog":
        tools_meta = self.server.mcp.list_tools_metadata()
        self._send_json(200, {"ok": True, "total": len(tools_meta), "tools": tools_meta, "request_id": rid}, rid)
        return True

    return False


def handle_post(self, rid, path, qs, actor, raw_body) -> bool:
    if path == "/api/v1/auth/login":
        try:
            body = json.loads(raw_body.decode("utf-8"))
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        try:
            token_info = self.server.auth.login(
                username=str(body.get("username", "")),
                password=str(body.get("password", "")),
                client_ip=self.client_address[0],
            )
        except AccountLockedError as exc:
            self._send_json(
                429,
                {
                    "ok": False,
                    "code": "ACCOUNT_LOCKED",
                    "username": exc.username,
                    "retry_after_sec": exc.retry_after_sec,
                    "attempts": exc.attempts,
                    "request_id": rid,
                },
                rid,
                extra_headers={"Retry-After": str(int(max(1, exc.retry_after_sec)))},
            )
            return True
        if not token_info:
            self._send_json(401, {"ok": False, "code": "INVALID_CREDENTIALS", "request_id": rid}, rid)
            return True
        self._send_json(200, {"ok": True, **token_info, "request_id": rid}, rid)
        return True

    if path == "/api/v1/auth/logout":
        revoked = self.server.auth.logout(self.headers.get("Authorization"))
        self._send_json(200 if revoked else 401, {"ok": revoked, "request_id": rid}, rid)
        return True

    if path == "/api/v1/governance/smoke-run":
        if not self._require_role("admin", actor, rid):
            return True
        report = self.server.run_internal_smoke_check()
        self.server.auth.record_audit(actor, "governance.smoke_run", "internal", report["status"], f"passed={report['passed_count']}/{report['total_count']}")
        self._send_json(200, {"ok": report["gate_passed"], **report, "request_id": rid}, rid)
        return True

    if path == "/api/v1/backup/export":
        if not self._require_role("admin", actor, rid):
            return True
        mask_ips = qs.get("mask_ips", ["1"])[0].lower() not in ("0", "false", "no")
        zip_bytes, manifest = self.server.repo.create_sanitized_backup(mask_ips=mask_ips, actor=actor)
        self.server.auth.record_audit(actor, "backup.export", f"rows={manifest['sanitized_camera_rows']}", "ok", f"sha256={manifest['bundle_sha256'][:12]}")
        self._send_raw(
            200,
            zip_bytes,
            "application/zip",
            rid,
            extra_headers={
                "Content-Disposition": 'attachment; filename="ops_sanitized_backup.zip"',
                "X-Backup-SHA256": manifest["bundle_sha256"],
            },
        )
        return True

    if path == "/api/v1/storage/retention/cleanup":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            cfg = RetentionConfig(
                max_snapshot_age_days=int(body.get("max_snapshot_age_days", 14)),
                max_snapshot_mb=float(body.get("max_snapshot_mb", 512.0)),
                max_patrol_runs=int(body.get("max_patrol_runs", 200)),
                max_patrol_age_days=int(body.get("max_patrol_age_days", 90)),
            )
            dry_run = bool(body.get("dry_run", False))
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        res = self.server.repo.run_retention_cleanup(
            snapshot_dir=self.server.snapshot_dir,
            config=cfg,
            dry_run=dry_run,
        )
        self.server.auth.record_audit(
            actor,
            "storage.retention.cleanup",
            f"dry_run={dry_run}",
            "ok",
            f"snaps={res['deleted_snapshots_count']},runs={res['pruned_patrol_runs_count']}",
        )
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/auth/users":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            uname = str(body.get("username", "")).strip()
            pwd = str(body.get("password", ""))
            role = str(body.get("role", "viewer")).strip().lower()
            self.server.auth.set_user_password(uname, pwd, role=role)
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor, "auth.user.upsert", uname, "ok", f"role={role}")
        self._send_json(201, {"ok": True, "username": uname, "role": role, "request_id": rid}, rid)
        return True

    if path == "/api/v1/diagnostics/support-bundle":
        if not self._require_role("admin", actor, rid):
            return True
        zip_bytes, manifest = build_support_bundle_zip(self.server, actor=actor or "admin")
        self.server.auth.record_audit(
            actor or "admin",
            "diagnostics.support_bundle",
            f"score={manifest['health_score']}",
            "ok",
            f"sha256={manifest['bundle_sha256'][:12]}",
        )
        self._send_raw(
            200,
            zip_bytes,
            "application/zip",
            rid,
            extra_headers={
                "Content-Disposition": 'attachment; filename="ops_support_bundle.zip"',
                "X-Support-Bundle-SHA256": manifest["bundle_sha256"],
            },
        )
        return True

    if path == "/api/v1/auth/unlock":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            target_user = str(body.get("username", "")).strip()
            if not target_user:
                raise ValueError("MISSING_USERNAME")
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        was_locked = self.server.auth.unlock_user(target_user, actor=actor or "admin")
        self._send_json(200, {"ok": True, "username": target_user, "was_locked": was_locked, "request_id": rid}, rid)
        return True

    if path == "/api/v1/backup/scheduler":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            st = self.server.backup_scheduler.configure(
                enabled=body.get("enabled"),
                interval_sec=body.get("interval_sec"),
                keep_last=body.get("keep_last"),
                mask_ips=body.get("mask_ips"),
            )
            run_now_res = None
            if body.get("run_now"):
                run_now_res = self.server.backup_scheduler.run_once(actor=actor or "admin")
                st = self.server.backup_scheduler.status_dict()
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(
            actor or "admin",
            "backup.scheduler.configure",
            f"running={st['running']}",
            "ok",
            f"keep_last={st['keep_last']},run_now={bool(run_now_res)}",
        )
        self._send_json(200, {"ok": True, "scheduler": st, "run_now_result": run_now_res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/mcp/sessions/prune":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        force_all = bool(body.get("force_all", False))
        res = self.server.mcp.prune_sessions(force_all=force_all)
        self.server.auth.record_audit(actor or "admin", "mcp.sessions.prune", f"force_all={force_all}", "ok", f"pruned={res['pruned']}")
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/system/ui-preferences":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            cfg_file = str(body.get("config_path") or os.environ.get("MOMONTUM_CFG_PATH") or "ops_workbench_config.json")
            store = ConfigStore(cfg_file)
            cfg = store.load()
            if "locale" in body:
                cfg.locale = str(body["locale"])
            if "theme" in body:
                cfg.theme = str(body["theme"])
            store.save(cfg)
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "admin", "system.ui_preferences", cfg_file, "ok", f"locale={cfg.locale},theme={cfg.theme}")
        self._send_json(200, {"ok": True, "locale": cfg.locale, "theme": cfg.theme, "config_path": cfg_file, "request_id": rid}, rid)
        return True

    if path == "/api/v1/backup/export-chunked":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            chunk_kb = int(body.get("chunk_size_kb", 64))
            mask_ips = bool(body.get("mask_ips", True))
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        src_zip, _ = self.server.repo.create_sanitized_backup(mask_ips=mask_ips, actor=actor or "admin")
        pkg = build_chunked_backup_archive(src_zip, chunk_size_kb=chunk_kb)
        self.server.auth.record_audit(actor or "admin", "backup.export_chunked", f"parts={pkg['part_count']}", "ok", f"sha256={pkg['source_sha256'][:12]}")
        self._send_raw(
            200,
            pkg["archive_bytes"],
            "application/zip",
            rid,
            extra_headers={
                "Content-Disposition": 'attachment; filename="ops_chunked_backup.zip"',
                "X-Source-SHA256": pkg["source_sha256"],
                "X-Part-Count": str(pkg["part_count"]),
            },
        )
        return True

    if path == "/api/v1/backup/verify-chunked":
        if not self._require_role("admin", actor, rid):
            return True
        ver = reassemble_and_verify_chunked_archive(raw_body)
        ok_v = bool(ver.get("valid"))
        safe_res = {k: v for k, v in ver.items() if k != "reassembled_zip_bytes"}
        self._send_json(200 if ok_v else 422, {"ok": ok_v, **safe_res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/backup/resume-chunked":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            import base64
            archive_bytes = base64.b64decode(str(body.get("archive_b64", "")))
            patch_raw = body.get("patch_parts") or {}
            patches = {int(k): base64.b64decode(str(v)) for k, v in patch_raw.items()}
            inspect_only = bool(body.get("inspect_only", False))
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_CHUNK_RESUME_PAYLOAD", "request_id": rid}, rid)
            return True
        if inspect_only:
            rep = inspect_chunk_manifest(archive_bytes)
            self._send_json(200, {"ok": rep.get("valid", False), **rep, "request_id": rid}, rid)
            return True
        res = repair_and_reassemble_chunks(archive_bytes, patch_parts=patches)
        insp_after = inspect_chunk_manifest(res.get("repaired_archive_bytes") or archive_bytes)
        with self.server.repo._lock:
            record_chunk_resume_state(
                self.server.repo._conn,
                source_sha256=str(res.get("source_sha256") or insp_after.get("source_sha256") or ""),
                part_count=int(res.get("part_count") or insp_after.get("part_count") or 0),
                missing_count=len(insp_after.get("missing_indices") or []),
                corrupt_count=len(insp_after.get("corrupt_indices") or []),
                patched_count=len(res.get("patched_indices") or []),
                valid=bool(res.get("valid")),
                actor=actor or "admin",
            )
        safe = {k: v for k, v in res.items() if k != "repaired_archive_bytes"}
        self.server.auth.record_audit(actor or "admin", "backup.resume_chunked", f"patched={len(res.get('patched_indices', []))}", "ok" if res.get("valid") else "failed", str(res.get("error") or ""))
        self._send_json(200 if res.get("valid") else 422, {"ok": bool(res.get("valid")), **safe, "request_id": rid}, rid)
        return True

    if path == "/api/v1/system/schedulers/apply-profile":
        if not self._require_role("operator", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            res = apply_scheduler_profile(
                self.server,
                profile_name=str(body.get("profile", "")),
                dry_run=bool(body.get("dry_run", False)),
            )
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        if not res["dry_run"]:
            self.server.auth.record_audit(actor or "operator", "system.schedulers.apply_profile", res["profile"], "ok", f"running={res['running_count']}")
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/system/schedulers/batch":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            res = batch_configure_schedulers(
                self.server,
                body.get("schedulers") or {},
                dry_run=bool(body.get("dry_run", False)),
            )
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        if not res["dry_run"]:
            self.server.auth.record_audit(actor or "admin", "system.schedulers.batch", ",".join(res["updated_schedulers"]), "ok", f"running={res['running_count']}")
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    return False
