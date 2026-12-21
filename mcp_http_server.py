"""P202–P225: 全量 45 端点局域网治理、红外可观测性、台账/知识库 CRUD 与 Streamable HTTP MCP 服务"""
from __future__ import annotations

import json
import urllib.parse
import os
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from admin_auth import AccountLockedError, AdminAuthManager
from camera_probe_service import batch_probe_cameras
from desktop.app_config import ConfigStore
from shift_handover import acknowledge_shift_handover, create_shift_handover, get_shift_handover, list_shift_handovers
from mcp_resources_prompts import McpResourcesAndPrompts
from ops_digest_bundle import generate_ops_digest_markdown
from sync_diff_service import preview_encrypted_sync_diff
from thermal_profiles import apply_thermal_profile, list_thermal_profiles
from alert_ticket_service import create_silence, delete_silence, ingest_alertmanager_webhook, list_active_silences, list_tickets, transition_ticket
from patrol_scheduler import PatrolScheduler, get_patrol_run_detail, list_patrol_runs, save_patrol_run
from retention_policy import RetentionConfig, inspect_retention_status, run_retention_cleanup
from runbook_engine import RunbookWorkflowEngine, get_runbook_execution, list_runbook_executions, save_runbook_execution
from sync_bundle_service import export_encrypted_sync_bundle, import_encrypted_sync_bundle
from support_bundle import build_support_bundle_zip, evaluate_site_health_check
from support_snapshot import query_activity
from tls_manager import build_server_ssl_context, inspect_certificate
from web_dashboard import DASHBOARD_CSP, render_readonly_dashboard_html
from backup_scheduler import AutoBackupScheduler
from chunked_backup_service import build_chunked_backup_archive, reassemble_and_verify_chunked_archive
from chunked_resume_service import inspect_chunk_manifest, repair_and_reassemble_chunks
from chunked_state_store import list_chunk_resume_states, record_chunk_resume_state
from federation_diff_report import build_federation_diff_markdown
from federation_diff_service import diff_federation_snapshots
from field_rules_remediation import apply_field_rule_defaults
from federation_trend_service import analyze_federation_sync_trends
from ledger_field_rules import delete_field_rule, list_field_rules, upsert_field_rule, validate_ledger_against_rules
from alert_escalation_policy import evaluate_alert_escalations, list_escalation_logs, list_escalation_rules, upsert_escalation_rule
from alertmanager_rules_v4 import build_alertmanager_rules_v4
from camera_lifecycle_timeline import build_camera_lifecycle_timeline
from camera_tag_service import batch_update_camera_tags, export_cameras_by_tag_csv, list_camera_tags_summary, probe_cameras_by_tag
from ops_report_archive import create_report_archive, delete_report_archive, get_report_archive, list_report_archives, prune_report_archives
from cabinet_sla_report import build_cabinet_sla_report, render_cabinet_sla_csv, render_cabinet_sla_markdown
from report_archive_scheduler import ReportArchiveScheduler
from runbook_auto_trigger import delete_runbook_auto_trigger, evaluate_runbook_auto_triggers, list_runbook_auto_triggers, upsert_runbook_auto_trigger
from firmware_audit_service import export_firmware_audit_csv, get_firmware_audit_report, record_camera_firmware_batch
from firmware_maintenance_bridge import schedule_maintenance_for_firmware_plan
from firmware_remediation_service import create_tickets_for_firmware_drift, generate_firmware_upgrade_plan
from oncall_alert_router import dispatch_oncall_routed_alert, resolve_oncall_alert_route
from oncall_roster_service import delete_oncall_shift, list_oncall_shifts, upsert_oncall_shift
from observability_stack_bundle import build_observability_stack_zip
from escalation_scheduler import AlertEscalationScheduler
from grafana_dashboard_v4 import build_grafana_dashboard_v4
from milestone_signoff import build_200_endpoints_signoff, build_endpoint_stats, build_full_governance_snapshot, build_milestone_release_summary, build_p400_grand_signoff
from periodic_ops_report import archive_periodic_ops_report, build_periodic_ops_report, build_periodic_ops_summary
from scheduler_orchestrator import apply_scheduler_profile, batch_configure_schedulers, list_scheduler_profiles, scheduler_statuses
from qa_batch_apply_service import apply_orphan_remediation_drafts
from sync_preview_session import apply_stored_sync_preview, create_and_store_sync_preview, list_sync_previews
from thermal_cabinet_overrides import list_cabinet_threshold_overrides, remove_cabinet_threshold_override, set_cabinet_threshold_override
from failover_history_service import FailoverStateController
from federation_failover_service import score_federation_nodes
from ledger_qa_remediation import build_quality_remediation_plan, export_remediation_plan_csv
from federation_merge_service import apply_encrypted_sync_with_strategy
from ledger_quality_audit import run_ledger_quality_audit
from federation_sync_scheduler import FederationSyncScheduler, list_federation_snapshots, save_federation_snapshot
from ledger_history_service import list_ledger_revisions, record_ledger_revision, rollback_ledger_revision
from backup_service import export_sanitized_backup_zip, inspect_sqlite_meta
from outbound_notifier import OutboundNotifierManager
from crud_domain_service import (
    archive_kb_article,
    create_camera,
    create_kb_article,
    ensure_extended_schema,
    get_camera_by_id,
    get_camera_ir_history,
    get_kb_by_id,
    list_ir_thresholds,
    list_kb_categories,
    record_ir_sample,
    soft_delete_camera,
    sync_thresholds_from_hotspots,
    update_camera,
    update_ir_threshold,
    update_kb_article,
)
from governance_catalog import export_openapi_spec, list_catalog_dicts, validate_catalog
from ir_camera_adapter import CameraCaptureManager, CaptureRequest
from ir_capture_diagnostics import run_capture_diagnostics
from ir_trend_analyzer import analyze_ir_temperature_trends, compare_patrol_runs
from kb_fts_search import ensure_kb_fts_index, search_kb_ranked
from maintenance_window import complete_maintenance_window, create_maintenance_window, list_maintenance_windows
from upgrade_preflight import build_system_overview, inspect_runtime_config, run_upgrade_preflight
from multi_node_aggregator import aggregate_federation_summary, delete_federation_node, list_federation_nodes, upsert_federation_node
from realtime_alert_hub import AlertOutboundBridge, RealtimeAlertHub
from reporting_export_service import (
    build_cabinet_summary_report,
    export_cameras_ledger_csv,
    export_ir_hotspots_csv,
    render_cabinet_summary_csv,
    render_cabinet_summary_markdown,
)
from ir_observability import (
    generate_alertmanager_rules_yaml,
    generate_grafana_dashboard_json,
    render_prometheus_metrics,
)
from ledger_import_service import (
    commit_import_transaction,
    generate_csv_template,
    preview_csv_import,
)
from schema_migrator import apply_migrations
from security_headers import SecurityPolicy, build_security_headers, evaluate_request_guard


MCP_PROTOCOL_VERSION = "2025-03-26"
SERVER_VERSION = "5.7.0"

_RE_CAMERA_ID = re.compile(r"^/api/v1/cameras/(\d+)$")
_RE_KB_ID = re.compile(r"^/api/v1/kb/articles/(\d+)$")
_RE_IR_HISTORY = re.compile(r"^/api/v1/ir/cameras/(\d+)/history$")
_RE_IR_THRESHOLD_ID = re.compile(r"^/api/v1/ir/thresholds/(\d+)$")
_RE_FED_NODE_ID = re.compile(r"^/api/v1/federation/nodes/(\d+)$")
_RE_PATROL_REPORT = re.compile(r"^/api/v1/patrol/runs/(\d+)/report$")
_RE_TICKET_ACK = re.compile(r"^/api/v1/alerts/tickets/(\d+)/ack$")
_RE_SILENCE_ID = re.compile(r"^/api/v1/alerts/silences/(\d+)$")
_RE_RUNBOOK_ID = re.compile(r"^/api/v1/runbooks/executions/(\d+)$")
_RE_REV_ROLLBACK = re.compile(r"^/api/v1/cameras/revisions/(\d+)/rollback$")
_RE_SYNC_PREVIEW_APPLY = re.compile(r"^/api/v1/sync/preview-sessions/(\d+)/apply$")
_RE_FIELD_RULE_ID = re.compile(r"^/api/v1/cameras/field-rules/(\d+)$")
_RE_CAMERA_TIMELINE = re.compile(r"^/api/v1/cameras/(\d+)/timeline$")
_RE_ONCALL_SHIFT_ID = re.compile(r"^/api/v1/oncall/shifts/(\d+)$")
_RE_ARCHIVE_ID = re.compile(r"^/api/v1/reports/archives/(\d+)$")
_RE_TAG_PROBE = re.compile(r"^/api/v1/cameras/tags/([^/]+)/probe$")
_RE_TAG_CSV = re.compile(r"^/api/v1/cameras/tags/([^/]+)/export/csv$")
_RE_RB_TRIGGER_ID = re.compile(r"^/api/v1/runbooks/auto-triggers/(\d+)$")
_RE_NTF_CHANNEL_ID = re.compile(r"^/api/v1/notifications/channels/(\d+)$")
_RE_MNT_COMPLETE = re.compile(r"^/api/v1/maintenance/windows/(\d+)/complete$")
_RE_SHF_ACK = re.compile(r"^/api/v1/handovers/(\d+)/ack$")


