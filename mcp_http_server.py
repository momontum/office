"""P202–P225: 全量 45 端点局域网治理、红外可观测性、台账/知识库 CRUD 与 Streamable HTTP MCP 服务"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from admin_auth import AdminAuthManager
from camera_probe_service import batch_probe_cameras
from shift_handover import acknowledge_shift_handover, create_shift_handover, get_shift_handover, list_shift_handovers
from mcp_resources_prompts import McpResourcesAndPrompts
from sync_diff_service import preview_encrypted_sync_diff
from thermal_profiles import apply_thermal_profile, list_thermal_profiles
from alert_ticket_service import query_ticket_workbench, create_silence, delete_silence, ingest_alertmanager_webhook, list_active_silences, list_tickets, transition_ticket
from patrol_scheduler import PatrolScheduler, get_patrol_run_detail, list_patrol_runs, save_patrol_run
from retention_policy import RetentionConfig, inspect_retention_status, run_retention_cleanup
from runbook_engine import RunbookWorkflowEngine, get_runbook_execution, list_runbook_executions, save_runbook_execution
from sync_bundle_service import export_encrypted_sync_bundle, import_encrypted_sync_bundle
from support_bundle import evaluate_site_health_check
from support_snapshot import query_activity
from tls_manager import build_server_ssl_context, inspect_certificate
from backup_scheduler import AutoBackupScheduler
from federation_trend_service import analyze_federation_sync_trends
from ledger_field_rules import validate_ledger_against_rules
from alert_escalation_policy import evaluate_alert_escalations, list_escalation_logs, list_escalation_rules, upsert_escalation_rule
from camera_lifecycle_timeline import build_camera_lifecycle_timeline
from camera_tag_service import batch_update_camera_tags, export_cameras_by_tag_csv, list_camera_tags_summary, probe_cameras_by_tag
from ops_report_archive import create_report_archive, delete_report_archive, get_report_archive, list_report_archives, prune_report_archives
from cabinet_sla_report import build_cabinet_sla_report
from report_archive_scheduler import ReportArchiveScheduler
from runbook_auto_trigger import (
    delete_runbook_auto_trigger,
    list_runbook_auto_triggers,
    upsert_runbook_auto_trigger,
)
from firmware_audit_service import get_firmware_audit_report, record_camera_firmware_batch
from firmware_maintenance_bridge import schedule_maintenance_for_firmware_plan
from firmware_remediation_service import create_tickets_for_firmware_drift, generate_firmware_upgrade_plan
from oncall_alert_router import resolve_oncall_alert_route
from oncall_roster_service import delete_oncall_shift, list_oncall_shifts, upsert_oncall_shift
from escalation_scheduler import AlertEscalationScheduler
from milestone_signoff import build_milestone_release_summary, build_p400_grand_signoff
from periodic_ops_report import build_periodic_ops_summary
from sync_preview_session import apply_stored_sync_preview, create_and_store_sync_preview, list_sync_previews
from thermal_cabinet_overrides import list_cabinet_threshold_overrides, remove_cabinet_threshold_override, set_cabinet_threshold_override
from failover_history_service import FailoverStateController
from federation_merge_service import apply_encrypted_sync_with_strategy
from ledger_quality_audit import run_ledger_quality_audit
from federation_sync_scheduler import FederationSyncScheduler, list_federation_snapshots, save_federation_snapshot
from ledger_history_service import apply_camera_batch, list_ledger_revisions, record_ledger_revision, rollback_ledger_revision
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
from governance_catalog import validate_catalog
from ir_camera_adapter import CameraCaptureManager
from ir_capture_diagnostics import run_capture_diagnostics
from ir_trend_analyzer import analyze_ir_temperature_trends, compare_patrol_runs
from kb_fts_search import search_kb_ranked
from maintenance_window import complete_maintenance_window, create_maintenance_window, list_maintenance_windows
from multi_node_aggregator import aggregate_federation_summary, delete_federation_node, list_federation_nodes, upsert_federation_node
from realtime_alert_hub import AlertOutboundBridge, RealtimeAlertHub
from reporting_export_service import build_cabinet_summary_report
from ledger_import_service import commit_import_transaction, preview_csv_import
from schema_migrator import apply_migrations
from security_headers import SecurityPolicy, build_security_headers, evaluate_request_guard


from routes import dispatch_route
from routes.common import MCP_PROTOCOL_VERSION, SERVER_VERSION, _RE_SILENCE_ID


class OpsRepository:
    def __init__(self, db_path: str = ":memory:") -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        try:
            self._init_schema()
        except BaseException:
            self._conn.close()
            raise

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
        return self._camera_items(rows)

    def query_cameras_page(
        self, cabinet: Optional[str] = None, status: Optional[str] = None,
        keyword: Optional[str] = None, limit: int = 100, after_id: int = 0,
    ) -> Dict[str, Any]:
        """Bounded ID-keyset page; total counts all active matching rows."""
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        if type(after_id) is not int or not 0 <= after_id <= 2**63 - 1:
            raise ValueError("after_id must be a nonnegative SQLite integer")
        if keyword is not None and (not isinstance(keyword, str) or len(keyword) > 128):
            raise ValueError("q must contain at most 128 characters")
        where = " FROM camera_ledger WHERE deleted_at IS NULL"
        params: List[Any] = []
        if cabinet:
            where += " AND cabinet LIKE ?"
            params.append(f"%{cabinet}%")
        if status:
            where += " AND status = ?"
            params.append(status)
        if keyword:
            fields = ("cabinet", "channel_no", "camera_name", "ip_address")
            where += " AND (" + " OR ".join(f"instr(lower({field}), lower(?)) > 0" for field in fields) + ")"
            params.extend([keyword] * len(fields))
        columns = "SELECT id, cabinet, channel_no, camera_name, ip_address, status, remark, custom_attrs_json"
        with self._lock:
            total = int(self._conn.execute("SELECT COUNT(*)" + where, params).fetchone()[0])
            rows = self._conn.execute(
                columns + where + " AND id > ? ORDER BY id ASC LIMIT ?", [*params, after_id, limit + 1]
            ).fetchall()
        has_more = len(rows) > limit
        items = self._camera_items(rows[:limit])
        return {"total": total, "items": items, "returned": len(items), "limit": limit,
                "after_id": after_id, "has_more": has_more,
                "next_after_id": items[-1]["id"] if has_more else None}

    @staticmethod
    def _camera_items(rows) -> List[Dict[str, Any]]:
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

    def apply_camera_batch(self, body: Dict[str, Any], *, actor: str) -> Dict[str, Any]:
        with self._lock:
            return apply_camera_batch(self._conn, body, actor=actor)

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
        if mode not in ("insert_only", "upsert"):
            return {"valid": False, "committed": False, "issues": [
                {"row_number": 0, "field": "mode", "code": "INVALID_IMPORT_MODE", "message": "不支持的导入模式"}]}
        with self._lock:
            # Match the transaction's duplicate check, including soft-deleted records.
            existing = self._conn.execute(
                "SELECT cabinet, channel_no FROM camera_ledger"
            ).fetchall() if mode == "insert_only" else []
            report = preview_csv_import(csv_bytes, existing_cabinet_channels=existing)
            payload = report.to_dict()
            if commit:
                payload["committed"] = False
                if report.valid:
                    try:
                        payload.update(commit_import_transaction(self._conn, report.normalized_rows, mode=mode))
                    except sqlite3.IntegrityError:
                        payload["valid"] = False
                        payload["issues"].append({
                            "row_number": 0, "field": "rows", "code": "IMPORT_CONFLICT",
                            "message": "台账记录存在冲突，本次导入已回滚，请重新预检"})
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
                f"FROM ir_hotspots {where} ORDER BY max_temp_c DESC, id ASC LIMIT ?",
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

    def query_ticket_workbench(self, **filters):
        with self._lock:
            return query_ticket_workbench(self._conn, **filters)

    def transition_alert_ticket(self, ticket_id: int, *, action: str, actor: str, note: str = "", expected_token: Optional[str] = None) -> Optional[Dict[str, Any]]:
        with self._lock:
            return transition_ticket(self._conn, ticket_id, action=action, actor=actor, note=note, expected_token=expected_token)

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

    def get_camera_timeline(self, camera_id: int, *, limit: int = 50, event_type: Optional[str] = None) -> Optional[Dict[str, Any]]:
        with self._lock:
            return build_camera_lifecycle_timeline(self._conn, camera_id, limit=limit, event_type=event_type)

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
    # SO_REUSEADDR can bind over an already active socket on Windows.
    allow_reuse_address = os.name != "nt"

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
        if bool(tls_cert_path) != bool(tls_key_path):
            raise ValueError("TLS_CERT_AND_KEY_REQUIRED")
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
        self.alert_bridge: Optional[AlertOutboundBridge] = None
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
        try:
            if tls_cert_path and tls_key_path:
                ssl_ctx = build_server_ssl_context(tls_cert_path, tls_key_path)
                self.socket = ssl_ctx.wrap_socket(self.socket, server_side=True)
                self.tls_enabled = True
                cert_meta = inspect_certificate(tls_cert_path, key_path=tls_key_path)
                self.tls_info = {"enabled": True, "protocol": "https", "min_tls": "TLSv1.2", **cert_meta}
            self.alert_bridge = AlertOutboundBridge(
                hub=self.alert_hub, notifier=self.notifier, enabled=True, min_severity="warning",
            )
        except BaseException:
            self.server_close()
            raise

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
            if self.alert_bridge is not None:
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
        return True, rid, parsed.path, parse_qs(parsed.query, keep_blank_values=(parsed.path == "/api/v1/cameras" and method == "GET")), actor

    def do_GET(self) -> None:
        ok, rid, path, qs, actor = self._guard("GET")
        if not ok:
            return

        if dispatch_route(self, "GET", rid, path, qs, actor):
            return

        self._send_json(404, {"ok": False, "code": "NOT_FOUND", "path": path, "request_id": rid}, rid)

    def do_POST(self) -> None:
        ok, rid, path, qs, actor = self._guard("POST")
        if not ok:
            return

        length = int(self.headers.get("Content-Length", "0") or "0")
        raw_body = self.rfile.read(length) if length > 0 else b""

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

        if dispatch_route(self, "POST", rid, path, qs, actor, raw_body=raw_body):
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

        if dispatch_route(self, "PUT", rid, path, {}, actor, body=body):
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

        if dispatch_route(self, "DELETE", rid, path, {}, actor):
            return

        self._send_json(404, {"ok": False, "code": "NOT_FOUND", "request_id": rid}, rid)