class OpsRepository:
    def __init__(self, db_path: str = ":memory:") -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self.migration_report = apply_migrations(self._conn, db_path=self.db_path)
            ensure_extended_schema(self._conn)

    def seed_demo_data(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            if cur.execute("SELECT COUNT(*) FROM camera_ledger").fetchone()[0] == 0:
                cur.executemany(
                    "INSERT INTO camera_ledger(cabinet, channel_no, camera_name, ip_address, status, remark, custom_attrs_json) "
                    "VALUES (?,?,?,?,?,?,?)",
                    [
                        ("A1-汇集屏柜", "CH-01", "主变1号红外枪机", "192.168.10.11", "online", "重点测温点", '{"安装高度":"3.5m"}'),
                        ("A1-汇集屏柜", "CH-02", "主变2号可见光球机", "192.168.10.12", "offline", "待查交换机光模块", '{"安装高度":"4.0m"}'),
                        ("B2-汇集屏柜", "CH-05", "配电室热成像01", "192.168.10.25", "online", "已校准发射率0.95", '{"发射率":"0.95"}'),
                    ],
                )
            if cur.execute("SELECT COUNT(*) FROM ir_hotspots").fetchone()[0] == 0:
                cur.executemany(
                    "INSERT INTO ir_hotspots(camera_name, cabinet, max_temp_c, threshold_c, sampled_at) VALUES (?,?,?,?,?)",
                    [
                        ("主变1号红外枪机", "A1-汇集屏柜", 82.6, 75.0, "2026-12-20T08:15:00Z"),
                        ("配电室热成像01", "B2-汇集屏柜", 78.4, 75.0, "2026-12-20T08:16:00Z"),
                        ("开关柜红外03", "C1-汇集屏柜", 69.2, 75.0, "2026-12-20T08:17:00Z"),
                    ],
                )
            if cur.execute("SELECT COUNT(*) FROM kb_articles").fetchone()[0] == 0:
                cur.executemany(
                    "INSERT INTO kb_articles(symptom, solution, category) VALUES (?,?,?)",
                    [
                        ("红外相机抓图失败", "1. 检查 RTSP/SDK 端口连通性；2. 确认抓图目录权限；3. 核对通道号与汇集屏柜映射。", "ir_camera"),
                        ("局域网后台 readyz 探针超时", "检查 SQLite 是否处于锁表状态并确认 WAL 模式已启用。", "governance"),
                        ("摄像头离线", "1. 核对汇集屏柜交换机端口指示灯与光模块；2. 测试 IP 连通性与 PoE 供电。", "camera"),
                    ],
                )
            self._conn.commit()
            sync_thresholds_from_hotspots(self._conn)

    def check_ready(self) -> Tuple[bool, Dict[str, Any]]:
        started = time.perf_counter()
        try:
            with self._lock:
                res = self._conn.execute("PRAGMA quick_check;").fetchone()[0]
                cam_count = self._conn.execute("SELECT COUNT(*) FROM camera_ledger WHERE deleted_at IS NULL").fetchone()[0]
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            return res == "ok", {"sqlite_check": res, "camera_records": cam_count, "latency_ms": latency_ms}
        except Exception as exc:
            return False, {"error": str(exc)}

    def query_cameras(self, cabinet: Optional[str] = None, status: Optional[str] = None) -> List[Dict[str, Any]]:
        sql = (
            "SELECT id, cabinet, channel_no, camera_name, ip_address, status, remark, custom_attrs_json "
            "FROM camera_ledger WHERE deleted_at IS NULL"
        )
        params: List[Any] = []
        if cabinet:
            sql += " AND cabinet LIKE ?"
            params.append(f"%{cabinet}%")
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY id ASC"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        result: List[Dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            raw_json = item.pop("custom_attrs_json", "{}") or "{}"
            try:
                item["custom_attrs"] = json.loads(raw_json)
            except Exception:
                item["custom_attrs"] = {}
            result.append(item)
        return result

    def get_camera(self, camera_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            return get_camera_by_id(self._conn, camera_id)

    def create_camera(self, data: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            return create_camera(self._conn, data)

    def _snapshot_camera_raw(self, camera_id: int) -> Optional[Dict[str, Any]]:
        row = self._conn.execute(
            "SELECT id, cabinet, channel_no, camera_name, ip_address, status, remark, custom_attrs_json, deleted_at "
            "FROM camera_ledger WHERE id = ?",
            (camera_id,),
        ).fetchone()
        return dict(row) if row else None

    def update_camera(self, camera_id: int, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        with self._lock:
            before = self._snapshot_camera_raw(camera_id)
            res = update_camera(self._conn, camera_id, data)
            if res and before:
                record_ledger_revision(self._conn, camera_id=camera_id, op="update", actor="api", snapshot=before)
            return res

    def delete_camera(self, camera_id: int) -> bool:
        with self._lock:
            before = self._snapshot_camera_raw(camera_id)
            ok = soft_delete_camera(self._conn, camera_id)
            if ok and before:
                record_ledger_revision(self._conn, camera_id=camera_id, op="delete", actor="api", snapshot=before)
            return ok

    def list_ledger_revisions(self, *, camera_id: Optional[int] = None, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            return list_ledger_revisions(self._conn, camera_id=camera_id, limit=limit)

    def rollback_ledger_revision(self, *, revision_id: int, actor: str = "admin") -> Optional[Dict[str, Any]]:
        with self._lock:
            return rollback_ledger_revision(self._conn, revision_id=revision_id, actor=actor)

    def merge_encrypted_sync(self, *, envelope_bytes: bytes, passphrase: str, strategy: str = "merge_prefer_online", actor: str = "admin") -> Dict[str, Any]:
        with self._lock:
            return apply_encrypted_sync_with_strategy(self._conn, envelope_bytes=envelope_bytes, passphrase=passphrase, strategy=strategy, actor=actor)

    def existing_cabinet_channels(self) -> List[Tuple[str, str]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT cabinet, channel_no FROM camera_ledger WHERE deleted_at IS NULL"
            ).fetchall()
        return [(r[0], r[1]) for r in rows]

    def preview_and_commit_csv(self, csv_bytes: bytes, *, commit: bool, mode: str = "insert_only") -> Dict[str, Any]:
        existing = self.existing_cabinet_channels() if mode == "insert_only" else []
        report = preview_csv_import(csv_bytes, existing_cabinet_channels=existing)
        payload = report.to_dict()
        if not commit:
            return payload
        if not report.valid:
            payload["committed"] = False
            return payload
        with self._lock:
            tx = commit_import_transaction(self._conn, report.normalized_rows, mode=mode)
        payload.update(tx)
        return payload

    def query_cabinet_stats(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT cabinet, COUNT(*) AS total, "
                "SUM(CASE WHEN status='online' THEN 1 ELSE 0 END) AS online_count, "
                "SUM(CASE WHEN status='offline' THEN 1 ELSE 0 END) AS offline_count "
                "FROM camera_ledger WHERE deleted_at IS NULL GROUP BY cabinet ORDER BY cabinet ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def query_top_hotspots(self, limit: int = 5, alerts_only: bool = False) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 20))
        where = "WHERE max_temp_c >= threshold_c" if alerts_only else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT camera_name, cabinet, max_temp_c, threshold_c, sampled_at, "
                f"CASE WHEN max_temp_c >= threshold_c THEN 1 ELSE 0 END AS is_alert "
                f"FROM ir_hotspots {where} ORDER BY max_temp_c DESC LIMIT ?",
                (safe_limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def record_ir_sample(self, data: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            return record_ir_sample(self._conn, data)

    def get_camera_ir_history(self, camera_id: int, limit: int = 30) -> Optional[Dict[str, Any]]:
        with self._lock:
            return get_camera_ir_history(self._conn, camera_id, limit=limit)

    def list_ir_thresholds(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list_ir_thresholds(self._conn)

    def update_ir_threshold(self, threshold_id: int, threshold_c: float) -> Optional[Dict[str, Any]]:
        with self._lock:
            return update_ir_threshold(self._conn, threshold_id, threshold_c)

    def search_kb(self, keyword: str = "") -> List[Dict[str, Any]]:
        with self._lock:
            if not keyword:
                rows = self._conn.execute(
                    "SELECT id, symptom, solution, category FROM kb_articles WHERE archived_at IS NULL ORDER BY id ASC"
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT id, symptom, solution, category FROM kb_articles "
                    "WHERE archived_at IS NULL AND (symptom LIKE ? OR solution LIKE ?)",
                    (f"%{keyword}%", f"%{keyword}%"),
                ).fetchall()
        return [dict(r) for r in rows]

    def get_kb_article(self, article_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            return get_kb_by_id(self._conn, article_id)

    def create_kb_article(self, data: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            return create_kb_article(self._conn, data)

    def update_kb_article(self, article_id: int, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        with self._lock:
            return update_kb_article(self._conn, article_id, data)

    def delete_kb_article(self, article_id: int) -> bool:
        with self._lock:
            return archive_kb_article(self._conn, article_id)

    def list_kb_categories(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list_kb_categories(self._conn)

    def get_backup_meta(self) -> Dict[str, Any]:
        with self._lock:
            return inspect_sqlite_meta(self._conn, self.db_path)

    def create_sanitized_backup(self, *, mask_ips: bool = True, actor: str = "admin",
                                diagnostic_only: bool = False) -> Tuple[bytes, Dict[str, Any]]:
        with self._lock:
            return export_sanitized_backup_zip(self._conn, mask_ips=mask_ips, actor=actor,
                                               diagnostic_only=diagnostic_only)

    def diagnose_ir_capture(self, *, active_probe: bool = False) -> Dict[str, Any]:
        return run_capture_diagnostics(
            cameras=self.query_cameras(),
            hotspots=self.query_top_hotspots(limit=20),
            kb_articles=self.search_kb(""),
            active_probe=active_probe,
        )

    def list_federation_nodes(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list_federation_nodes(self._conn)

    def upsert_federation_node(self, data: Dict[str, Any], *, policy: Optional[SecurityPolicy] = None) -> Dict[str, Any]:
        with self._lock:
            return upsert_federation_node(self._conn, data, policy=policy)

    def delete_federation_node(self, node_id: int) -> bool:
        with self._lock:
            return delete_federation_node(self._conn, node_id)

    def get_federation_summary(self, *, timeout_sec: float = 2.0) -> Dict[str, Any]:
        nodes = self.list_federation_nodes()
        return aggregate_federation_summary(nodes, timeout_sec=timeout_sec)

    def save_patrol_run(self, run_data: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            return save_patrol_run(self._conn, run_data)

    def list_patrol_runs(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            return list_patrol_runs(self._conn, limit=limit)

    def get_patrol_run(self, run_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        with self._lock:
            return get_patrol_run_detail(self._conn, run_id=run_id)

    def ingest_alertmanager_webhook(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            return ingest_alertmanager_webhook(self._conn, payload)

    def list_alert_tickets(self, status: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            return list_tickets(self._conn, status=status, limit=limit)

    def transition_alert_ticket(self, ticket_id: int, *, action: str, actor: str, note: str = "") -> Optional[Dict[str, Any]]:
        with self._lock:
            return transition_ticket(self._conn, ticket_id, action=action, actor=actor, note=note)

    def list_alert_silences(self, include_expired: bool = False) -> List[Dict[str, Any]]:
        with self._lock:
            return list_active_silences(self._conn, include_expired=include_expired)

    def create_alert_silence(self, data: Dict[str, Any], *, actor: str = "admin") -> Dict[str, Any]:
        with self._lock:
            return create_silence(
                self._conn,
                alertname=str(data.get("alertname", "")),
                cabinet=str(data.get("cabinet", "")),
                duration_minutes=int(data.get("duration_minutes", 60)),
                reason=str(data.get("reason", "")),
                created_by=actor,
            )

    def delete_alert_silence(self, silence_id: int) -> bool:
        with self._lock:
            return delete_silence(self._conn, silence_id)

    def get_retention_status(self, *, snapshot_dir: Optional[str] = None, config: Optional[RetentionConfig] = None) -> Dict[str, Any]:
        with self._lock:
            return inspect_retention_status(self._conn, snapshot_dir=snapshot_dir, config=config)

    def run_retention_cleanup(
        self,
        *,
        snapshot_dir: Optional[str] = None,
        config: Optional[RetentionConfig] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        with self._lock:
            return run_retention_cleanup(self._conn, snapshot_dir=snapshot_dir, config=config, dry_run=dry_run)

    def save_runbook_execution(self, rec: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            return save_runbook_execution(self._conn, rec)

    def list_runbook_executions(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            return list_runbook_executions(self._conn, limit=limit)

    def get_runbook_execution(self, exec_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            return get_runbook_execution(self._conn, exec_id)

    def export_encrypted_sync(self, *, passphrase: str, source_node: str = "momontum-office") -> Tuple[bytes, Dict[str, Any]]:
        with self._lock:
            return export_encrypted_sync_bundle(self._conn, passphrase=passphrase, source_node=source_node)

    def import_encrypted_sync(self, *, envelope_bytes: bytes, passphrase: str, dry_run: bool = False) -> Dict[str, Any]:
        with self._lock:
            return import_encrypted_sync_bundle(self._conn, envelope_bytes=envelope_bytes, passphrase=passphrase, dry_run=dry_run)

    def analyze_ir_trends(self, *, rapid_rise_delta_c: float = 5.0, limit_cameras: int = 50) -> Dict[str, Any]:
        with self._lock:
            return analyze_ir_temperature_trends(self._conn, rapid_rise_delta_c=rapid_rise_delta_c, limit_cameras=limit_cameras)

    def compare_patrol_runs(self, *, base_run_id: Optional[int] = None, target_run_id: Optional[int] = None) -> Dict[str, Any]:
        with self._lock:
            return compare_patrol_runs(self._conn, base_run_id=base_run_id, target_run_id=target_run_id)

    def search_kb_ranked(self, query: str, *, category: str = "", limit: int = 20) -> Dict[str, Any]:
        with self._lock:
            return search_kb_ranked(self._conn, query, category=category, limit=limit)

    def list_maintenance_windows(self, *, status: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            return list_maintenance_windows(self._conn, status=status, limit=limit)

    def create_maintenance_window(self, data: Dict[str, Any], *, actor: str = "operator") -> Dict[str, Any]:
        with self._lock:
            return create_maintenance_window(self._conn, data, actor=actor)

    def complete_maintenance_window(self, window_id: int, *, actor: str = "operator", note: str = "", revoke_silence: bool = True) -> Optional[Dict[str, Any]]:
        with self._lock:
            return complete_maintenance_window(self._conn, window_id, actor=actor, note=note, revoke_silence=revoke_silence)

    def list_shift_handovers(self, *, limit: int = 30) -> List[Dict[str, Any]]:
        with self._lock:
            return list_shift_handovers(self._conn, limit=limit)

    def get_shift_handover(self, handover_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            return get_shift_handover(self._conn, handover_id)

    def create_shift_handover(self, data: Dict[str, Any], *, outgoing_actor: str = "operator") -> Dict[str, Any]:
        with self._lock:
            return create_shift_handover(self._conn, data, outgoing_actor=outgoing_actor)

    def acknowledge_shift_handover(self, handover_id: int, *, actor: str, note: str = "") -> Optional[Dict[str, Any]]:
        with self._lock:
            return acknowledge_shift_handover(self._conn, handover_id, actor=actor, note=note)

    def probe_cameras_batch(
        self,
        *,
        cabinet: Optional[str] = None,
        ports: Optional[List[int]] = None,
        timeout_sec: float = 0.4,
        apply_status: bool = False,
    ) -> Dict[str, Any]:
        with self._lock:
            return batch_probe_cameras(
                self._conn,
                cabinet=cabinet,
                ports=ports or (554, 8000, 80),
                timeout_sec=timeout_sec,
                apply_status=apply_status,
            )

    def save_federation_snapshot(self, summary: Dict[str, Any], *, trigger: str = "scheduled") -> Dict[str, Any]:
        with self._lock:
            return save_federation_snapshot(self._conn, summary, trigger=trigger)

    def list_federation_snapshots(self, *, limit: int = 30) -> List[Dict[str, Any]]:
        with self._lock:
            return list_federation_snapshots(self._conn, limit=limit)

    def preview_sync_diff(self, *, envelope_bytes: bytes, passphrase: str) -> Dict[str, Any]:
        with self._lock:
            return preview_encrypted_sync_diff(self._conn, envelope_bytes=envelope_bytes, passphrase=passphrase)

    def list_thermal_profiles(self) -> Dict[str, Any]:
        with self._lock:
            return list_thermal_profiles(self._conn)

    def apply_thermal_profile(self, *, profile_key: str, actor: str = "admin", override_threshold_c: Optional[float] = None) -> Dict[str, Any]:
        with self._lock:
            return apply_thermal_profile(self._conn, profile_key=profile_key, actor=actor, override_threshold_c=override_threshold_c)

    def create_sync_preview_session(self, *, envelope_bytes: bytes, passphrase: str, actor: str = "admin") -> Dict[str, Any]:
        with self._lock:
            return create_and_store_sync_preview(self._conn, envelope_bytes=envelope_bytes, passphrase=passphrase, actor=actor)

    def list_sync_preview_sessions(self, *, limit: int = 30) -> List[Dict[str, Any]]:
        with self._lock:
            return list_sync_previews(self._conn, limit=limit)

    def apply_sync_preview_session(
        self,
        *,
        preview_id: int,
        envelope_bytes: bytes,
        passphrase: str,
        strategy: str = "merge_prefer_online",
        allow_conflicts: bool = True,
        actor: str = "admin",
    ) -> Dict[str, Any]:
        with self._lock:
            return apply_stored_sync_preview(
                self._conn,
                preview_id=preview_id,
                envelope_bytes=envelope_bytes,
                passphrase=passphrase,
                strategy=strategy,
                allow_conflicts=allow_conflicts,
                actor=actor,
            )

    def list_cabinet_overrides(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list_cabinet_threshold_overrides(self._conn)

    def set_cabinet_override(self, *, cabinet: str, threshold_c: float, reason: str = "", actor: str = "admin") -> Dict[str, Any]:
        with self._lock:
            return set_cabinet_threshold_override(self._conn, cabinet=cabinet, threshold_c=threshold_c, reason=reason, actor=actor)

    def remove_cabinet_override(self, *, cabinet: str) -> bool:
        with self._lock:
            return remove_cabinet_threshold_override(self._conn, cabinet=cabinet)

    def audit_ledger_quality(self) -> Dict[str, Any]:
        with self._lock:
            return run_ledger_quality_audit(self._conn)

    def get_compliance_summary(self) -> Dict[str, Any]:
        with self._lock:
            qa = run_ledger_quality_audit(self._conn)
            fr = validate_ledger_against_rules(self._conn)
        mig = getattr(self, "migration_report", {})
        return {
            "quality": qa,
            "field_rules": fr,
            "migrations": mig,
        }

    def list_escalation_rules(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list_escalation_rules(self._conn)

    def upsert_escalation_rule(self, data: Dict[str, Any], *, actor: str = "admin") -> Dict[str, Any]:
        with self._lock:
            return upsert_escalation_rule(self._conn, data, actor=actor)

    def list_escalation_logs(self, *, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            return list_escalation_logs(self._conn, limit=limit)

    def evaluate_alert_escalations(self, *, dry_run: bool = False, actor: str = "operator", alert_hub: Any = None, now_epoch: Optional[float] = None) -> Dict[str, Any]:
        with self._lock:
            return evaluate_alert_escalations(self._conn, now_epoch=now_epoch, dry_run=dry_run, actor=actor, alert_hub=alert_hub)

    def get_camera_timeline(self, camera_id: int, *, limit: int = 50) -> Optional[Dict[str, Any]]:
        with self._lock:
            return build_camera_lifecycle_timeline(self._conn, camera_id, limit=limit)

    def list_oncall_shifts(self, *, at_hour: Optional[int] = None) -> Dict[str, Any]:
        with self._lock:
            return list_oncall_shifts(self._conn, at_hour=at_hour)

    def upsert_oncall_shift(self, data: Dict[str, Any], *, actor: str = "admin") -> Dict[str, Any]:
        with self._lock:
            return upsert_oncall_shift(self._conn, data, actor=actor)

    def delete_oncall_shift(self, shift_id: int) -> bool:
        with self._lock:
            return delete_oncall_shift(self._conn, shift_id)

    def get_firmware_audit_report(self) -> Dict[str, Any]:
        with self._lock:
            return get_firmware_audit_report(self._conn)

    def record_camera_firmware_batch(self, items: List[Dict[str, Any]], *, actor: str = "operator") -> Dict[str, Any]:
        with self._lock:
            return record_camera_firmware_batch(self._conn, items, actor=actor)

    def get_oncall_and_firmware_overview(self, *, at_hour: Optional[int] = None) -> Dict[str, Any]:
        with self._lock:
            onc = list_oncall_shifts(self._conn, at_hour=at_hour)
            fw = get_firmware_audit_report(self._conn)
        return {
            "oncall": {
                "evaluated_hour": onc["evaluated_hour"],
                "active_shift": onc["active_shift"],
                "active_channels": onc["active_channels"],
                "total_shifts": onc["total"],
            },
            "firmware": {
                "total_cameras": fw["total_cameras"],
                "compliant_count": fw["compliant_count"],
                "outdated_count": fw["outdated_count"],
                "config_drift_count": fw["config_drift_count"],
                "uninspected_count": fw["uninspected_count"],
                "compliance_rate_pct": fw["compliance_rate_pct"],
            },
        }

    def generate_firmware_upgrade_plan(self) -> Dict[str, Any]:
        with self._lock:
            return generate_firmware_upgrade_plan(self._conn)

    def create_firmware_drift_tickets(self, *, dry_run: bool = False, actor: str = "operator") -> Dict[str, Any]:
        with self._lock:
            return create_tickets_for_firmware_drift(self._conn, dry_run=dry_run, actor=actor)

    def schedule_firmware_maintenance(
        self,
        *,
        cabinet_filter: Optional[str] = None,
        auto_silence: bool = True,
        dry_run: bool = False,
        actor: str = "operator",
    ) -> Dict[str, Any]:
        with self._lock:
            return schedule_maintenance_for_firmware_plan(
                self._conn,
                cabinet_filter=cabinet_filter,
                auto_silence=auto_silence,
                dry_run=dry_run,
                actor=actor,
            )

    def create_report_archive(
        self,
        *,
        report_type: str,
        title: str,
        content_md: str,
        period_label: str = "",
        actor: str = "operator",
    ) -> Dict[str, Any]:
        with self._lock:
            return create_report_archive(
                self._conn,
                report_type=report_type,
                title=title,
                content_md=content_md,
                period_label=period_label,
                actor=actor,
            )

    def list_report_archives(self, *, report_type: Optional[str] = None, query: Optional[str] = None, limit: int = 30) -> List[Dict[str, Any]]:
        with self._lock:
            return list_report_archives(self._conn, report_type=report_type, query=query, limit=limit)

    def get_report_archive(self, archive_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            return get_report_archive(self._conn, archive_id)

    def batch_update_camera_tags(self, *, camera_ids: List[int], tags: List[str], mode: str = "add", actor: str = "operator") -> Dict[str, Any]:
        with self._lock:
            return batch_update_camera_tags(self._conn, camera_ids=camera_ids, tags=tags, mode=mode, actor=actor)

    def list_camera_tags_summary(self, *, tag_filter: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            return list_camera_tags_summary(self._conn, tag_filter=tag_filter)

    def probe_cameras_by_tag(self, *, tag: str, ports: Optional[List[int]] = None, timeout_sec: float = 0.2, apply_status: bool = False) -> Dict[str, Any]:
        with self._lock:
            return probe_cameras_by_tag(self._conn, tag=tag, ports=ports or (554, 8000, 80), timeout_sec=timeout_sec, apply_status=apply_status)

    def export_cameras_by_tag_csv(self, *, tag: str) -> bytes:
        with self._lock:
            return export_cameras_by_tag_csv(self._conn, tag=tag)

    def get_tags_and_archives_summary(self) -> Dict[str, Any]:
        with self._lock:
            tags = list_camera_tags_summary(self._conn)
            archives = list_report_archives(self._conn, limit=10)
        return {
            "total_tags": tags["total_tags"],
            "tags": tags["tags"][:20],
            "recent_archives_count": len(archives),
            "recent_archives": archives,
        }

    def delete_report_archive(self, archive_id: int) -> bool:
        with self._lock:
            return delete_report_archive(self._conn, archive_id)

    def prune_report_archives(self, *, keep_count: int = 50) -> int:
        with self._lock:
            return prune_report_archives(self._conn, keep_count=keep_count)

    def list_runbook_auto_triggers(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list_runbook_auto_triggers(self._conn)

    def upsert_runbook_auto_trigger(self, data: Dict[str, Any], *, actor: str = "admin") -> Dict[str, Any]:
        with self._lock:
            return upsert_runbook_auto_trigger(self._conn, data, actor=actor)

    def delete_runbook_auto_trigger(self, rule_id: int) -> bool:
        with self._lock:
            return delete_runbook_auto_trigger(self._conn, rule_id)

    def get_cabinet_sla_report(self) -> Dict[str, Any]:
        with self._lock:
            return build_cabinet_sla_report(self._conn)

    def support_activity(self, now: datetime) -> Tuple[dict, dict]:
        with self._lock:
            return query_activity(self._conn, now)

    def close(self) -> None:
        with self._lock:
            self._conn.close()


@dataclass
class McpSession:
    session_id: str
    created_at: float = field(default_factory=time.time)
    last_seen_at: float = field(default_factory=time.time)
    client_info: Dict[str, Any] = field(default_factory=dict)


class StreamableMcpCore:
    def __init__(self, repo: OpsRepository, session_ttl_sec: float = 1800.0, alert_hub: Optional[RealtimeAlertHub] = None, snapshot_dir: Optional[str] = None, server_ref: Any = None) -> None:
        self.repo = repo
        self.alert_hub = alert_hub
        self.snapshot_dir = snapshot_dir
        self.server_ref = server_ref
        self.rp = McpResourcesAndPrompts(repo=repo, server_ref=server_ref)
        self.session_ttl_sec = session_ttl_sec
        self._sessions: Dict[str, McpSession] = {}
        self._lock = threading.Lock()
        self._tools: Dict[str, Dict[str, Any]] = {
            "query_camera_ledger": {
                "description": "按汇集屏柜或在线状态检索摄像头台账（只读）",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "cabinet": {"type": "string", "description": "汇集屏柜关键字"},
                        "status": {"type": "string", "enum": ["online", "offline"]},
                    },
                },
                "handler": lambda args: self.repo.query_cameras(
                    cabinet=args.get("cabinet"), status=args.get("status")
                ),
            },
            "get_top_ir_hotspots": {
                "description": "获取红外测温 Top-N 热点与越限告警状态（只读）",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5},
                        "alerts_only": {"type": "boolean", "default": False},
                    },
                },
                "handler": lambda args: self.repo.query_top_hotspots(
                    limit=args.get("limit", 5), alerts_only=bool(args.get("alerts_only", False))
                ),
            },
            "search_ops_kb": {
                "description": "检索本地运维问题与解决方案知识库（只读）",
                "inputSchema": {
                    "type": "object",
                    "properties": {"keyword": {"type": "string"}},
                    "required": ["keyword"],
                },
                "handler": lambda args: self.repo.search_kb(keyword=str(args.get("keyword", ""))),
            },
            "get_governance_summary": {
                "description": "获取 45 端点治理契约校验结果与各汇集屏柜在线汇总（只读）",
                "inputSchema": {"type": "object", "properties": {}},
                "handler": lambda _args: {
                    "catalog": validate_catalog(),
                    "cabinets": self.repo.query_cabinet_stats(),
                },
            },
            "diagnose_ir_capture": {
                "description": "运行红外相机抓图失败自动诊断并关联运维知识库（只读）",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "active_probe": {"type": "boolean", "default": False}
                    },
                },
                "handler": lambda args: self.repo.diagnose_ir_capture(
                    active_probe=bool(args.get("active_probe", False))
                ),
            },
            "get_recent_alerts": {
                "description": "获取实时告警广播中心最近推送的超温/离线/抓图失败事件（只读）",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20}
                    },
                },
                "handler": lambda args: self.alert_hub.recent(limit=int(args.get("limit", 20))) if self.alert_hub else [],
            },
            "get_federation_summary": {
                "description": "获取局域网多节点运维工作台联邦巡检汇总与跨站红外告警（只读）",
                "inputSchema": {"type": "object", "properties": {}},
                "handler": lambda _args: self.repo.get_federation_summary(),
            },
            "get_latest_patrol_report": {
                "description": "获取最近一次定时巡检的汇总数据与 Markdown 巡检日报（只读）",
                "inputSchema": {"type": "object", "properties": {}},
                "handler": lambda _args: self.repo.get_patrol_run(None) or {"message": "尚无巡检记录"},
            },
            "list_alert_tickets": {
                "description": "查询 Alertmanager 闭环告警工单列表（只读）",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "status": {"type": "string", "enum": ["firing", "acked", "silenced", "resolved"]},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
                    },
                },
                "handler": lambda args: self.repo.list_alert_tickets(
                    status=args.get("status"), limit=int(args.get("limit", 20))
                ),
            },
            "get_storage_retention_status": {
                "description": "获取抓图快照磁盘占用与巡检留存配额状态（只读）",
                "inputSchema": {"type": "object", "properties": {}},
                "handler": lambda _args: self.repo.get_retention_status(snapshot_dir=self.snapshot_dir),
            },
            "list_runbook_executions": {
                "description": "查询自动化排障 Runbook 执行历史记录（只读）",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20}
                    },
                },
                "handler": lambda args: self.repo.list_runbook_executions(limit=int(args.get("limit", 20))),
            },
            "get_site_health_check": {
                "description": "执行 8 维度全站健康体检并获取 0-100 健康分与等级（只读）",
                "inputSchema": {"type": "object", "properties": {}},
                "handler": lambda _args: evaluate_site_health_check(self.server_ref) if self.server_ref else {"score": 0, "grade": "D"},
            },
            "get_patrol_scheduler_status": {
                "description": "查询后台定时巡检调度器启停状态、间隔秒数与累计运行次数（只读）",
                "inputSchema": {"type": "object", "properties": {}},
                "handler": lambda _args: self.server_ref.patrol_scheduler.status_dict() if self.server_ref else {"running": False},
            },
            "get_backup_scheduler_status": {
                "description": "查询后台定时脱敏热备调度状态、保留份数与外发通道概况（只读）",
                "inputSchema": {"type": "object", "properties": {}},
                "handler": lambda _args: {
                    "backup_scheduler": self.server_ref.backup_scheduler.status_dict(),
                    "notification_channels": len(self.server_ref.notifier.list_channels()),
                } if self.server_ref else {},
            },
            "get_cabinet_summary_report": {
                "description": "按汇集屏柜联合统计摄像头在线率、最高红外温度、越限点数与未闭环工单报表（只读）",
                "inputSchema": {"type": "object", "properties": {}},
                "handler": lambda _args: build_cabinet_summary_report(
                    cameras=self.repo.query_cameras(),
                    hotspots=self.repo.query_top_hotspots(limit=200),
                    tickets=self.repo.list_alert_tickets(limit=200),
                ),
            },
            "analyze_ir_temperature_trends": {
                "description": "分析红外测温温升斜率、单步跳变与高风险异常摄像头清单（只读）",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "rapid_rise_delta_c": {"type": "number", "default": 5.0}
                    },
                },
                "handler": lambda args: self.repo.analyze_ir_trends(
                    rapid_rise_delta_c=float(args.get("rapid_rise_delta_c", 5.0))
                ),
            },
            "list_maintenance_windows": {
                "description": "查询计划检修维护窗口日历及关联告警静默状态（只读）",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "status": {"type": "string", "enum": ["active", "completed"]},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
                    },
                },
                "handler": lambda args: self.repo.list_maintenance_windows(
                    status=args.get("status"), limit=int(args.get("limit", 20))
                ),
            },
            "get_latest_shift_handover": {
                "description": "获取最近一次值班员交接班日志及继承的未闭环工单/检修窗口快照（只读）",
                "inputSchema": {"type": "object", "properties": {}},
                "handler": lambda _args: (
                    self.repo.get_shift_handover(int(self.repo.list_shift_handovers(limit=1)[0]["id"]))
                    if self.repo.list_shift_handovers(limit=1)
                    else {"message": "尚无交接班记录"}
                ),
            },
            "get_federation_sync_status": {
                "description": "查询多节点联邦周期同步调度器状态与最近同步快照（只读）",
                "inputSchema": {"type": "object", "properties": {}},
                "handler": lambda _args: {
                    "scheduler": self.server_ref.federation_sync.status_dict(),
                    "recent_snapshots": self.repo.list_federation_snapshots(limit=5),
                } if self.server_ref else {},
            },
            "get_thermal_profiles_status": {
                "description": "查询红外测温阈值模板库与当前生效基线状态（只读）",
                "inputSchema": {"type": "object", "properties": {}},
                "handler": lambda _args: self.repo.list_thermal_profiles(),
            },
            "get_ledger_revision_history": {
                "description": "查询摄像头台账变更历史版本快照清单（只读）",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "camera_id": {"type": "integer"},
                        "limit": {"type": "integer", "default": 20},
                    },
                },
                "handler": lambda args: self.repo.list_ledger_revisions(
                    camera_id=args.get("camera_id"), limit=int(args.get("limit", 20))
                ),
            },
            "get_cabinet_threshold_overrides": {
                "description": "查询按汇集屏柜差异化覆写的红外测温阈值列表（只读）",
                "inputSchema": {"type": "object", "properties": {}},
                "handler": lambda _args: self.repo.list_cabinet_overrides(),
            },
            "run_ledger_quality_audit": {
                "description": "执行摄像头台账与红外热点跨表质量审计（重复IP/通道冲突/孤立测温源）（只读）",
                "inputSchema": {"type": "object", "properties": {}},
                "handler": lambda _args: self.repo.audit_ledger_quality(),
            },
            "get_failover_history": {
                "description": "查询多节点联邦主备故障转移历史记录与冷却防抖状态（只读）",
                "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 20}}},
                "handler": lambda args: self.server_ref.failover_ctrl.list_events(limit=int(args.get("limit", 20))) if self.server_ref else [],
            },
            "get_federation_sync_trends": {
                "description": "分析多节点联邦周期同步快照的健康率、延迟与稳定性趋势（只读）",
                "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 30}}},
                "handler": lambda args: analyze_federation_sync_trends(self.repo._conn, limit=int(args.get("limit", 30))),
            },
            "validate_ledger_field_rules": {
                "description": "按已启用的自定义扩展字段规则批量校验摄像头台账合规性（只读）",
                "inputSchema": {"type": "object", "properties": {}},
                "handler": lambda _args: validate_ledger_against_rules(self.repo._conn),
            },
            "get_compliance_summary": {
                "description": "汇总摄像头台账质量分、扩展字段合规率与 Schema 迁移状态（只读）",
                "inputSchema": {"type": "object", "properties": {}},
                "handler": lambda _args: self.repo.get_compliance_summary(),
            },
            "get_milestone_release_summary": {
                "description": "查询 P201-P360 整阶段 150 端点里程碑与全端统计摘要（只读）",
                "inputSchema": {"type": "object", "properties": {}},
                "handler": lambda _args: build_milestone_release_summary(self.server_ref) if self.server_ref else {},
            },
            "get_alert_escalation_status": {
                "description": "查询告警工单 SLA 超时升级规则与最近升级日志（只读）",
                "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 20}}},
                "handler": lambda args: {
                    "rules": self.repo.list_escalation_rules(),
                    "recent_logs": self.repo.list_escalation_logs(limit=int(args.get("limit", 20))),
                },
            },
            "get_escalation_scheduler_status": {
                "description": "查询告警工单 SLA 升级后台守护调度器启停态、间隔与累计升级数（只读）",
                "inputSchema": {"type": "object", "properties": {}},
                "handler": lambda _args: self.server_ref.escalation_scheduler.status_dict() if self.server_ref else {},
            },
            "get_camera_lifecycle_timeline": {
                "description": "按摄像头 ID 聚合红外测温、告警工单、SLA升级、检修与台账修订全生命周期时间线（只读）",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "camera_id": {"type": "integer", "minimum": 1},
                        "limit": {"type": "integer", "default": 30},
                    },
                    "required": ["camera_id"],
                },
                "handler": lambda args: self.repo.get_camera_timeline(int(args["camera_id"]), limit=int(args.get("limit", 30))) or {"error": "CAMERA_NOT_FOUND"},
            },
            "get_oncall_and_firmware_overview": {
                "description": "汇总当前生效值班排班/外发路由及摄像头固件与配置基线合规概览（只读）",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "hour": {"type": "integer", "minimum": 0, "maximum": 23},
                    },
                },
                "handler": lambda args: self.repo.get_oncall_and_firmware_overview(
                    at_hour=int(args["hour"]) if args.get("hour") is not None else None
                ),
            },
            "get_firmware_upgrade_plan": {
                "description": "按汇集屏柜与目标固件基线生成摄像头升级整改计划草稿（只读）",
                "inputSchema": {"type": "object", "properties": {}},
                "handler": lambda _args: self.repo.generate_firmware_upgrade_plan(),
            },
            "get_oncall_routing_summary": {
                "description": "汇总当前值班排班、命中的外发通道与待整改固件批次数（只读）",
                "inputSchema": {
                    "type": "object",
                    "properties": {"hour": {"type": "integer", "minimum": 0, "maximum": 23}},
                },
                "handler": lambda args: {
                    "route": resolve_oncall_alert_route(
                        self.repo._conn,
                        self.server_ref.notifier,
                        at_hour=int(args["hour"]) if args.get("hour") is not None else None,
                    ) if self.server_ref else {},
                    "upgrade_plan_batches": self.repo.generate_firmware_upgrade_plan().get("batches_count", 0),
                },
            },
            "get_tags_and_archives_summary": {
                "description": "汇总摄像头台账标签分布与最近归档的运维报告清单（只读）",
                "inputSchema": {"type": "object", "properties": {}},
                "handler": lambda _args: self.repo.get_tags_and_archives_summary(),
            },
            "get_p400_milestone_signoff": {
                "description": "导出 P1-P400 400阶段全周期终验封版指标与五大后台调度器状态（只读）",
                "inputSchema": {"type": "object", "properties": {}},
                "handler": lambda _args: build_p400_grand_signoff(self.server_ref) if self.server_ref else {},
            },
            "get_cabinet_sla_mttr_report": {
                "description": "按汇集屏柜统计摄像头在线 SLA 可用率、红外越限与工单 MTTR 平均修复时间（只读）",
                "inputSchema": {"type": "object", "properties": {}},
                "handler": lambda _args: self.repo.get_cabinet_sla_report(),
            },
            "get_periodic_ops_report_summary": {
                "description": "汇总全站周期运维周报/月报核心 KPI、屏柜 SLA/MTTR 与五大调度器状态（只读）",
                "inputSchema": {
                    "type": "object",
                    "properties": {"period": {"type": "string", "enum": ["weekly", "monthly"], "default": "weekly"}},
                },
                "handler": lambda args: build_periodic_ops_summary(self.server_ref, period=str(args.get("period", "weekly"))) if self.server_ref else {},
            },
        }

    def list_tools_metadata(self) -> List[Dict[str, Any]]:
        return [
            {"name": name, "description": meta["description"], "inputSchema": meta["inputSchema"]}
            for name, meta in self._tools.items()
        ]

    def _prune_expired(self) -> None:
        now = time.time()
        expired = [sid for sid, s in self._sessions.items() if now - s.last_seen_at > self.session_ttl_sec]
        for sid in expired:
            del self._sessions[sid]

    def create_session(self, client_info: Optional[Dict[str, Any]] = None) -> McpSession:
        with self._lock:
            self._prune_expired()
            sid = uuid.uuid4().hex
            session = McpSession(session_id=sid, client_info=client_info or {})
            self._sessions[sid] = session
            return session

    def touch_session(self, session_id: Optional[str]) -> Optional[McpSession]:
        if not session_id:
            return None
        with self._lock:
            self._prune_expired()
            sess = self._sessions.get(session_id)
            if sess:
                sess.last_seen_at = time.time()
            return sess

    def delete_session(self, session_id: Optional[str]) -> bool:
        if not session_id:
            return False
        with self._lock:
            return self._sessions.pop(session_id, None) is not None

    def prune_sessions(self, *, force_all: bool = False) -> Dict[str, int]:
        with self._lock:
            before = len(self._sessions)
            if force_all:
                self._sessions.clear()
            else:
                self._prune_expired()
            after = len(self._sessions)
        return {"pruned": before - after, "remaining": after}

    def active_session_count(self) -> int:
        with self._lock:
            self._prune_expired()
            return len(self._sessions)

    def list_sessions_summary(self) -> List[Dict[str, Any]]:
        with self._lock:
            self._prune_expired()
            return [
                {
                    "session_id": s.session_id,
                    "created_at": s.created_at,
                    "last_seen_at": s.last_seen_at,
                    "client_info": s.client_info,
                }
                for s in self._sessions.values()
            ]

    def handle_rpc(
        self, payload: Dict[str, Any], session_id: Optional[str]
    ) -> Tuple[int, Optional[Dict[str, Any]], Optional[str]]:
        if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0" or "method" not in payload:
            return 400, self._err(payload.get("id") if isinstance(payload, dict) else None, -32600, "Invalid Request"), session_id

        req_id = payload.get("id")
        method = payload.get("method")
        params = payload.get("params") or {}

        if method == "initialize":
            session = self.create_session(params.get("clientInfo"))
            result = {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}, "resources": {"subscribe": False, "listChanged": False}, "prompts": {"listChanged": False}},
                "serverInfo": {"name": "ops-camledger-mcp", "version": SERVER_VERSION},
            }
            return 200, {"jsonrpc": "2.0", "id": req_id, "result": result}, session.session_id

        if session_id and not self.touch_session(session_id):
            return 404, self._err(req_id, -32001, "Session not found or expired"), None

        if method == "notifications/initialized":
            return 202, None, session_id

        if method == "ping":
            return 200, {"jsonrpc": "2.0", "id": req_id, "result": {"pong": True}}, session_id

        if method == "resources/list":
            return 200, {"jsonrpc": "2.0", "id": req_id, "result": {"resources": self.rp.list_resources()}}, session_id

        if method == "resources/read":
            uri = str(params.get("uri", "")).strip()
            res = self.rp.read_resource(uri)
            if res is None:
                return 200, self._err(req_id, -32002, f"Resource not found: {uri}"), session_id
            return 200, {"jsonrpc": "2.0", "id": req_id, "result": res}, session_id

        if method == "prompts/list":
            return 200, {"jsonrpc": "2.0", "id": req_id, "result": {"prompts": self.rp.list_prompts()}}, session_id

        if method == "prompts/get":
            pname = str(params.get("name", "")).strip()
            pargs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            res = self.rp.get_prompt(pname, pargs)
            if res is None:
                return 200, self._err(req_id, -32602, f"Unknown prompt: {pname}"), session_id
            return 200, {"jsonrpc": "2.0", "id": req_id, "result": res}, session_id

        if method == "tools/list":
            return 200, {"jsonrpc": "2.0", "id": req_id, "result": {"tools": self.list_tools_metadata()}}, session_id

        if method == "tools/call":
            tool_name = params.get("name")
            arguments = params.get("arguments") or {}
            if tool_name not in self._tools:
                return 200, self._err(req_id, -32601, f"Unknown tool: {tool_name}"), session_id
            try:
                data = self._tools[tool_name]["handler"](arguments)
                result = {
                    "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                    "isError": False,
                }
                return 200, {"jsonrpc": "2.0", "id": req_id, "result": result}, session_id
            except Exception as exc:
                return 200, {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"Tool execution error: {exc}"}],
                        "isError": True,
                    },
                }, session_id

        return 200, self._err(req_id, -32601, f"Method not found: {method}"), session_id

    @staticmethod
    def _err(req_id: Any, code: int, message: str) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


class OpsGovernanceHttpServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(
        self,
        server_address: Tuple[str, int],
        repo: OpsRepository,
        policy: Optional[SecurityPolicy] = None,
        auth_manager: Optional[AdminAuthManager] = None,
        mcp_session_ttl_sec: float = 1800.0,
        webhook_secret: Optional[str] = None,
        snapshot_dir: Optional[str] = None,
        tls_cert_path: Optional[str] = None,
        tls_key_path: Optional[str] = None,
        backup_dir: Optional[str] = None,
    ) -> None:
        self.repo = repo
        self.policy = policy or SecurityPolicy()
        self.auth = auth_manager or AdminAuthManager(static_token=self.policy.admin_token, db_conn=repo._conn, db_lock=repo._lock)
        self.alert_hub = RealtimeAlertHub(max_history=200)
        self.snapshot_dir = snapshot_dir
        self.capture_manager = CameraCaptureManager(snapshot_dir=snapshot_dir)
        self.webhook_secret = webhook_secret
        self.patrol_scheduler = PatrolScheduler(repo=repo, capture_manager=self.capture_manager, alert_hub=self.alert_hub)
        self.runbook_engine = RunbookWorkflowEngine(repo=repo, capture_manager=self.capture_manager, alert_hub=self.alert_hub)
        self.notifier = OutboundNotifierManager(db_conn=repo._conn, db_lock=repo._lock, policy=self.policy)
        self.alert_bridge = AlertOutboundBridge(hub=self.alert_hub, notifier=self.notifier, enabled=True, min_severity="warning")
        self.backup_scheduler = AutoBackupScheduler(repo=repo, backup_dir=backup_dir)
        self.federation_sync = FederationSyncScheduler(repo=repo, alert_hub=self.alert_hub)
        self.failover_ctrl = FailoverStateController(db_conn=repo._conn, db_lock=repo._lock, cooldown_sec=30.0)
        self.escalation_scheduler = AlertEscalationScheduler(repo=repo, alert_hub=self.alert_hub)
        self.archive_scheduler = ReportArchiveScheduler(server_ref=self, repo=repo)
        self.mcp = StreamableMcpCore(repo, session_ttl_sec=mcp_session_ttl_sec, alert_hub=self.alert_hub, snapshot_dir=snapshot_dir, server_ref=self)
        self.started_at = time.time()
        self.tls_enabled = False
        self.tls_info: Dict[str, Any] = {"enabled": False, "protocol": "http"}
        self.last_smoke_report: Dict[str, Any] = {
            "status": "not_run_yet",
            "checked_at": None,
            "checks": [],
        }
        super().__init__(server_address, _OpsRequestHandler)
        if tls_cert_path and tls_key_path:
            ssl_ctx = build_server_ssl_context(tls_cert_path, tls_key_path)
            self.socket = ssl_ctx.wrap_socket(self.socket, server_side=True)
            self.tls_enabled = True
            cert_meta = inspect_certificate(tls_cert_path, key_path=tls_key_path)
            self.tls_info = {"enabled": True, "protocol": "https", "min_tls": "TLSv1.2", **cert_meta}

    def server_close(self) -> None:
        try:
            self.patrol_scheduler.stop()
        except Exception:
            pass
        try:
            self.backup_scheduler.stop()
        except Exception:
            pass
        try:
            self.alert_bridge.stop()
        except Exception:
            pass
        try:
            self.federation_sync.stop()
        except Exception:
            pass
        try:
            self.escalation_scheduler.stop()
        except Exception:
            pass
        try:
            self.archive_scheduler.stop()
        except Exception:
            pass
        super().server_close()

    def run_internal_smoke_check(self) -> Dict[str, Any]:
        """GOV-06: 内部快速健康与契约巡检（无外部回环阻塞，适用于桌面端一键巡检）。"""
        t0 = time.perf_counter()
        ready_ok, ready_detail = self.repo.check_ready()
        cat = validate_catalog()
        diag = self.repo.diagnose_ir_capture(active_probe=False)
        checks = [
            {"name": "sqlite_readyz", "passed": ready_ok, "detail": ready_detail},
            {"name": "catalog_200_endpoints", "passed": cat["valid"] and cat["total"] == 200, "detail": f"total={cat['total']}"},
            {"name": "ir_diagnostics_runnable", "passed": True, "detail": f"status={diag['status']}, findings={diag['findings_count']}"},
            {"name": "mcp_tools_registered", "passed": len(self.mcp.list_tools_metadata()) >= 5, "detail": f"tools={len(self.mcp.list_tools_metadata())}"},
        ]
        report = {
            "status": "passed" if all(c["passed"] for c in checks) else "failed",
            "gate_passed": all(c["passed"] for c in checks),
            "passed_count": sum(1 for c in checks if c["passed"]),
            "total_count": len(checks),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
            "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "checks": checks,
        }
        self.last_smoke_report = report
        return report


class _OpsRequestHandler(BaseHTTPRequestHandler):
    server: OpsGovernanceHttpServer

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_raw(
        self,
        status: int,
        raw: bytes,
        content_type: str,
        request_id: str,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        headers = build_security_headers(self.server.policy, request_id=request_id, extra=extra_headers)
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _send_json(self, status: int, body: Any, request_id: str, extra_headers: Optional[Dict[str, str]] = None) -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self._send_raw(status, raw, "application/json; charset=utf-8", request_id, extra_headers)

    def _send_sse(self, status: int, event_data: Dict[str, Any], request_id: str, extra_headers: Optional[Dict[str, str]] = None) -> None:
        frame = f"event: message\ndata: {json.dumps(event_data, ensure_ascii=False)}\n\n".encode("utf-8")
        self._send_raw(status, frame, "text/event-stream; charset=utf-8", request_id, extra_headers)

    def _read_json_body(self, rid: str) -> Optional[Dict[str, Any]]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            obj = json.loads(raw.decode("utf-8"))
            if not isinstance(obj, dict):
                raise ValueError("JSON_OBJECT_REQUIRED")
            return obj
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return None

    def _require_role(self, required_role: str, actor: Optional[str], rid: str) -> bool:
        if actor is None:
            self._send_json(401, {"ok": False, "code": "ADMIN_TOKEN_REQUIRED", "request_id": rid}, rid)
            return False
        role = getattr(self, "_actor_role", None)
        if not self.server.auth.has_role(role, required_role):
            self.server.auth.record_audit(actor, "rbac.denied", self.path, "denied", f"role={role},required={required_role}")
            self._send_json(
                403,
                {"ok": False, "code": "INSUFFICIENT_ROLE", "role": role, "required_role": required_role, "request_id": rid},
                rid,
            )
            return False
        return True

    def _guard(self, method: str) -> Tuple[bool, str, str, Dict[str, List[str]], Optional[str]]:
        parsed = urlparse(self.path)
        rid = self.headers.get("X-Request-Id") or uuid.uuid4().hex
        content_len = int(self.headers.get("Content-Length", "0") or "0")
        ident = self.server.auth.verify_bearer_identity(self.headers.get("Authorization"))
        actor = ident["username"] if ident else None
        self._actor_role = ident["role"] if ident else None

        allowed, status, reason = evaluate_request_guard(
            policy=self.server.policy,
            client_ip=self.client_address[0],
            method=method,
            path=parsed.path,
            headers=dict(self.headers.items()),
            content_length=content_len,
            allow_post_paths=("/mcp", "/api/v1/auth/login", "/api/v1/webhooks/alertmanager"),
            authenticated_admin=(actor is not None),
        )
        if not allowed:
            # 消费小体积被拒请求体，避免内核 TCP 接收缓冲区残留未读数据导致客户端收到 RST
            if status != 413 and 0 < content_len <= 65536:
                try:
                    self.rfile.read(content_len)
                except Exception:
                    pass
            extra = {"Connection": "close"} if status == 413 else None
            if status == 413:
                self.close_connection = True
            self._send_json(status, {"ok": False, "code": reason, "request_id": rid}, rid, extra_headers=extra)
            return False, rid, parsed.path, {}, None
        return True, rid, parsed.path, parse_qs(parsed.query), actor

    def do_GET(self) -> None:
        ok, rid, path, qs, actor = self._guard("GET")
        if not ok:
            return

        if path in ("/api/v1/healthz", "/api/v1/livez"):
            self._send_json(200, {"ok": True, "status": "alive", "uptime_sec": round(time.time() - self.server.started_at, 2), "request_id": rid}, rid)
            return

        if path == "/api/v1/readyz":
            ready, detail = self.server.repo.check_ready()
            self._send_json(
                200 if ready else 503,
                {"ok": ready, "status": "ready" if ready else "degraded", "checks": detail, "mcp_sessions": self.server.mcp.active_session_count(), "request_id": rid},
                rid,
            )
            return

        if path == "/api/v1/version":
            self._send_json(200, {"ok": True, "version": SERVER_VERSION, "mcp_protocol": MCP_PROTOCOL_VERSION, "request_id": rid}, rid)
            return

        if path == "/metrics":
            recent_runs = self.server.repo.list_patrol_runs(limit=1)
            text = render_prometheus_metrics(
                cameras=self.server.repo.query_cameras(),
                hotspots=self.server.repo.query_top_hotspots(limit=20),
                active_mcp_sessions=self.server.mcp.active_session_count(),
                uptime_sec=time.time() - self.server.started_at,
                tickets=self.server.repo.list_alert_tickets(limit=200),
                active_silences_count=len(self.server.repo.list_alert_silences(include_expired=False)),
                latest_patrol=recent_runs[0] if recent_runs else None,
                storage_status=self.server.repo.get_retention_status(snapshot_dir=self.server.snapshot_dir),
                quality_score=self.server.repo.get_compliance_summary()["quality"]["quality_score"],
                field_rule_violations=self.server.repo.get_compliance_summary()["field_rules"]["violations_count"],
                escalations_total=len(self.server.repo.list_escalation_logs(limit=200)),
                cabinet_sla_items=self.server.repo.get_cabinet_sla_report().get("items", []),
                schedulers_running_count=sum(
                    1 for s in (
                        self.server.patrol_scheduler,
                        self.server.backup_scheduler,
                        self.server.federation_sync,
                        self.server.escalation_scheduler,
                        self.server.archive_scheduler,
                    ) if s.status_dict().get("running")
                ),
            )
            self._send_raw(200, text.encode("utf-8"), "text/plain; version=0.0.4; charset=utf-8", rid)
            return

        if path == "/api/v1/governance/routes":
            routes = list_catalog_dicts()
            self._send_json(200, {"ok": True, "count": len(routes), "routes": routes, "request_id": rid}, rid)
            return

        if path == "/api/v1/governance/openapi.json":
            self._send_json(200, export_openapi_spec(version=SERVER_VERSION), rid)
            return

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
            return

        if path == "/api/v1/governance/smoke-status":
            self._send_json(200, {"ok": True, **self.server.last_smoke_report, "request_id": rid}, rid)
            return

        if path == "/api/v1/governance/summary":
            self._send_json(200, {"ok": True, "catalog": validate_catalog(), "cabinets": self.server.repo.query_cabinet_stats(), "request_id": rid}, rid)
            return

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
            return

        if path == "/api/v1/governance/audit-logs/export":
            if not self._require_role("admin", actor, rid):
                return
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
            return

        if path == "/api/v1/cameras":
            rows = self.server.repo.query_cameras(cabinet=qs.get("cabinet", [None])[0], status=qs.get("status", [None])[0])
            self._send_json(200, {"ok": True, "total": len(rows), "items": rows, "request_id": rid}, rid)
            return

        if path == "/api/v1/cameras/cabinets":
            rows = self.server.repo.query_cabinet_stats()
            self._send_json(200, {"ok": True, "total": len(rows), "items": rows, "request_id": rid}, rid)
            return

        if path == "/api/v1/cameras/offline":
            rows = self.server.repo.query_cameras(status="offline")
            self._send_json(200, {"ok": True, "total": len(rows), "items": rows, "request_id": rid}, rid)
            return

        if path == "/api/v1/cameras/export/template":
            custom_param = qs.get("custom_fields", [""])[0]
            custom_fields = [c.strip() for c in custom_param.split(",") if c.strip()] if custom_param else None
            raw_csv = generate_csv_template(custom_fields=custom_fields, include_sample_row=True)
            self._send_raw(
                200,
                raw_csv,
                "text/csv; charset=utf-8",
                rid,
                extra_headers={"Content-Disposition": 'attachment; filename="camera_ledger_template.csv"'},
            )
            return

        m_cam = _RE_CAMERA_ID.match(path)
        if m_cam:
            item = self.server.repo.get_camera(int(m_cam.group(1)))
            if not item:
                self._send_json(404, {"ok": False, "code": "CAMERA_NOT_FOUND", "request_id": rid}, rid)
                return
            self._send_json(200, {"ok": True, "item": item, "request_id": rid}, rid)
            return

        if path == "/api/v1/ir/hotspots":
            limit = int(qs.get("limit", ["5"])[0])
            rows = self.server.repo.query_top_hotspots(limit=limit)
            self._send_json(200, {"ok": True, "total": len(rows), "items": rows, "request_id": rid}, rid)
            return

        if path == "/api/v1/ir/hotspots/alerts":
            rows = self.server.repo.query_top_hotspots(limit=20, alerts_only=True)
            self._send_json(200, {"ok": True, "total": len(rows), "items": rows, "request_id": rid}, rid)
            return

        m_hist = _RE_IR_HISTORY.match(path)
        if m_hist:
            limit = int(qs.get("limit", ["30"])[0])
            hist = self.server.repo.get_camera_ir_history(int(m_hist.group(1)), limit=limit)
            if not hist:
                self._send_json(404, {"ok": False, "code": "CAMERA_NOT_FOUND", "request_id": rid}, rid)
                return
            self._send_json(200, {"ok": True, **hist, "request_id": rid}, rid)
            return

        if path == "/api/v1/ir/thresholds":
            rows = self.server.repo.list_ir_thresholds()
            self._send_json(200, {"ok": True, "total": len(rows), "items": rows, "request_id": rid}, rid)
            return

        if path == "/api/v1/ir/alertmanager-rules":
            self._send_raw(200, generate_alertmanager_rules_yaml().encode("utf-8"), "application/x-yaml; charset=utf-8", rid)
            return

        if path == "/api/v1/ir/grafana-dashboard":
            uid = qs.get("datasource_uid", ["prometheus-ops"])[0]
            self._send_json(200, generate_grafana_dashboard_json(datasource_uid=uid), rid)
            return

        if path == "/api/v1/ir/capture-diagnostics":
            active_probe = qs.get("active_probe", ["0"])[0].lower() in ("1", "true", "yes")
            diag = self.server.repo.diagnose_ir_capture(active_probe=active_probe)
            self._send_json(200, {"ok": True, **diag, "request_id": rid}, rid)
            return

        if path == "/api/v1/kb/articles":
            rows = self.server.repo.search_kb(keyword=qs.get("q", [""])[0])
            self._send_json(200, {"ok": True, "total": len(rows), "items": rows, "request_id": rid}, rid)
            return

        if path == "/api/v1/kb/categories":
            cats = self.server.repo.list_kb_categories()
            self._send_json(200, {"ok": True, "total": len(cats), "items": cats, "request_id": rid}, rid)
            return

        m_kb = _RE_KB_ID.match(path)
        if m_kb:
            art = self.server.repo.get_kb_article(int(m_kb.group(1)))
            if not art:
                self._send_json(404, {"ok": False, "code": "KB_NOT_FOUND", "request_id": rid}, rid)
                return
            self._send_json(200, {"ok": True, "item": art, "request_id": rid}, rid)
            return

        if path == "/api/v1/mcp/tools":
            tools = self.server.mcp.list_tools_metadata()
            self._send_json(200, {"ok": True, "total": len(tools), "tools": tools, "request_id": rid}, rid)
            return

        if path == "/api/v1/mcp/sessions":
            sessions = self.server.mcp.list_sessions_summary()
            self._send_json(200, {"ok": True, "total": len(sessions), "sessions": sessions, "request_id": rid}, rid)
            return

        if path == "/api/v1/backup/sqlite-meta":
            meta = self.server.repo.get_backup_meta()
            self._send_json(200, {"ok": True, **meta, "request_id": rid}, rid)
            return

        if path == "/api/v1/events/recent":
            limit = int(qs.get("limit", ["20"])[0])
            after_id = int(qs.get("after_id", ["0"])[0])
            items = self.server.alert_hub.recent(limit=limit, after_id=after_id)
            self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
            return

        if path == "/api/v1/events/stream":
            last_hdr = self.headers.get("Last-Event-ID") or qs.get("last_event_id", ["0"])[0]
            try:
                last_id = int(last_hdr or "0")
            except ValueError:
                last_id = 0
            once_mode = qs.get("once", ["0"])[0].lower() in ("1", "true", "yes")
            max_events = int(qs.get("max_events", ["1" if once_mode else "0"])[0])
            wait_sec = min(15.0, float(qs.get("wait_sec", ["0.2" if once_mode else "5.0"])[0]))

            sub_id, q, replay = self.server.alert_hub.subscribe(last_event_id=last_id)
            headers = build_security_headers(
                self.server.policy,
                request_id=rid,
                extra={"X-Accel-Buffering": "no"},
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Connection", "close" if max_events > 0 else "keep-alive")
            for k, v in headers.items():
                self.send_header(k, v)
            self.end_headers()

            sent = 0
            try:
                for ev in replay:
                    self.wfile.write(ev.to_sse_frame())
                    self.wfile.flush()
                    sent += 1
                    if max_events > 0 and sent >= max_events:
                        return

                if max_events > 0:
                    deadline = time.time() + wait_sec
                    while sent < max_events and time.time() < deadline:
                        rem = max(0.02, deadline - time.time())
                        try:
                            ev = q.get(timeout=rem)
                            self.wfile.write(ev.to_sse_frame())
                            self.wfile.flush()
                            sent += 1
                        except Exception:
                            break
                    if sent == 0:
                        hb = ("event: heartbeat\ndata: " + json.dumps({"ok": True, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}) + "\n\n").encode("utf-8")
                        self.wfile.write(hb)
                        self.wfile.flush()
                else:
                    # 持续订阅流：最多发送 60 轮心跳/事件后优雅结束，避免僵死线程
                    for _ in range(60):
                        try:
                            ev = q.get(timeout=wait_sec)
                            self.wfile.write(ev.to_sse_frame())
                        except Exception:
                            self.wfile.write(b": heartbeat\n\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                self.server.alert_hub.unsubscribe(sub_id)
                self.close_connection = True
            return

        if path == "/api/v1/federation/nodes":
            nodes = self.server.repo.list_federation_nodes()
            self._send_json(200, {"ok": True, "total": len(nodes), "items": nodes, "request_id": rid}, rid)
            return

        if path == "/api/v1/federation/summary":
            timeout_sec = min(10.0, float(qs.get("timeout", ["2.0"])[0]))
            summary = self.server.repo.get_federation_summary(timeout_sec=timeout_sec)
            if summary["degraded_nodes"] > 0:
                self.server.alert_hub.publish(
                    event_type="federation_degraded",
                    severity="warning",
                    source="federation_aggregator",
                    message=f"局域网联邦巡检发现 {summary['degraded_nodes']} 个节点不可达或降级",
                    payload={"degraded_nodes": summary["degraded_nodes"], "total_nodes": summary["total_nodes"]},
                )
            self._send_json(200, {"ok": True, **summary, "request_id": rid}, rid)
            return

        if path == "/api/v1/patrol/runs":
            limit = int(qs.get("limit", ["20"])[0])
            items = self.server.repo.list_patrol_runs(limit=limit)
            self._send_json(
                200,
                {"ok": True, "total": len(items), "scheduler": self.server.patrol_scheduler.status_dict(), "items": items, "request_id": rid},
                rid,
            )
            return

        m_pat = _RE_PATROL_REPORT.match(path)
        if m_pat:
            rid_num = int(m_pat.group(1))
            rec = self.server.repo.get_patrol_run(rid_num)
            if not rec:
                self._send_json(404, {"ok": False, "code": "PATROL_RUN_NOT_FOUND", "request_id": rid}, rid)
                return
            fmt = qs.get("format", ["markdown"])[0].lower()
            if fmt == "html":
                self._send_raw(200, rec["report_html"].encode("utf-8"), "text/html; charset=utf-8", rid)
            elif fmt == "json":
                self._send_json(200, {"ok": True, "run": rec, "request_id": rid}, rid)
            else:
                self._send_raw(200, rec["report_md"].encode("utf-8"), "text/markdown; charset=utf-8", rid)
            return

        if path == "/api/v1/alerts/tickets":
            status_f = qs.get("status", [None])[0]
            limit = int(qs.get("limit", ["50"])[0])
            items = self.server.repo.list_alert_tickets(status=status_f, limit=limit)
            self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
            return

        if path == "/api/v1/alerts/silences":
            include_exp = qs.get("include_expired", ["0"])[0].lower() in ("1", "true")
            items = self.server.repo.list_alert_silences(include_expired=include_exp)
            self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
            return

        if path == "/api/v1/patrol/latest/report":
            rec = self.server.repo.get_patrol_run(None)
            if not rec:
                self._send_json(404, {"ok": False, "code": "NO_PATROL_RUN_YET", "request_id": rid}, rid)
                return
            fmt = qs.get("format", ["markdown"])[0].lower()
            if fmt == "html":
                self._send_raw(200, rec["report_html"].encode("utf-8"), "text/html; charset=utf-8", rid)
            elif fmt == "json":
                self._send_json(200, {"ok": True, "run": rec, "request_id": rid}, rid)
            else:
                self._send_raw(200, rec["report_md"].encode("utf-8"), "text/markdown; charset=utf-8", rid)
            return

        if path == "/api/v1/storage/retention/status":
            st = self.server.repo.get_retention_status(snapshot_dir=self.server.snapshot_dir)
            self._send_json(200, {"ok": True, **st, "request_id": rid}, rid)
            return

        if path == "/dashboard":
            html_bytes = render_readonly_dashboard_html(version=SERVER_VERSION).encode("utf-8")
            self._send_raw(
                200,
                html_bytes,
                "text/html; charset=utf-8",
                rid,
                extra_headers={"Content-Security-Policy": DASHBOARD_CSP},
            )
            return

        if path == "/api/v1/runbooks/executions":
            limit = int(qs.get("limit", ["20"])[0])
            items = self.server.repo.list_runbook_executions(limit=limit)
            self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
            return

        m_rb = _RE_RUNBOOK_ID.match(path)
        if m_rb:
            rec = self.server.repo.get_runbook_execution(int(m_rb.group(1)))
            if not rec:
                self._send_json(404, {"ok": False, "code": "RUNBOOK_EXECUTION_NOT_FOUND", "request_id": rid}, rid)
                return
            self._send_json(200, {"ok": True, "execution": rec, "request_id": rid}, rid)
            return

        if path == "/api/v1/auth/me":
            if not self._require_role("viewer", actor, rid):
                return
            self._send_json(
                200,
                {"ok": True, "username": actor, "role": getattr(self, "_actor_role", "viewer"), "request_id": rid},
                rid,
            )
            return

        if path == "/api/v1/auth/users":
            if not self._require_role("admin", actor, rid):
                return
            users = self.server.auth.list_users()
            self._send_json(200, {"ok": True, "total": len(users), "items": users, "request_id": rid}, rid)
            return

        if path == "/api/v1/security/tls-status":
            self._send_json(200, {"ok": True, **self.server.tls_info, "request_id": rid}, rid)
            return

        if path == "/api/v1/diagnostics/health-check":
            hc = evaluate_site_health_check(self.server)
            self._send_json(200, {"ok": True, **hc, "request_id": rid}, rid)
            return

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
            return

        if path == "/api/v1/patrol/scheduler":
            self._send_json(200, {"ok": True, "scheduler": self.server.patrol_scheduler.status_dict(), "request_id": rid}, rid)
            return

        if path == "/api/v1/notifications/channels":
            items = self.server.notifier.list_channels()
            self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
            return

        if path == "/api/v1/notifications/outbox":
            status_f = qs.get("status", [None])[0]
            limit = int(qs.get("limit", ["50"])[0])
            items = self.server.notifier.list_outbox(status=status_f, limit=limit)
            self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
            return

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
            return

        if path == "/api/v1/notifications/bridge":
            self._send_json(200, {"ok": True, "bridge": self.server.alert_bridge.status_dict(), "request_id": rid}, rid)
            return

        if path == "/api/v1/cameras/export/csv":
            cams = self.server.repo.query_cameras(
                cabinet=qs.get("cabinet", [None])[0],
                status=qs.get("status", [None])[0],
            )
            csv_bytes = export_cameras_ledger_csv(cams)
            self._send_raw(
                200,
                csv_bytes,
                "text/csv; charset=utf-8",
                rid,
                extra_headers={"Content-Disposition": 'attachment; filename="camera_ledger_export.csv"'},
            )
            return

        if path == "/api/v1/ir/hotspots/export/csv":
            limit = int(qs.get("limit", ["200"])[0])
            alerts_only = qs.get("alerts_only", ["0"])[0].lower() in ("1", "true", "yes")
            rows = self.server.repo.query_top_hotspots(limit=limit, alerts_only=alerts_only)
            csv_bytes = export_ir_hotspots_csv(rows)
            self._send_raw(
                200,
                csv_bytes,
                "text/csv; charset=utf-8",
                rid,
                extra_headers={"Content-Disposition": 'attachment; filename="ir_hotspots_export.csv"'},
            )
            return

        if path == "/api/v1/reports/cabinet-summary":
            report = build_cabinet_summary_report(
                cameras=self.server.repo.query_cameras(),
                hotspots=self.server.repo.query_top_hotspots(limit=200),
                tickets=self.server.repo.list_alert_tickets(limit=200),
            )
            fmt = qs.get("format", ["json"])[0].lower()
            if fmt == "csv":
                self._send_raw(
                    200,
                    render_cabinet_summary_csv(report),
                    "text/csv; charset=utf-8",
                    rid,
                    extra_headers={"Content-Disposition": 'attachment; filename="cabinet_summary_report.csv"'},
                )
            elif fmt == "markdown":
                self._send_raw(200, render_cabinet_summary_markdown(report).encode("utf-8"), "text/markdown; charset=utf-8", rid)
            else:
                self._send_json(200, {"ok": True, **report, "request_id": rid}, rid)
            return

        if path == "/api/v1/ir/trends":
            delta = float(qs.get("rapid_rise_delta_c", ["5.0"])[0])
            res = self.server.repo.analyze_ir_trends(rapid_rise_delta_c=delta)
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/ir/trends/anomalies":
            delta = float(qs.get("rapid_rise_delta_c", ["5.0"])[0])
            res = self.server.repo.analyze_ir_trends(rapid_rise_delta_c=delta)
            self._send_json(
                200,
                {"ok": True, "total": res["anomaly_count"], "items": res["anomalies"], "analyzed_at": res["analyzed_at"], "request_id": rid},
                rid,
            )
            return

        if path == "/api/v1/patrol/compare":
            b_raw = qs.get("base_id", [None])[0]
            t_raw = qs.get("target_id", [None])[0]
            try:
                res = self.server.repo.compare_patrol_runs(
                    base_run_id=int(b_raw) if b_raw else None,
                    target_run_id=int(t_raw) if t_raw else None,
                )
            except LookupError as exc:
                self._send_json(404, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/system/config":
            if not self._require_role("admin", actor, rid):
                return
            self._send_json(200, {"ok": True, "config": inspect_runtime_config(self.server), "request_id": rid}, rid)
            return

        if path == "/api/v1/system/upgrade-preflight":
            min_mb = float(qs.get("min_free_mb", ["100.0"])[0])
            res = run_upgrade_preflight(self.server, min_free_mb=min_mb)
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/system/overview":
            self._send_json(200, {"ok": True, **build_system_overview(self.server), "request_id": rid}, rid)
            return

        if path == "/api/v1/kb/search/ranked":
            q = qs.get("q", [""])[0]
            cat = qs.get("category", [""])[0]
            limit = int(qs.get("limit", ["20"])[0])
            res = self.server.repo.search_kb_ranked(q, category=cat, limit=limit)
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/maintenance/windows":
            status_f = qs.get("status", [None])[0]
            limit = int(qs.get("limit", ["50"])[0])
            items = self.server.repo.list_maintenance_windows(status=status_f, limit=limit)
            self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
            return

        if path == "/api/v1/handovers":
            limit = int(qs.get("limit", ["30"])[0])
            items = self.server.repo.list_shift_handovers(limit=limit)
            self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
            return

        if path == "/api/v1/federation/sync":
            limit = int(qs.get("limit", ["20"])[0])
            snaps = self.server.repo.list_federation_snapshots(limit=limit)
            self._send_json(
                200,
                {"ok": True, "scheduler": self.server.federation_sync.status_dict(), "snapshots": snaps, "request_id": rid},
                rid,
            )
            return

        if path == "/api/v1/ir/profiles":
            res = self.server.repo.list_thermal_profiles()
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/reports/ops-digest":
            digest = generate_ops_digest_markdown(self.server)
            fmt = qs.get("format", ["json"])[0].lower()
            if fmt == "markdown":
                self._send_raw(200, digest["markdown"].encode("utf-8"), "text/markdown; charset=utf-8", rid)
            else:
                self._send_json(200, {"ok": True, **digest, "request_id": rid}, rid)
            return

        if path == "/api/v1/cameras/revisions":
            cam_raw = qs.get("camera_id", [None])[0]
            limit = int(qs.get("limit", ["50"])[0])
            items = self.server.repo.list_ledger_revisions(camera_id=int(cam_raw) if cam_raw else None, limit=limit)
            self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
            return

        if path == "/api/v1/reports/ops-digest/summary":
            digest = generate_ops_digest_markdown(self.server)
            summary = {k: v for k, v in digest.items() if k != "markdown"}
            self._send_json(200, {"ok": True, **summary, "request_id": rid}, rid)
            return

        if path == "/api/v1/sync/preview-sessions":
            limit = int(qs.get("limit", ["30"])[0])
            items = self.server.repo.list_sync_preview_sessions(limit=limit)
            self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
            return

        if path == "/api/v1/ir/profiles/cabinet-overrides":
            items = self.server.repo.list_cabinet_overrides()
            self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
            return

        if path == "/api/v1/federation/failover-plan":
            summary = self.server.repo.get_federation_summary(timeout_sec=1.5)
            plan = score_federation_nodes(summary)
            self._send_json(200, {"ok": True, **plan, "request_id": rid}, rid)
            return

        if path == "/api/v1/cameras/quality-audit":
            qa = self.server.repo.audit_ledger_quality()
            self._send_json(200, {"ok": True, **qa, "request_id": rid}, rid)
            return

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
            return

        if path == "/api/v1/cameras/quality-remediation":
            with self.server.repo._lock:
                plan = build_quality_remediation_plan(self.server.repo._conn)
            fmt = qs.get("format", ["json"])[0].lower()
            if fmt == "csv":
                self._send_raw(
                    200,
                    export_remediation_plan_csv(plan),
                    "text/csv; charset=utf-8",
                    rid,
                    extra_headers={"Content-Disposition": 'attachment; filename="ledger_quality_remediation.csv"'},
                )
            else:
                self._send_json(200, {"ok": True, **plan, "request_id": rid}, rid)
            return

        if path == "/api/v1/federation/failover-events":
            limit = int(qs.get("limit", ["30"])[0])
            events = self.server.failover_ctrl.list_events(limit=limit)
            self._send_json(
                200,
                {
                    "ok": True,
                    "active_primary": self.server.failover_ctrl._current_primary_name,
                    "cooldown_sec": self.server.failover_ctrl.cooldown_sec,
                    "total": len(events),
                    "items": events,
                    "request_id": rid,
                },
                rid,
            )
            return

        if path == "/api/v1/system/migrations":
            rep = getattr(self.server.repo, "migration_report", {})
            self._send_json(200, {"ok": True, **rep, "request_id": rid}, rid)
            return

        if path == "/api/v1/federation/sync/trends":
            limit = int(qs.get("limit", ["30"])[0])
            with self.server.repo._lock:
                tr = analyze_federation_sync_trends(self.server.repo._conn, limit=limit)
            self._send_json(200, {"ok": True, **tr, "request_id": rid}, rid)
            return

        if path == "/api/v1/backup/resume-states":
            limit = int(qs.get("limit", ["30"])[0])
            with self.server.repo._lock:
                items = list_chunk_resume_states(self.server.repo._conn, limit=limit)
            self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
            return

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
            return

        if path == "/api/v1/cameras/field-rules":
            with self.server.repo._lock:
                items = list_field_rules(self.server.repo._conn)
            self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
            return

        if path == "/api/v1/cameras/field-rules/validate":
            with self.server.repo._lock:
                rep = validate_ledger_against_rules(self.server.repo._conn)
            self._send_json(200, {"ok": True, **rep, "request_id": rid}, rid)
            return

        if path == "/api/v1/federation/sync/diff":
            b_raw = qs.get("base_id", [None])[0]
            t_raw = qs.get("target_id", [None])[0]
            try:
                with self.server.repo._lock:
                    diff = diff_federation_snapshots(
                        self.server.repo._conn,
                        base_snapshot_id=int(b_raw) if b_raw else None,
                        target_snapshot_id=int(t_raw) if t_raw else None,
                    )
            except LookupError as exc:
                self._send_json(404, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            self._send_json(200, {"ok": True, **diff, "request_id": rid}, rid)
            return

        if path == "/api/v1/federation/sync/diff/report":
            b_raw = qs.get("base_id", [None])[0]
            t_raw = qs.get("target_id", [None])[0]
            try:
                with self.server.repo._lock:
                    rep = build_federation_diff_markdown(
                        self.server.repo._conn,
                        base_snapshot_id=int(b_raw) if b_raw else None,
                        target_snapshot_id=int(t_raw) if t_raw else None,
                    )
            except LookupError as exc:
                self._send_json(404, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            fmt = qs.get("format", ["markdown"])[0].lower()
            if fmt == "json":
                self._send_json(200, {"ok": True, **rep, "request_id": rid}, rid)
            else:
                self._send_raw(200, rep["markdown"].encode("utf-8"), "text/markdown; charset=utf-8", rid)
            return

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
            return

        if path == "/api/v1/system/governance-snapshot":
            snap = build_full_governance_snapshot(self.server)
            self._send_json(200, {"ok": True, **snap, "request_id": rid}, rid)
            return

        if path == "/api/v1/system/milestones":
            ms = build_milestone_release_summary(self.server)
            self._send_json(200, {"ok": True, **ms, "request_id": rid}, rid)
            return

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
            return

        if path == "/api/v1/observability/grafana/dashboard-v4":
            uid = qs.get("datasource_uid", ["prometheus-ops"])[0]
            dash = build_grafana_dashboard_v4(datasource_uid=uid)
            self._send_json(200, {"ok": True, "dashboard": dash, "request_id": rid}, rid)
            return

        if path == "/api/v1/alerts/escalation/rules":
            items = self.server.repo.list_escalation_rules()
            self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
            return

        if path == "/api/v1/alerts/escalation/logs":
            limit = int(qs.get("limit", ["50"])[0])
            items = self.server.repo.list_escalation_logs(limit=limit)
            self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
            return

        if path == "/api/v1/alerts/escalation/scheduler":
            self._send_json(200, {"ok": True, "scheduler": self.server.escalation_scheduler.status_dict(), "request_id": rid}, rid)
            return

        if path == "/api/v1/observability/alertmanager/rules-v4":
            q_min = int(qs.get("quality_min_score", ["80"])[0])
            res = build_alertmanager_rules_v4(quality_min_score=q_min)
            fmt = qs.get("format", ["yaml"])[0].lower()
            if fmt == "json":
                self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            else:
                self._send_raw(
                    200,
                    res["yaml"].encode("utf-8"),
                    "application/x-yaml; charset=utf-8",
                    rid,
                    extra_headers={"Content-Disposition": 'attachment; filename="momontum_alertmanager_rules_v4.yml"'},
                )
            return

        if path == "/api/v1/observability/stack-bundle":
            ops_target = qs.get("ops_target", ["host.docker.internal:8765"])[0]
            ds_uid = qs.get("datasource_uid", ["prometheus-ops"])[0]
            q_min = int(qs.get("quality_min_score", ["80"])[0])
            zip_bytes, manifest = build_observability_stack_zip(
                ops_target=ops_target,
                datasource_uid=ds_uid,
                quality_min_score=q_min,
            )
            self._send_raw(
                200,
                zip_bytes,
                "application/zip",
                rid,
                extra_headers={
                    "Content-Disposition": 'attachment; filename="momontum_observability_stack_v5.zip"',
                    "X-Bundle-SHA256": manifest["bundle_sha256"],
                    "X-Bundle-Files": str(manifest["file_count"]),
                },
            )
            return

        m_tl = _RE_CAMERA_TIMELINE.match(path)
        if m_tl:
            cid = int(m_tl.group(1))
            limit = int(qs.get("limit", ["50"])[0])
            tl = self.server.repo.get_camera_timeline(cid, limit=limit)
            if not tl:
                self._send_json(404, {"ok": False, "code": "CAMERA_NOT_FOUND", "request_id": rid}, rid)
                return
            self._send_json(200, {"ok": True, **tl, "request_id": rid}, rid)
            return

        if path == "/api/v1/oncall/shifts":
            h_raw = qs.get("hour", [None])[0]
            at_h = int(h_raw) if h_raw is not None else None
            res = self.server.repo.list_oncall_shifts(at_hour=at_h)
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/cameras/firmware-audit":
            rep = self.server.repo.get_firmware_audit_report()
            self._send_json(200, {"ok": True, **rep, "request_id": rid}, rid)
            return

        if path == "/api/v1/cameras/firmware-audit/export/csv":
            rep = self.server.repo.get_firmware_audit_report()
            csv_bytes = export_firmware_audit_csv(rep)
            self._send_raw(
                200,
                csv_bytes,
                "text/csv; charset=utf-8",
                rid,
                extra_headers={"Content-Disposition": 'attachment; filename="camera_firmware_audit.csv"'},
            )
            return

        if path == "/api/v1/oncall/route-preview":
            h_raw = qs.get("hour", [None])[0]
            sev = qs.get("severity", ["warning"])[0]
            at_h = int(h_raw) if h_raw is not None else None
            # 注意: resolve_oncall_alert_route 内部调用 notifier.list_channels() 会获取 repo._lock，故不外层持锁
            route = resolve_oncall_alert_route(self.server.repo._conn, self.server.notifier, at_hour=at_h, severity=sev)
            self._send_json(200, {"ok": True, **route, "request_id": rid}, rid)
            return

        if path == "/api/v1/cameras/firmware-audit/upgrade-plan":
            plan = self.server.repo.generate_firmware_upgrade_plan()
            fmt = qs.get("format", ["json"])[0].lower()
            if fmt == "markdown":
                self._send_raw(
                    200,
                    plan["markdown"].encode("utf-8"),
                    "text/markdown; charset=utf-8",
                    rid,
                    extra_headers={"Content-Disposition": 'attachment; filename="camera_firmware_upgrade_plan.md"'},
                )
            else:
                self._send_json(200, {"ok": True, **plan, "request_id": rid}, rid)
            return

        if path == "/api/v1/oncall/summary":
            h_raw = qs.get("hour", [None])[0]
            at_h = int(h_raw) if h_raw is not None else None
            route = resolve_oncall_alert_route(self.server.repo._conn, self.server.notifier, at_hour=at_h)
            plan = self.server.repo.generate_firmware_upgrade_plan()
            self._send_json(
                200,
                {
                    "ok": True,
                    "evaluated_hour": route["evaluated_hour"],
                    "oncall_actor": route["oncall_actor"],
                    "active_shift": route["active_shift"],
                    "matched_channels_count": route["matched_count"],
                    "fallback_used": route["fallback_used"],
                    "firmware_compliance_rate_pct": plan["compliance_rate_pct"],
                    "firmware_upgrade_batches": plan["batches_count"],
                    "request_id": rid,
                },
                rid,
            )
            return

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
            return

        if path == "/api/v1/reports/archives":
            rtype = qs.get("report_type", [None])[0]
            q_kw = qs.get("q", [None])[0]
            limit = int(qs.get("limit", ["30"])[0])
            items = self.server.repo.list_report_archives(report_type=rtype, query=q_kw, limit=limit)
            self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
            return

        m_arc = _RE_ARCHIVE_ID.match(path)
        if m_arc:
            rec = self.server.repo.get_report_archive(int(m_arc.group(1)))
            if not rec:
                self._send_json(404, {"ok": False, "code": "ARCHIVE_NOT_FOUND", "request_id": rid}, rid)
                return
            self._send_json(200, {"ok": True, "archive": rec, "request_id": rid}, rid)
            return

        if path == "/api/v1/cameras/tags":
            tf = qs.get("tag", [None])[0]
            res = self.server.repo.list_camera_tags_summary(tag_filter=tf)
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        m_tcsv = _RE_TAG_CSV.match(path)
        if m_tcsv:
            tag_val = urllib.parse.unquote(m_tcsv.group(1))
            csv_bytes = self.server.repo.export_cameras_by_tag_csv(tag=tag_val)
            self._send_raw(
                200,
                csv_bytes,
                "text/csv; charset=utf-8",
                rid,
                extra_headers={"Content-Disposition": 'attachment; filename="camera_tag_export.csv"'},
            )
            return

        if path == "/api/v1/reports/archives/scheduler":
            self._send_json(200, {"ok": True, "scheduler": self.server.archive_scheduler.status_dict(), "request_id": rid}, rid)
            return

        if path == "/api/v1/system/p400-signoff":
            signoff = build_p400_grand_signoff(self.server)
            self._send_json(200, {"ok": True, **signoff, "request_id": rid}, rid)
            return

        if path == "/api/v1/runbooks/auto-triggers":
            items = self.server.repo.list_runbook_auto_triggers()
            self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
            return

        if path == "/api/v1/reports/cabinet-sla":
            rep = self.server.repo.get_cabinet_sla_report()
            fmt = qs.get("format", ["json"])[0].lower()
            if fmt == "markdown":
                self._send_raw(
                    200,
                    render_cabinet_sla_markdown(rep).encode("utf-8"),
                    "text/markdown; charset=utf-8",
                    rid,
                    extra_headers={"Content-Disposition": 'attachment; filename="cabinet_sla_mttr_report.md"'},
                )
            elif fmt == "csv":
                self._send_raw(
                    200,
                    render_cabinet_sla_csv(rep),
                    "text/csv; charset=utf-8",
                    rid,
                    extra_headers={"Content-Disposition": 'attachment; filename="cabinet_sla_mttr_report.csv"'},
                )
            else:
                self._send_json(200, {"ok": True, **rep, "request_id": rid}, rid)
            return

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
            return

        if path == "/api/v1/system/schedulers/profiles":
            profs = list_scheduler_profiles()
            self._send_json(200, {"ok": True, "total": len(profs), "items": profs, "request_id": rid}, rid)
            return

        if path == "/api/v1/reports/periodic":
            period = qs.get("period", ["weekly"])[0]
            fmt = qs.get("format", ["json"])[0].lower()
            try:
                rep = build_periodic_ops_report(self.server, period=period)
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            if fmt == "markdown":
                self._send_raw(
                    200,
                    rep["markdown"].encode("utf-8"),
                    "text/markdown; charset=utf-8",
                    rid,
                    extra_headers={"Content-Disposition": f'attachment; filename="ops_periodic_{rep["period"]}.md"'},
                )
            else:
                self._send_json(200, {"ok": True, **rep, "request_id": rid}, rid)
            return

        if path == "/api/v1/reports/periodic/summary":
            period = qs.get("period", ["weekly"])[0]
            try:
                summary = build_periodic_ops_summary(self.server, period=period)
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            self._send_json(200, {"ok": True, **summary, "request_id": rid}, rid)
            return

        if path == "/api/v1/observability/metrics/cabinet-summary":
            sla = self.server.repo.get_cabinet_sla_report()
            running_cnt = sum(
                1 for s in (
                    self.server.patrol_scheduler,
                    self.server.backup_scheduler,
                    self.server.federation_sync,
                    self.server.escalation_scheduler,
                    self.server.archive_scheduler,
                ) if s.status_dict().get("running")
            )
            self._send_json(
                200,
                {
                    "ok": True,
                    "generated_at": sla["generated_at"],
                    "overall_availability_pct": sla["overall_availability_pct"],
                    "overall_mttr_minutes": sla["overall_mttr_minutes"],
                    "schedulers_running_total": running_cnt,
                    "cabinets": sla["items"],
                    "request_id": rid,
                },
                rid,
            )
            return

        if path == "/api/v1/system/200-endpoints-signoff":
            so = build_200_endpoints_signoff(self.server)
            self._send_json(200, {"ok": True, **so, "request_id": rid}, rid)
            return

        if path == "/api/v1/system/endpoints/stats":
            stats = build_endpoint_stats()
            self._send_json(200, {"ok": True, **stats, "request_id": rid}, rid)
            return

        if path == "/api/v1/mcp/tools/catalog":
            tools_meta = self.server.mcp.list_tools_metadata()
            self._send_json(200, {"ok": True, "total": len(tools_meta), "tools": tools_meta, "request_id": rid}, rid)
            return

        self._send_json(404, {"ok": False, "code": "NOT_FOUND", "path": path, "request_id": rid}, rid)

    def do_POST(self) -> None:
        ok, rid, path, qs, actor = self._guard("POST")
        if not ok:
            return

        length = int(self.headers.get("Content-Length", "0") or "0")
        raw_body = self.rfile.read(length) if length > 0 else b""

        if path == "/api/v1/auth/login":
            try:
                body = json.loads(raw_body.decode("utf-8"))
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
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
                return
            if not token_info:
                self._send_json(401, {"ok": False, "code": "INVALID_CREDENTIALS", "request_id": rid}, rid)
                return
            self._send_json(200, {"ok": True, **token_info, "request_id": rid}, rid)
            return

        if path == "/api/v1/auth/logout":
            revoked = self.server.auth.logout(self.headers.get("Authorization"))
            self._send_json(200 if revoked else 401, {"ok": revoked, "request_id": rid}, rid)
            return

        if path == "/api/v1/governance/smoke-run":
            if not self._require_role("admin", actor, rid):
                return
            report = self.server.run_internal_smoke_check()
            self.server.auth.record_audit(actor, "governance.smoke_run", "internal", report["status"], f"passed={report['passed_count']}/{report['total_count']}")
            self._send_json(200, {"ok": report["gate_passed"], **report, "request_id": rid}, rid)
            return

        if path == "/api/v1/cameras":
            if not self._require_role("admin", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8"))
                created = self.server.repo.create_camera(body)
                self.server.auth.record_audit(actor, "cameras.create", f"id={created['id']}", "ok", created["camera_name"])
                self._send_json(201, {"ok": True, "item": created, "request_id": rid}, rid)
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return

        if path in ("/api/v1/cameras/import/preview", "/api/v1/cameras/import/commit"):
            if not self._require_role("admin", actor, rid):
                return
            commit_flag = path.endswith("/commit")
            mode = qs.get("mode", ["insert_only"])[0]
            result = self.server.repo.preview_and_commit_csv(raw_body, commit=commit_flag, mode=mode)
            self.server.auth.record_audit(
                actor,
                "cameras.import.commit" if commit_flag else "cameras.import.preview",
                f"rows={result.get('total_rows', 0)}",
                "ok" if result.get("valid") else "rejected",
                f"mode={mode}",
            )
            status = 200 if result.get("valid") else 422
            self._send_json(status, {"ok": result.get("valid", False), **result, "request_id": rid}, rid)
            return

        if path == "/api/v1/ir/samples":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8"))
                sample = self.server.repo.record_ir_sample(body)
                if sample.get("is_alert") == 1:
                    delta = round(float(sample["max_temp_c"]) - float(sample["threshold_c"]), 2)
                    self.server.alert_hub.publish(
                        event_type="ir_overtemp_alert",
                        severity="critical" if delta >= 10.0 else "warning",
                        source=f"{sample['cabinet']}/{sample['camera_name']}",
                        message=f"红外超温 {sample['max_temp_c']}°C (阈值 {sample['threshold_c']}°C)",
                        payload=sample,
                    )
                self.server.auth.record_audit(actor, "ir.sample.create", sample["camera_name"], "ok", f"temp={sample['max_temp_c']}")
                self._send_json(201, {"ok": True, "item": sample, "request_id": rid}, rid)
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return

        if path == "/api/v1/ir/capture/run":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            cam_id = int(body.get("camera_id", 1))
            cam = self.server.repo.get_camera(cam_id)
            if not cam:
                self._send_json(404, {"ok": False, "code": "CAMERA_NOT_FOUND", "request_id": rid}, rid)
                return
            cap_req = CaptureRequest(
                camera_id=cam["id"],
                camera_name=cam["camera_name"],
                cabinet=cam["cabinet"],
                channel_no=cam["channel_no"],
                ip_address=cam["ip_address"],
                driver=str(body.get("driver", "simulated")),
                username=str(body.get("username", "")),
                password=str(body.get("password", "")),
                rtsp_port=int(body.get("rtsp_port", 554)),
                http_port=int(body.get("http_port", 80)),
                timeout_sec=float(body.get("timeout_sec", 3.0)),
                simulate_mode=str(body.get("simulate_mode", "normal")),
                simulate_temp_c=float(body["simulate_temp_c"]) if body.get("simulate_temp_c") is not None else None,
            )
            cap_res = self.server.capture_manager.capture(cap_req)
            recorded_sample = None
            if cap_res.ok and cap_res.max_temp_c is not None:
                recorded_sample = self.server.repo.record_ir_sample({
                    "camera_name": cam["camera_name"],
                    "cabinet": cam["cabinet"],
                    "max_temp_c": cap_res.max_temp_c,
                })
                if recorded_sample.get("is_alert") == 1:
                    delta = round(float(recorded_sample["max_temp_c"]) - float(recorded_sample["threshold_c"]), 2)
                    self.server.alert_hub.publish(
                        event_type="ir_overtemp_alert",
                        severity="critical" if delta >= 10.0 else "warning",
                        source=f"{cam['cabinet']}/{cam['camera_name']}",
                        message=f"抓图测温越限 {cap_res.max_temp_c}°C (阈值 {recorded_sample['threshold_c']}°C)",
                        payload=recorded_sample,
                    )
            elif not cap_res.ok:
                self.server.alert_hub.publish(
                    event_type="capture_failed",
                    severity="critical" if cap_res.error_code == "CAPTURE_CIRCUIT_OPEN" else "warning",
                    source=f"{cam['cabinet']}/{cam['camera_name']}",
                    message=f"抓图失败 [{cap_res.error_code}]: {cap_res.error_detail}",
                    payload=cap_res.to_dict(),
                )
            self.server.auth.record_audit(actor, "ir.capture.run", f"cam_id={cam_id}", "ok" if cap_res.ok else "failed", str(cap_res.error_code or "captured"))
            self._send_json(
                200,
                {
                    "ok": cap_res.ok,
                    "capture": cap_res.to_dict(),
                    "recorded_sample": recorded_sample,
                    "breaker": self.server.capture_manager.breaker_status(cam_id),
                    "request_id": rid,
                },
                rid,
            )
            return

        if path == "/api/v1/federation/nodes":
            if not self._require_role("admin", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8"))
                node = self.server.repo.upsert_federation_node(body, policy=self.server.policy)
                self.server.auth.record_audit(actor, "federation.node.upsert", node["node_name"], "ok", node["base_url"])
                self._send_json(201, {"ok": True, "item": node, "request_id": rid}, rid)
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return

        if path == "/api/v1/kb/articles":
            if not self._require_role("admin", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8"))
                art = self.server.repo.create_kb_article(body)
                self.server.auth.record_audit(actor, "kb.create", f"id={art['id']}", "ok", art["category"])
                self._send_json(201, {"ok": True, "item": art, "request_id": rid}, rid)
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return

        if path == "/api/v1/backup/export":
            if not self._require_role("admin", actor, rid):
                return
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
            return

        if path == "/mcp":
            try:
                payload = json.loads(raw_body.decode("utf-8"))
            except Exception:
                self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, rid)
                return

            status, resp_body, active_sid = self.server.mcp.handle_rpc(payload, self.headers.get("Mcp-Session-Id"))
            extra: Dict[str, str] = {"MCP-Protocol-Version": MCP_PROTOCOL_VERSION}
            if active_sid:
                extra["Mcp-Session-Id"] = active_sid

            if resp_body is None:
                headers = build_security_headers(self.server.policy, request_id=rid, extra=extra)
                self.send_response(status)
                self.send_header("Content-Length", "0")
                for k, v in headers.items():
                    self.send_header(k, v)
                self.end_headers()
                return

            accept = self.headers.get("Accept", "")
            if "text/event-stream" in accept and "application/json" not in accept:
                self._send_sse(status, resp_body, rid, extra_headers=extra)
            else:
                self._send_json(status, resp_body, rid, extra_headers=extra)
            return

        if path == "/api/v1/patrol/run":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            res = self.server.patrol_scheduler.run_once(
                trigger="manual_api",
                driver=body.get("driver"),
                simulate_mode=str(body.get("simulate_mode", "normal")),
            )
            self.server.auth.record_audit(actor, "patrol.run", f"run_id={res['id']}", "ok", res["status"])
            self._send_json(201, {"ok": True, "run": res, "request_id": rid}, rid)
            return

        if path == "/api/v1/webhooks/alertmanager":
            if self.server.webhook_secret:
                supplied_sec = self.headers.get("X-Alertmanager-Secret", "")
                if supplied_sec != self.server.webhook_secret:
                    self._send_json(401, {"ok": False, "code": "INVALID_WEBHOOK_SECRET", "request_id": rid}, rid)
                    return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                res = self.server.repo.ingest_alertmanager_webhook(body)
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            for tk in res.get("tickets", []):
                if tk["status"] == "firing":
                    self.server.alert_hub.publish(
                        event_type="ir_overtemp_alert",
                        severity=tk.get("severity", "warning"),
                        source=f"Alertmanager/{tk.get('cabinet') or tk.get('alertname')}",
                        message=tk.get("summary", tk.get("alertname", "")),
                        payload=tk,
                    )
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        m_ack = _RE_TICKET_ACK.match(path)
        if m_ack:
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                action = str(body.get("action", "ack"))
                note = str(body.get("note", ""))
                updated = self.server.repo.transition_alert_ticket(int(m_ack.group(1)), action=action, actor=actor, note=note)
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            if not updated:
                self._send_json(404, {"ok": False, "code": "TICKET_NOT_FOUND", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor, f"alerts.ticket.{action}", f"id={updated['id']}", "ok", note[:60])
            self._send_json(200, {"ok": True, "ticket": updated, "request_id": rid}, rid)
            return

        if path == "/api/v1/alerts/silences":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                sil = self.server.repo.create_alert_silence(body, actor=actor)
                self.server.auth.record_audit(actor, "alerts.silence.create", f"id={sil['id']}", "ok", sil["reason"][:60])
                self._send_json(201, {"ok": True, "silence": sil, "request_id": rid}, rid)
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return

        if path == "/api/v1/storage/retention/cleanup":
            if not self._require_role("admin", actor, rid):
                return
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
                return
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
            return

        if path == "/api/v1/runbooks/execute":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                rec = self.server.runbook_engine.execute(
                    actor=actor,
                    camera_id=body.get("camera_id"),
                    ticket_id=body.get("ticket_id"),
                    run_capture_verify=bool(body.get("run_capture_verify", True)),
                    driver=str(body.get("driver", "simulated")),
                    simulate_mode=str(body.get("simulate_mode", "normal")),
                )
            except LookupError as exc:
                self._send_json(404, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor, "runbook.execute", rec["target_ref"], "ok", rec["verdict"])
            self._send_json(201, {"ok": True, "execution": rec, "request_id": rid}, rid)
            return

        if path == "/api/v1/sync/export":
            if not self._require_role("admin", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                passphrase = str(body.get("passphrase", ""))
                source_node = str(body.get("source_node", "momontum-office"))
                bundle_bytes, meta = self.server.repo.export_encrypted_sync(passphrase=passphrase, source_node=source_node)
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor, "sync.export", source_node, "ok", f"sha256={meta['bundle_sha256'][:12]}")
            self._send_raw(
                200,
                bundle_bytes,
                "application/octet-stream",
                rid,
                extra_headers={
                    "Content-Disposition": 'attachment; filename="ops_encrypted_sync.opsync"',
                    "X-Sync-SHA256": meta["bundle_sha256"],
                },
            )
            return

        if path == "/api/v1/sync/import":
            if not self._require_role("admin", actor, rid):
                return
            passphrase = self.headers.get("X-Sync-Passphrase", "")
            dry_run = qs.get("dry_run", ["0"])[0].lower() in ("1", "true", "yes")
            try:
                res = self.server.repo.import_encrypted_sync(envelope_bytes=raw_body, passphrase=passphrase, dry_run=dry_run)
            except PermissionError as exc:
                self._send_json(403, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor, "sync.import", f"dry_run={dry_run}", "ok", res.get("source_node", ""))
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/auth/users":
            if not self._require_role("admin", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                uname = str(body.get("username", "")).strip()
                pwd = str(body.get("password", ""))
                role = str(body.get("role", "viewer")).strip().lower()
                self.server.auth.set_user_password(uname, pwd, role=role)
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor, "auth.user.upsert", uname, "ok", f"role={role}")
            self._send_json(201, {"ok": True, "username": uname, "role": role, "request_id": rid}, rid)
            return

        if path == "/api/v1/diagnostics/support-bundle":
            if not self._require_role("admin", actor, rid):
                return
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
            return

        if path == "/api/v1/auth/unlock":
            if not self._require_role("admin", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                target_user = str(body.get("username", "")).strip()
                if not target_user:
                    raise ValueError("MISSING_USERNAME")
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            was_locked = self.server.auth.unlock_user(target_user, actor=actor or "admin")
            self._send_json(200, {"ok": True, "username": target_user, "was_locked": was_locked, "request_id": rid}, rid)
            return

        if path == "/api/v1/patrol/scheduler":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                st = self.server.patrol_scheduler.configure(
                    enabled=body.get("enabled"),
                    interval_sec=body.get("interval_sec"),
                    default_driver=body.get("default_driver"),
                )
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(
                actor or "operator",
                "patrol.scheduler.configure",
                f"running={st['running']}",
                "ok",
                f"interval={st['interval_sec']}s,driver={st['default_driver']}",
            )
            self._send_json(200, {"ok": True, "scheduler": st, "request_id": rid}, rid)
            return

        if path == "/api/v1/notifications/channels":
            if not self._require_role("admin", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                ch = self.server.notifier.upsert_channel(body)
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "admin", "notifications.channel.upsert", ch["name"], "ok", ch["channel_type"])
            self._send_json(201, {"ok": True, "item": ch, "request_id": rid}, rid)
            return

        if path == "/api/v1/notifications/test":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            if body.get("retry_pending"):
                res = self.server.notifier.retry_pending(max_attempts=int(body.get("max_attempts", 3)))
                self.server.auth.record_audit(actor or "operator", "notifications.outbox.retry", f"processed={res['processed']}", "ok", f"recovered={res['recovered']}")
                self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
                return
            ev = {
                "event_type": str(body.get("event_type", "ir_overtemp_alert")),
                "severity": str(body.get("severity", "warning")),
                "source": str(body.get("source", "ops-notifier-test")),
                "message": str(body.get("message", "局域网外发通道连通性测试告警")),
                "payload": body.get("payload") or {},
            }
            cid = int(body["channel_id"]) if body.get("channel_id") is not None else None
            res = self.server.notifier.dispatch_event(ev, channel_id=cid)
            self.server.auth.record_audit(actor or "operator", "notifications.dispatch", f"sent={res['sent']}", "ok", f"throttled={res['throttled']},retry={res['queued_retry']}")
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/backup/scheduler":
            if not self._require_role("admin", actor, rid):
                return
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
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(
                actor or "admin",
                "backup.scheduler.configure",
                f"running={st['running']}",
                "ok",
                f"keep_last={st['keep_last']},run_now={bool(run_now_res)}",
            )
            self._send_json(200, {"ok": True, "scheduler": st, "run_now_result": run_now_res, "request_id": rid}, rid)
            return

        if path == "/api/v1/notifications/bridge":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                st = self.server.alert_bridge.configure(
                    enabled=body.get("enabled"),
                    min_severity=body.get("min_severity"),
                )
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(
                actor or "operator",
                "notifications.bridge.configure",
                f"enabled={st['enabled']}",
                "ok",
                f"min_severity={st['min_severity']}",
            )
            self._send_json(200, {"ok": True, "bridge": st, "request_id": rid}, rid)
            return

        if path == "/api/v1/mcp/sessions/prune":
            if not self._require_role("admin", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            force_all = bool(body.get("force_all", False))
            res = self.server.mcp.prune_sessions(force_all=force_all)
            self.server.auth.record_audit(actor or "admin", "mcp.sessions.prune", f"force_all={force_all}", "ok", f"pruned={res['pruned']}")
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/maintenance/windows":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                win = self.server.repo.create_maintenance_window(body, actor=actor or "operator")
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "operator", "maintenance.window.create", win["cabinet"], "ok", win["title"][:60])
            self._send_json(201, {"ok": True, "window": win, "request_id": rid}, rid)
            return

        m_mnt = _RE_MNT_COMPLETE.match(path)
        if m_mnt:
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                note = str(body.get("note", ""))
                revoke = bool(body.get("revoke_silence", True))
                updated = self.server.repo.complete_maintenance_window(int(m_mnt.group(1)), actor=actor or "operator", note=note, revoke_silence=revoke)
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            if not updated:
                self._send_json(404, {"ok": False, "code": "MAINTENANCE_WINDOW_NOT_FOUND", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "operator", "maintenance.window.complete", f"id={updated['id']}", "ok", f"silence_revoked={updated['silence_revoked']}")
            self._send_json(200, {"ok": True, "window": updated, "request_id": rid}, rid)
            return

        if path == "/api/v1/handovers":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                rec = self.server.repo.create_shift_handover(body, outgoing_actor=actor or "operator")
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "operator", "handover.create", f"id={rec['id']}", "ok", rec["shift_name"])
            self._send_json(201, {"ok": True, "handover": rec, "request_id": rid}, rid)
            return

        m_shf = _RE_SHF_ACK.match(path)
        if m_shf:
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                note = str(body.get("note", ""))
                rec = self.server.repo.acknowledge_shift_handover(int(m_shf.group(1)), actor=actor or "operator", note=note)
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            if not rec:
                self._send_json(404, {"ok": False, "code": "HANDOVER_NOT_FOUND", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "operator", "handover.ack", f"id={rec['id']}", "ok", note[:60])
            self._send_json(200, {"ok": True, "handover": rec, "request_id": rid}, rid)
            return

        if path == "/api/v1/cameras/probe-batch":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                res = self.server.repo.probe_cameras_batch(
                    cabinet=body.get("cabinet"),
                    ports=body.get("ports"),
                    timeout_sec=float(body.get("timeout_sec", 0.4)),
                    apply_status=bool(body.get("apply_status", False)),
                )
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "operator", "cameras.probe_batch", f"probed={res['total_probed']}", "ok", f"updated={res['updated_count']}")
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/system/ui-preferences":
            if not self._require_role("admin", actor, rid):
                return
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
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "admin", "system.ui_preferences", cfg_file, "ok", f"locale={cfg.locale},theme={cfg.theme}")
            self._send_json(200, {"ok": True, "locale": cfg.locale, "theme": cfg.theme, "config_path": cfg_file, "request_id": rid}, rid)
            return

        if path == "/api/v1/federation/sync":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                st = self.server.federation_sync.configure(
                    enabled=body.get("enabled"),
                    interval_sec=body.get("interval_sec"),
                    keep_snapshots=body.get("keep_snapshots"),
                )
                run_res = None
                if body.get("run_now"):
                    run_res = self.server.federation_sync.run_once(trigger="manual_api")
                    st = self.server.federation_sync.status_dict()
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "operator", "federation.sync.configure", f"running={st['running']}", "ok", f"run_now={bool(run_res)}")
            self._send_json(200, {"ok": True, "scheduler": st, "run_now_result": run_res, "request_id": rid}, rid)
            return

        if path == "/api/v1/backup/export-chunked":
            if not self._require_role("admin", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                chunk_kb = int(body.get("chunk_size_kb", 64))
                mask_ips = bool(body.get("mask_ips", True))
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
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
            return

        if path == "/api/v1/backup/verify-chunked":
            if not self._require_role("admin", actor, rid):
                return
            ver = reassemble_and_verify_chunked_archive(raw_body)
            ok_v = bool(ver.get("valid"))
            safe_res = {k: v for k, v in ver.items() if k != "reassembled_zip_bytes"}
            self._send_json(200 if ok_v else 422, {"ok": ok_v, **safe_res, "request_id": rid}, rid)
            return

        if path == "/api/v1/sync/diff-preview":
            if not self._require_role("admin", actor, rid):
                return
            passphrase = self.headers.get("X-Sync-Passphrase", "")
            try:
                diff = self.server.repo.preview_sync_diff(envelope_bytes=raw_body, passphrase=passphrase)
            except PermissionError as exc:
                self._send_json(403, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            self._send_json(200, {"ok": True, **diff, "request_id": rid}, rid)
            return

        if path == "/api/v1/ir/profiles/apply":
            if not self._require_role("admin", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                pkey = str(body.get("profile_key", "")).strip()
                ov = float(body["override_threshold_c"]) if body.get("override_threshold_c") is not None else None
                applied = self.server.repo.apply_thermal_profile(profile_key=pkey, actor=actor or "admin", override_threshold_c=ov)
            except KeyError as exc:
                self._send_json(404, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "admin", "ir.profile.apply", applied["profile_key"], "ok", f"threshold={applied['applied_threshold_c']}")
            self._send_json(200, {"ok": True, **applied, "request_id": rid}, rid)
            return

        if path == "/api/v1/reports/ops-digest/export":
            if not self._require_role("admin", actor, rid):
                return
            digest = generate_ops_digest_markdown(self.server)
            md_bytes = digest["markdown"].encode("utf-8")
            self.server.auth.record_audit(actor or "admin", "reports.ops_digest.export", f"score={digest['health_score']}", "ok", f"bytes={len(md_bytes)}")
            self._send_raw(
                200,
                md_bytes,
                "text/markdown; charset=utf-8",
                rid,
                extra_headers={"Content-Disposition": 'attachment; filename="ops_digest_report.md"'},
            )
            return

        m_rev = _RE_REV_ROLLBACK.match(path)
        if m_rev:
            if not self._require_role("admin", actor, rid):
                return
            try:
                res = self.server.repo.rollback_ledger_revision(revision_id=int(m_rev.group(1)), actor=actor or "admin")
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            if not res:
                self._send_json(404, {"ok": False, "code": "REVISION_NOT_FOUND", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "admin", "cameras.rollback", f"rev_id={m_rev.group(1)}", "ok", str(res.get("camera", {}).get("id", "")))
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/sync/merge":
            if not self._require_role("admin", actor, rid):
                return
            passphrase = self.headers.get("X-Sync-Passphrase", "")
            strategy = qs.get("strategy", ["merge_prefer_online"])[0]
            try:
                res = self.server.repo.merge_encrypted_sync(envelope_bytes=raw_body, passphrase=passphrase, strategy=strategy, actor=actor or "admin")
            except PermissionError as exc:
                self._send_json(403, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "admin", "sync.merge", strategy, "ok", f"sha256={res['receipt_sha256'][:12]}")
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/sync/preview-sessions":
            if not self._require_role("admin", actor, rid):
                return
            passphrase = self.headers.get("X-Sync-Passphrase", "")
            try:
                res = self.server.repo.create_sync_preview_session(envelope_bytes=raw_body, passphrase=passphrase, actor=actor or "admin")
            except PermissionError as exc:
                self._send_json(403, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "admin", "sync.preview.create", f"id={res['preview_id']}", "ok", res.get("source_node", ""))
            self._send_json(201, {"ok": True, **res, "request_id": rid}, rid)
            return

        m_sp = _RE_SYNC_PREVIEW_APPLY.match(path)
        if m_sp:
            if not self._require_role("admin", actor, rid):
                return
            pid = int(m_sp.group(1))
            passphrase = self.headers.get("X-Sync-Passphrase", "")
            strategy = qs.get("strategy", ["merge_prefer_online"])[0]
            allow_conflicts = qs.get("allow_conflicts", ["1"])[0].lower() not in ("0", "false", "no")
            try:
                res = self.server.repo.apply_sync_preview_session(
                    preview_id=pid,
                    envelope_bytes=raw_body,
                    passphrase=passphrase,
                    strategy=strategy,
                    allow_conflicts=allow_conflicts,
                    actor=actor or "admin",
                )
            except LookupError as exc:
                self._send_json(404, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except PermissionError as exc:
                self._send_json(403, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "admin", "sync.preview.apply", f"id={pid}", "ok", strategy)
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/ir/profiles/cabinet-overrides":
            if not self._require_role("admin", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                if body.get("remove"):
                    cab = str(body.get("cabinet", "")).strip()
                    removed = self.server.repo.remove_cabinet_override(cabinet=cab)
                    if not removed:
                        self._send_json(404, {"ok": False, "code": "OVERRIDE_NOT_FOUND", "request_id": rid}, rid)
                        return
                    self.server.auth.record_audit(actor or "admin", "ir.override.remove", cab, "ok", "removed")
                    self._send_json(200, {"ok": True, "removed": True, "cabinet": cab, "request_id": rid}, rid)
                    return
                ov = self.server.repo.set_cabinet_override(
                    cabinet=str(body.get("cabinet", "")),
                    threshold_c=float(body.get("threshold_c", 75.0)),
                    reason=str(body.get("reason", "")),
                    actor=actor or "admin",
                )
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "admin", "ir.override.set", ov["cabinet"], "ok", f"threshold={ov['threshold_c']}")
            self._send_json(201, {"ok": True, "override": ov, "request_id": rid}, rid)
            return

        if path == "/api/v1/backup/resume-chunked":
            if not self._require_role("admin", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                import base64
                archive_bytes = base64.b64decode(str(body.get("archive_b64", "")))
                patch_raw = body.get("patch_parts") or {}
                patches = {int(k): base64.b64decode(str(v)) for k, v in patch_raw.items()}
                inspect_only = bool(body.get("inspect_only", False))
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_CHUNK_RESUME_PAYLOAD", "request_id": rid}, rid)
                return
            if inspect_only:
                rep = inspect_chunk_manifest(archive_bytes)
                self._send_json(200, {"ok": rep.get("valid", False), **rep, "request_id": rid}, rid)
                return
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
            return

        if path == "/api/v1/federation/failover-evaluate":
            if not self._require_role("admin", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                force = bool(body.get("force", False))
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            summary = self.server.repo.get_federation_summary(timeout_sec=1.5)
            res = self.server.failover_ctrl.evaluate_and_record(summary, force=force, actor=actor or "admin")
            if res.get("switched"):
                self.server.auth.record_audit(actor or "admin", "federation.failover.switch", str(res.get("active_primary")), "ok", res.get("switch_reason", ""))
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/cameras/quality-remediation/apply":
            if not self._require_role("admin", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                dry_run = bool(body.get("dry_run", False))
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            with self.server.repo._lock:
                res = apply_orphan_remediation_drafts(self.server.repo._conn, dry_run=dry_run, actor=actor or "admin")
            if not dry_run and res.get("inserted_count", 0) > 0:
                self.server.auth.record_audit(actor or "admin", "cameras.qa_remediation.apply", f"inserted={res['inserted_count']}", "ok", "")
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/cameras/field-rules":
            if not self._require_role("admin", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                with self.server.repo._lock:
                    rule = upsert_field_rule(self.server.repo._conn, body, actor=actor or "admin")
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "admin", "cameras.field_rule.upsert", rule["field_name"], "ok", rule["rule_type"])
            self._send_json(201, {"ok": True, "rule": rule, "request_id": rid}, rid)
            return

        if path == "/api/v1/cameras/field-rules/remediate":
            if not self._require_role("admin", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                dry_run = bool(body.get("dry_run", False))
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            with self.server.repo._lock:
                res = apply_field_rule_defaults(self.server.repo._conn, dry_run=dry_run, actor=actor or "admin")
            if not dry_run and res.get("patched_cameras_count", 0) > 0:
                self.server.auth.record_audit(actor or "admin", "cameras.field_rules.remediate", f"patched={res['patched_cameras_count']}", "ok", "")
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/alerts/escalation/rules":
            if not self._require_role("admin", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                rule = self.server.repo.upsert_escalation_rule(body, actor=actor or "admin")
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "admin", "alerts.escalation_rule.upsert", rule["severity"], "ok", f"timeout={rule['timeout_minutes']}m")
            self._send_json(201, {"ok": True, "rule": rule, "request_id": rid}, rid)
            return

        if path == "/api/v1/alerts/escalation/evaluate":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                dry_run = bool(body.get("dry_run", False))
                now_ep = float(body["now_epoch"]) if body.get("now_epoch") is not None else None
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            res = self.server.repo.evaluate_alert_escalations(
                dry_run=dry_run,
                actor=actor or "operator",
                alert_hub=self.server.alert_hub,
                now_epoch=now_ep,
            )
            if not dry_run and res.get("escalated_count", 0) > 0:
                self.server.auth.record_audit(actor or "operator", "alerts.escalation.evaluate", f"escalated={res['escalated_count']}", "ok", "")
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/alerts/escalation/scheduler":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                st = self.server.escalation_scheduler.configure(
                    enabled=body.get("enabled"),
                    interval_sec=body.get("interval_sec"),
                )
                run_res = None
                if body.get("run_now"):
                    run_res = self.server.escalation_scheduler.run_once(
                        actor=actor or "operator",
                        dry_run=bool(body.get("dry_run", False)),
                    )
                    st = self.server.escalation_scheduler.status_dict()
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "operator", "alerts.escalation_scheduler.configure", f"running={st['running']}", "ok", f"interval={st['interval_sec']}s")
            self._send_json(200, {"ok": True, "scheduler": st, "run_now_result": run_res, "request_id": rid}, rid)
            return

        if path == "/api/v1/oncall/shifts":
            if not self._require_role("admin", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                shift = self.server.repo.upsert_oncall_shift(body, actor=actor or "admin")
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "admin", "oncall.shift.upsert", shift["shift_name"], "ok", f"{shift['oncall_actor']}->{shift['channel_name']}")
            self._send_json(201, {"ok": True, "shift": shift, "request_id": rid}, rid)
            return

        if path == "/api/v1/cameras/firmware-audit":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                items = body.get("items") if isinstance(body, dict) else body
                res = self.server.repo.record_camera_firmware_batch(items, actor=actor or "operator")
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "operator", "cameras.firmware_audit.record", f"saved={res['saved_count']}", "ok", f"skipped={res['skipped_count']}")
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/oncall/dispatch":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                at_h = int(body["hour"]) if body.get("hour") is not None else None
                dry_run = bool(body.get("dry_run", False))
                ev = {
                    "event_type": str(body.get("event_type", "oncall_routed_alert")),
                    "severity": str(body.get("severity", "warning")),
                    "source": str(body.get("source", actor or "operator")),
                    "message": str(body.get("message", "值班路由告警测试")),
                }
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            res = dispatch_oncall_routed_alert(self.server.repo._conn, self.server.notifier, ev, at_hour=at_h, dry_run=dry_run)
            if not dry_run:
                self.server.auth.record_audit(actor or "operator", "oncall.dispatch", res["route"]["oncall_actor"], "ok", f"ch={res['dispatched_channels']}")
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/cameras/firmware-audit/tickets":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                dry_run = bool(body.get("dry_run", False))
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            res = self.server.repo.create_firmware_drift_tickets(dry_run=dry_run, actor=actor or "operator")
            if not dry_run and res.get("created_or_updated", 0) > 0:
                self.server.auth.record_audit(actor or "operator", "cameras.firmware_audit.tickets", f"created={res['created_or_updated']}", "ok", "")
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/cameras/firmware-audit/schedule-maintenance":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                cab_flt = body.get("cabinet")
                auto_sil = bool(body.get("auto_silence", True))
                dry_run = bool(body.get("dry_run", False))
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            res = self.server.repo.schedule_firmware_maintenance(
                cabinet_filter=str(cab_flt) if cab_flt else None,
                auto_silence=auto_sil,
                dry_run=dry_run,
                actor=actor or "operator",
            )
            if not dry_run and res.get("created_count", 0) > 0:
                self.server.auth.record_audit(actor or "operator", "cameras.firmware.schedule_maintenance", f"created={res['created_count']}", "ok", f"auto_silence={auto_sil}")
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/reports/archives":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                rtype = str(body.get("report_type", "ops_digest")).strip().lower()
                period_label = str(body.get("period_label", "")).strip()
                title = str(body.get("title", "")).strip()
                content_md = str(body.get("content_md", ""))
                # 自动生成内置报告内容（在锁外生成，避免嵌套锁死锁）
                if not content_md.strip():
                    if rtype == "ops_digest":
                        dig = generate_ops_digest_markdown(self.server)
                        content_md = dig["markdown"]
                        title = title or f"全量运维合集归档 ({dig['health_grade']})"
                    elif rtype == "firmware_plan":
                        fp = self.server.repo.generate_firmware_upgrade_plan()
                        content_md = fp["markdown"]
                        title = title or f"固件升级整改计划归档 (合规率 {fp['compliance_rate_pct']}%)"
                    elif rtype == "patrol":
                        lp = self.server.repo.get_patrol_run(None)
                        content_md = (lp.get("report_md") if lp else "") or "# 巡检日报归档\n\n- 暂无最新巡检记录。\n"
                        title = title or "定时巡检日报归档"
                rec = self.server.repo.create_report_archive(
                    report_type=rtype,
                    title=title,
                    content_md=content_md,
                    period_label=period_label,
                    actor=actor or "operator",
                )
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "operator", "reports.archive.create", f"id={rec['id']}", "ok", rec["report_type"])
            self._send_json(201, {"ok": True, "archive": rec, "request_id": rid}, rid)
            return

        if path == "/api/v1/cameras/tags/batch":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                res = self.server.repo.batch_update_camera_tags(
                    camera_ids=list(body.get("camera_ids", [])),
                    tags=list(body.get("tags", [])),
                    mode=str(body.get("mode", "add")),
                    actor=actor or "operator",
                )
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "operator", "cameras.tags.batch", res["mode"], "ok", f"cams={res['affected_cameras']}")
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        m_tp = _RE_TAG_PROBE.match(path)
        if m_tp:
            if not self._require_role("operator", actor, rid):
                return
            tag_val = urllib.parse.unquote(m_tp.group(1))
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                res = self.server.repo.probe_cameras_by_tag(
                    tag=tag_val,
                    ports=body.get("ports"),
                    timeout_sec=float(body.get("timeout_sec", 0.15)),
                    apply_status=bool(body.get("apply_status", False)),
                )
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "operator", "cameras.tags.probe", tag_val, "ok", f"probed={res['total_probed']}")
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/reports/archives/scheduler":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                st = self.server.archive_scheduler.configure(
                    enabled=body.get("enabled"),
                    interval_sec=body.get("interval_sec"),
                    report_type=body.get("report_type"),
                    keep_archives=body.get("keep_archives"),
                )
                run_res = None
                if body.get("run_now"):
                    run_res = self.server.archive_scheduler.run_once(trigger="manual_api", actor=actor or "operator")
                    st = self.server.archive_scheduler.status_dict()
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "operator", "reports.archive_scheduler.configure", f"running={st['running']}", "ok", f"type={st['report_type']}")
            self._send_json(200, {"ok": True, "scheduler": st, "run_now_result": run_res, "request_id": rid}, rid)
            return

        if path == "/api/v1/runbooks/auto-triggers":
            if not self._require_role("admin", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                rule = self.server.repo.upsert_runbook_auto_trigger(body, actor=actor or "admin")
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "admin", "runbooks.auto_trigger.upsert", rule["rule_name"], "ok", rule["alertname_pattern"])
            self._send_json(201, {"ok": True, "rule": rule, "request_id": rid}, rid)
            return

        if path == "/api/v1/runbooks/auto-triggers/evaluate":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                dry_run = bool(body.get("dry_run", False))
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            res = evaluate_runbook_auto_triggers(
                repo=self.server.repo,
                runbook_engine=self.server.runbook_engine,
                dry_run=dry_run,
                actor=actor or "operator",
            )
            if not dry_run and res.get("triggered_count", 0) > 0:
                self.server.auth.record_audit(actor or "operator", "runbooks.auto_trigger.evaluate", f"triggered={res['triggered_count']}", "ok", "")
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/system/schedulers/apply-profile":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                res = apply_scheduler_profile(
                    self.server,
                    profile_name=str(body.get("profile", "")),
                    dry_run=bool(body.get("dry_run", False)),
                )
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            if not res["dry_run"]:
                self.server.auth.record_audit(actor or "operator", "system.schedulers.apply_profile", res["profile"], "ok", f"running={res['running_count']}")
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/system/schedulers/batch":
            if not self._require_role("admin", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                res = batch_configure_schedulers(
                    self.server,
                    body.get("schedulers") or {},
                    dry_run=bool(body.get("dry_run", False)),
                )
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            if not res["dry_run"]:
                self.server.auth.record_audit(actor or "admin", "system.schedulers.batch", ",".join(res["updated_schedulers"]), "ok", f"running={res['running_count']}")
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return

        if path == "/api/v1/reports/periodic/archive":
            if not self._require_role("operator", actor, rid):
                return
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                res = archive_periodic_ops_report(
                    self.server,
                    period=str(body.get("period", "weekly")),
                    actor=actor or "operator",
                )
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            except Exception:
                self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "operator", "reports.periodic.archive", res["period_label"], "ok", f"id={res['archive']['id']}")
            self._send_json(201, {"ok": True, **res, "request_id": rid}, rid)
            return

        self._send_json(404, {"ok": False, "code": "NOT_FOUND", "request_id": rid}, rid)

    def do_PUT(self) -> None:
        ok, rid, path, _, actor = self._guard("PUT")
        if not ok:
            return
        if not self._require_role("admin", actor, rid):
            return

        body = self._read_json_body(rid)
        if body is None:
            return

        m_cam = _RE_CAMERA_ID.match(path)
        if m_cam:
            cid = int(m_cam.group(1))
            try:
                updated = self.server.repo.update_camera(cid, body)
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            if not updated:
                self._send_json(404, {"ok": False, "code": "CAMERA_NOT_FOUND", "request_id": rid}, rid)
                return
            if updated.get("status") == "offline":
                self.server.alert_hub.publish(
                    event_type="camera_offline",
                    severity="warning",
                    source=f"{updated['cabinet']}/{updated['camera_name']}",
                    message=f"点位 {updated['channel_no']} ({updated['ip_address']}) 状态变更为离线",
                    payload=updated,
                )
            self.server.auth.record_audit(actor, "cameras.update", f"id={cid}", "ok", updated["camera_name"])
            self._send_json(200, {"ok": True, "item": updated, "request_id": rid}, rid)
            return

        m_kb = _RE_KB_ID.match(path)
        if m_kb:
            kid = int(m_kb.group(1))
            try:
                updated = self.server.repo.update_kb_article(kid, body)
            except ValueError as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            if not updated:
                self._send_json(404, {"ok": False, "code": "KB_NOT_FOUND", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor, "kb.update", f"id={kid}", "ok", updated["category"])
            self._send_json(200, {"ok": True, "item": updated, "request_id": rid}, rid)
            return

        m_th = _RE_IR_THRESHOLD_ID.match(path)
        if m_th:
            tid = int(m_th.group(1))
            try:
                new_val = float(body["threshold_c"])
                updated = self.server.repo.update_ir_threshold(tid, new_val)
            except (KeyError, TypeError, ValueError) as exc:
                self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                return
            if not updated:
                self._send_json(404, {"ok": False, "code": "THRESHOLD_NOT_FOUND", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor, "ir.threshold.update", f"id={tid}", "ok", f"threshold_c={new_val}")
            self._send_json(200, {"ok": True, "item": updated, "request_id": rid}, rid)
            return

        self._send_json(404, {"ok": False, "code": "NOT_FOUND", "request_id": rid}, rid)

    def do_DELETE(self) -> None:
        ok, rid, path, _, actor = self._guard("DELETE")
        if not ok:
            return

        if path == "/mcp":
            sid = self.headers.get("Mcp-Session-Id")
            if self.server.mcp.delete_session(sid):
                self._send_json(200, {"ok": True, "terminated": sid, "request_id": rid}, rid)
            else:
                self._send_json(404, {"ok": False, "code": "SESSION_NOT_FOUND", "request_id": rid}, rid)
            return

        m_sil_pre = _RE_SILENCE_ID.match(path)
        required_del_role = "operator" if m_sil_pre else "admin"
        if not self._require_role(required_del_role, actor, rid):
            return

        m_cam = _RE_CAMERA_ID.match(path)
        if m_cam:
            cid = int(m_cam.group(1))
            deleted = self.server.repo.delete_camera(cid)
            if not deleted:
                self._send_json(404, {"ok": False, "code": "CAMERA_NOT_FOUND", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor, "cameras.delete", f"id={cid}", "ok", "soft_deleted")
            self._send_json(200, {"ok": True, "deleted_id": cid, "request_id": rid}, rid)
            return

        m_fed = _RE_FED_NODE_ID.match(path)
        if m_fed:
            nid = int(m_fed.group(1))
            deleted = self.server.repo.delete_federation_node(nid)
            if not deleted:
                self._send_json(404, {"ok": False, "code": "FEDERATION_NODE_NOT_FOUND", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor, "federation.node.delete", f"id={nid}", "ok", "removed")
            self._send_json(200, {"ok": True, "deleted_id": nid, "request_id": rid}, rid)
            return

        m_kb = _RE_KB_ID.match(path)
        if m_kb:
            kid = int(m_kb.group(1))
            archived = self.server.repo.delete_kb_article(kid)
            if not archived:
                self._send_json(404, {"ok": False, "code": "KB_NOT_FOUND", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor, "kb.delete", f"id={kid}", "ok", "archived")
            self._send_json(200, {"ok": True, "archived_id": kid, "request_id": rid}, rid)
            return

        m_sil = _RE_SILENCE_ID.match(path)
        if m_sil:
            sid_num = int(m_sil.group(1))
            removed = self.server.repo.delete_alert_silence(sid_num)
            if not removed:
                self._send_json(404, {"ok": False, "code": "SILENCE_NOT_FOUND", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor, "alerts.silence.delete", f"id={sid_num}", "ok", "revoked")
            self._send_json(200, {"ok": True, "deleted_id": sid_num, "request_id": rid}, rid)
            return

        m_ntf = _RE_NTF_CHANNEL_ID.match(path)
        if m_ntf:
            nid = int(m_ntf.group(1))
            removed = self.server.notifier.delete_channel(nid)
            if not removed:
                self._send_json(404, {"ok": False, "code": "NOTIFICATION_CHANNEL_NOT_FOUND", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "admin", "notifications.channel.delete", f"id={nid}", "ok", "deleted")
            self._send_json(200, {"ok": True, "deleted_id": nid, "request_id": rid}, rid)
            return

        m_fr = _RE_FIELD_RULE_ID.match(path)
        if m_fr:
            fid = int(m_fr.group(1))
            with self.server.repo._lock:
                removed = delete_field_rule(self.server.repo._conn, fid)
            if not removed:
                self._send_json(404, {"ok": False, "code": "FIELD_RULE_NOT_FOUND", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "admin", "cameras.field_rule.delete", f"id={fid}", "ok", "deleted")
            self._send_json(200, {"ok": True, "deleted_id": fid, "request_id": rid}, rid)
            return

        m_onc = _RE_ONCALL_SHIFT_ID.match(path)
        if m_onc:
            sid = int(m_onc.group(1))
            removed = self.server.repo.delete_oncall_shift(sid)
            if not removed:
                self._send_json(404, {"ok": False, "code": "ONCALL_SHIFT_NOT_FOUND", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "admin", "oncall.shift.delete", f"id={sid}", "ok", "deleted")
            self._send_json(200, {"ok": True, "deleted_id": sid, "request_id": rid}, rid)
            return

        m_arc_del = _RE_ARCHIVE_ID.match(path)
        if m_arc_del:
            aid = int(m_arc_del.group(1))
            removed = self.server.repo.delete_report_archive(aid)
            if not removed:
                self._send_json(404, {"ok": False, "code": "ARCHIVE_NOT_FOUND", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "admin", "reports.archive.delete", f"id={aid}", "ok", "deleted")
            self._send_json(200, {"ok": True, "deleted_id": aid, "request_id": rid}, rid)
            return

        m_rbt = _RE_RB_TRIGGER_ID.match(path)
        if m_rbt:
            rid_num = int(m_rbt.group(1))
            removed = self.server.repo.delete_runbook_auto_trigger(rid_num)
            if not removed:
                self._send_json(404, {"ok": False, "code": "AUTO_TRIGGER_NOT_FOUND", "request_id": rid}, rid)
                return
            self.server.auth.record_audit(actor or "admin", "runbooks.auto_trigger.delete", f"id={rid_num}", "ok", "deleted")
            self._send_json(200, {"ok": True, "deleted_id": rid_num, "request_id": rid}, rid)
            return

        self._send_json(404, {"ok": False, "code": "NOT_FOUND", "request_id": rid}, rid)
