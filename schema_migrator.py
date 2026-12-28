"""P236: 多版本 SQLite Schema 幂等无损迁移引擎（支持从旧版 v4.2 台账库原地升迁至 v2.5.0 GA）"""
from __future__ import annotations

import os
import sqlite3
import time
import uuid
from pathlib import Path

from local_recovery import snapshot_sqlite
from typing import Any, Callable, Dict, List, Optional, Tuple


MigrationFn = Callable[[sqlite3.Connection], None]


def _col_names(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _m001_core_tables(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS camera_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cabinet TEXT NOT NULL,
            channel_no TEXT NOT NULL,
            camera_name TEXT NOT NULL,
            ip_address TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'online',
            remark TEXT DEFAULT ''
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ir_hotspots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            camera_name TEXT NOT NULL,
            cabinet TEXT NOT NULL,
            max_temp_c REAL NOT NULL,
            threshold_c REAL NOT NULL DEFAULT 75.0,
            sampled_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS kb_articles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symptom TEXT NOT NULL,
            solution TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'camera'
        );
        """
    )


def _m002_custom_attrs_column(conn: sqlite3.Connection) -> None:
    if "custom_attrs_json" not in _col_names(conn, "camera_ledger"):
        conn.execute("ALTER TABLE camera_ledger ADD COLUMN custom_attrs_json TEXT DEFAULT '{}';")
    conn.execute("UPDATE camera_ledger SET custom_attrs_json = '{}' WHERE custom_attrs_json IS NULL;")


def _m003_soft_delete_and_archive(conn: sqlite3.Connection) -> None:
    if "deleted_at" not in _col_names(conn, "camera_ledger"):
        conn.execute("ALTER TABLE camera_ledger ADD COLUMN deleted_at TEXT DEFAULT NULL;")
    if "archived_at" not in _col_names(conn, "kb_articles"):
        conn.execute("ALTER TABLE kb_articles ADD COLUMN archived_at TEXT DEFAULT NULL;")


def _m004_ir_thresholds_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ir_thresholds (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cabinet TEXT NOT NULL,
            camera_name TEXT NOT NULL UNIQUE,
            threshold_c REAL NOT NULL DEFAULT 75.0,
            updated_at TEXT NOT NULL
        );
        """
    )
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    rows = conn.execute("SELECT DISTINCT cabinet, camera_name, threshold_c FROM ir_hotspots").fetchall()
    for r in rows:
        conn.execute(
            "INSERT OR IGNORE INTO ir_thresholds(cabinet, camera_name, threshold_c, updated_at) VALUES (?,?,?,?)",
            (r[0], r[1], float(r[2]), now),
        )


def _m005_indexes_for_wal_perf(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE INDEX IF NOT EXISTS idx_camera_cabinet_status ON camera_ledger(cabinet, status, deleted_at);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ir_hotspots_camera_ts ON ir_hotspots(camera_name, sampled_at);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_kb_category_archived ON kb_articles(category, archived_at);")


def _m006_federation_nodes_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS federation_nodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            node_name TEXT NOT NULL UNIQUE,
            base_url TEXT NOT NULL,
            region TEXT NOT NULL DEFAULT 'default',
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );
        """
    )


def _m007_patrol_and_alert_tickets_v2_7(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS patrol_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trigger TEXT NOT NULL,
            status TEXT NOT NULL,
            total_cameras INTEGER NOT NULL DEFAULT 0,
            online_cameras INTEGER NOT NULL DEFAULT 0,
            capture_ok INTEGER NOT NULL DEFAULT 0,
            capture_failed INTEGER NOT NULL DEFAULT 0,
            ir_alert_count INTEGER NOT NULL DEFAULT 0,
            open_tickets INTEGER NOT NULL DEFAULT 0,
            elapsed_ms REAL NOT NULL DEFAULT 0,
            summary_json TEXT NOT NULL DEFAULT '{}',
            report_md TEXT NOT NULL DEFAULT '',
            report_html TEXT NOT NULL DEFAULT '',
            finished_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS alert_silences (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            alertname TEXT NOT NULL DEFAULT '',
            cabinet TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL DEFAULT 'admin',
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            expires_epoch REAL NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS alert_tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fingerprint TEXT NOT NULL UNIQUE,
            alertname TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'warning',
            cabinet TEXT NOT NULL DEFAULT '',
            camera_name TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'firing',
            labels_json TEXT NOT NULL DEFAULT '{}',
            silence_id INTEGER DEFAULT NULL,
            acked_by TEXT DEFAULT NULL,
            ack_note TEXT DEFAULT '',
            acked_at TEXT DEFAULT NULL,
            resolved_at TEXT DEFAULT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_alert_tickets_status ON alert_tickets(status, updated_at);")


def _m008_runbook_executions_v2_9(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS runbook_executions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trigger_type TEXT NOT NULL,
            target_ref TEXT NOT NULL,
            actor TEXT NOT NULL DEFAULT 'admin',
            verdict TEXT NOT NULL,
            elapsed_ms REAL NOT NULL DEFAULT 0,
            steps_json TEXT NOT NULL DEFAULT '[]',
            matched_kb_json TEXT NOT NULL DEFAULT '[]',
            draft_md TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        """
    )


def _m009_rbac_users_persistence_v3_1(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS rbac_users (
            username TEXT PRIMARY KEY,
            salt_hex TEXT NOT NULL,
            dk_hex TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'viewer',
            updated_at TEXT NOT NULL
        );
        """
    )


def _m010_persistent_audit_logs_v3_2(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            target TEXT NOT NULL,
            outcome TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT ''
        );
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_logs_ts ON audit_logs(ts DESC);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_logs_actor_action ON audit_logs(actor, action);")


def _m011_outbound_notifications_v3_3(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS notification_channels (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            channel_type TEXT NOT NULL DEFAULT 'generic',
            webhook_url TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            rate_limit_per_min INTEGER NOT NULL DEFAULT 10,
            min_severity TEXT NOT NULL DEFAULT 'warning',
            created_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS notification_outbox (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            channel_id INTEGER NOT NULL,
            channel_name TEXT NOT NULL,
            status TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            payload_json TEXT NOT NULL DEFAULT '{}',
            last_error TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_outbox_status ON notification_outbox(status, id);")


def _m012_maintenance_windows_v3_6(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS maintenance_windows (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            cabinet TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            start_at TEXT NOT NULL,
            end_at TEXT NOT NULL,
            duration_minutes INTEGER NOT NULL DEFAULT 60,
            auto_silence INTEGER NOT NULL DEFAULT 1,
            silence_id INTEGER DEFAULT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL DEFAULT 'operator',
            completed_by TEXT DEFAULT NULL,
            completed_at TEXT DEFAULT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_maintenance_status ON maintenance_windows(status, id);")


def _m013_shift_handovers_v3_7(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS shift_handovers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shift_name TEXT NOT NULL,
            outgoing_actor TEXT NOT NULL,
            incoming_actor TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending_ack',
            summary_note TEXT NOT NULL DEFAULT '',
            carried_tickets_count INTEGER NOT NULL DEFAULT 0,
            carried_windows_count INTEGER NOT NULL DEFAULT 0,
            carried_alerts_count INTEGER NOT NULL DEFAULT 0,
            snapshot_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            acknowledged_by TEXT DEFAULT NULL,
            acknowledged_at TEXT DEFAULT NULL
        );
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_handover_status ON shift_handovers(status, id);")


def _m014_federation_snapshots_v3_8(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS federation_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trigger TEXT NOT NULL DEFAULT 'scheduled',
            total_nodes INTEGER NOT NULL DEFAULT 0,
            healthy_nodes INTEGER NOT NULL DEFAULT 0,
            degraded_nodes INTEGER NOT NULL DEFAULT 0,
            total_cameras INTEGER NOT NULL DEFAULT 0,
            total_offline_cameras INTEGER NOT NULL DEFAULT 0,
            total_ir_alerts INTEGER NOT NULL DEFAULT 0,
            elapsed_ms REAL NOT NULL DEFAULT 0,
            summary_json TEXT NOT NULL DEFAULT '{}',
            synced_at TEXT NOT NULL
        );
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_fed_snap_synced ON federation_snapshots(id DESC);")


def _m015_thermal_profiles_v3_9(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS thermal_profiles (
            profile_key TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            default_threshold_c REAL NOT NULL DEFAULT 75.0,
            critical_delta_c REAL NOT NULL DEFAULT 10.0,
            description TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS thermal_profile_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            profile_key TEXT NOT NULL,
            applied_threshold_c REAL NOT NULL,
            applied_by TEXT NOT NULL,
            applied_at TEXT NOT NULL,
            updated_cameras INTEGER NOT NULL DEFAULT 0
        );
        """
    )
    now = "2026-12-20T00:00:00Z"
    seeds = (
        ("winter_normal", "冬季常规负荷阈值组", 70.0, 10.0, "适用于冬季低温环境，提前预警变压器与汇集屏柜接头异常温升", now),
        ("summer_peak", "夏季高温大负荷阈值组", 82.0, 12.0, "适用于夏季高环温与迎峰度夏时段，降低误报率并保留严重超温熔断", now),
        ("heavy_load", "重载检修观察阈值组", 78.0, 10.0, "适用于倒闸操作或短时重载观察窗口", now),
    )
    conn.executemany(
        "INSERT OR IGNORE INTO thermal_profiles(profile_key, name, default_threshold_c, critical_delta_c, description, updated_at) "
        "VALUES (?,?,?,?,?,?)",
        seeds,
    )


def _m016_ledger_revisions_v4_0(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ledger_revisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            camera_id INTEGER NOT NULL,
            op TEXT NOT NULL,
            actor TEXT NOT NULL DEFAULT 'admin',
            snapshot_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ledger_rev_cam ON ledger_revisions(camera_id, id DESC);")


def _m017_sync_preview_and_cabinet_overrides_v4_1(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sync_preview_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            envelope_sha256 TEXT NOT NULL,
            source_node TEXT NOT NULL DEFAULT '',
            has_conflicts INTEGER NOT NULL DEFAULT 0,
            inserts_count INTEGER NOT NULL DEFAULT 0,
            updates_count INTEGER NOT NULL DEFAULT 0,
            conflicts_count INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'pending',
            diff_json TEXT NOT NULL DEFAULT '{}',
            created_by TEXT NOT NULL DEFAULT 'admin',
            created_at TEXT NOT NULL,
            applied_at TEXT DEFAULT NULL,
            receipt_sha256 TEXT DEFAULT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS thermal_cabinet_overrides (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cabinet TEXT NOT NULL UNIQUE,
            threshold_c REAL NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            updated_by TEXT NOT NULL DEFAULT 'admin',
            updated_at TEXT NOT NULL
        );
        """
    )


def _m018_failover_events_v4_3(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS failover_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            from_node TEXT NOT NULL DEFAULT '',
            to_node TEXT NOT NULL,
            reason TEXT NOT NULL,
            actor TEXT NOT NULL DEFAULT 'system',
            primary_weight REAL NOT NULL DEFAULT 0.0,
            plan_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_failover_events_id ON failover_events(id DESC);")


def _m019_chunk_resume_states_v4_4(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS chunk_resume_states (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_sha256 TEXT NOT NULL,
            part_count INTEGER NOT NULL DEFAULT 0,
            missing_count INTEGER NOT NULL DEFAULT 0,
            corrupt_count INTEGER NOT NULL DEFAULT 0,
            patched_count INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'verified',
            actor TEXT NOT NULL DEFAULT 'admin',
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chunk_resume_id ON chunk_resume_states(id DESC);")


def _m020_ledger_field_rules_v4_5(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ledger_field_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            field_name TEXT NOT NULL UNIQUE,
            rule_type TEXT NOT NULL,
            pattern_or_values TEXT NOT NULL DEFAULT '',
            severity TEXT NOT NULL DEFAULT 'warning',
            enabled INTEGER NOT NULL DEFAULT 1,
            updated_by TEXT NOT NULL DEFAULT 'admin',
            updated_at TEXT NOT NULL
        );
        """
    )


def _m021_alert_escalation_v4_8(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS alert_escalation_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            severity TEXT NOT NULL UNIQUE,
            timeout_minutes REAL NOT NULL DEFAULT 30.0,
            target_channel TEXT NOT NULL DEFAULT 'oncall-lead',
            notify_level TEXT NOT NULL DEFAULT 'critical',
            enabled INTEGER NOT NULL DEFAULT 1,
            updated_by TEXT NOT NULL DEFAULT 'system',
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS alert_escalation_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_id INTEGER NOT NULL,
            alertname TEXT NOT NULL,
            severity TEXT NOT NULL,
            age_minutes REAL NOT NULL DEFAULT 0.0,
            timeout_minutes REAL NOT NULL DEFAULT 30.0,
            target_channel TEXT NOT NULL,
            actor TEXT NOT NULL DEFAULT 'escalation_engine',
            escalated_at TEXT NOT NULL
        );
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_escalation_logs_ticket ON alert_escalation_logs(ticket_id);")
    now = "2026-12-20T00:00:00Z"
    conn.executemany(
        "INSERT OR IGNORE INTO alert_escalation_rules(severity, timeout_minutes, target_channel, notify_level, enabled, updated_by, updated_at) "
        "VALUES (?,?,?,?,1,'system',?)",
        (
            ("critical", 15.0, "ops-duty-lead", "critical", now),
            ("warning", 60.0, "ops-oncall-group", "warning", now),
        ),
    )


def _m022_oncall_and_firmware_v5_1(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS oncall_shifts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shift_name TEXT NOT NULL UNIQUE,
            oncall_actor TEXT NOT NULL,
            channel_name TEXT NOT NULL DEFAULT '',
            start_hour INTEGER NOT NULL DEFAULT 8,
            end_hour INTEGER NOT NULL DEFAULT 20,
            enabled INTEGER NOT NULL DEFAULT 1,
            note TEXT NOT NULL DEFAULT '',
            updated_by TEXT NOT NULL DEFAULT 'system',
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS camera_firmware_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            camera_id INTEGER NOT NULL UNIQUE,
            firmware_version TEXT NOT NULL,
            target_version TEXT NOT NULL DEFAULT '',
            config_sha256 TEXT NOT NULL DEFAULT '',
            baseline_sha256 TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'compliant',
            checked_by TEXT NOT NULL DEFAULT 'operator',
            checked_at TEXT NOT NULL
        );
        """
    )
    now = "2026-12-20T00:00:00Z"
    conn.executemany(
        "INSERT OR IGNORE INTO oncall_shifts(shift_name, oncall_actor, channel_name, start_hour, end_hour, enabled, note, updated_by, updated_at) "
        "VALUES (?,?,?,?,?,1,?,'system',?)",
        (
            ("白班值守", "operator", "ops-day-wecom", 8, 20, "08:00-20:00 常规值守", now),
            ("夜班值守", "admin", "ops-night-wecom", 20, 8, "20:00-次日08:00 跨零点夜间值守", now),
        ),
    )


def _m023_report_archives_and_camera_tags_v5_4(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ops_report_archives (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            report_type TEXT NOT NULL,
            title TEXT NOT NULL,
            period_label TEXT NOT NULL DEFAULT '',
            content_md TEXT NOT NULL,
            size_bytes INTEGER NOT NULL DEFAULT 0,
            sha256 TEXT NOT NULL,
            archived_by TEXT NOT NULL DEFAULT 'operator',
            archived_at TEXT NOT NULL
        );
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_report_archives_type ON ops_report_archives(report_type, id DESC);")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS camera_tags (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            camera_id INTEGER NOT NULL,
            tag TEXT NOT NULL,
            created_by TEXT NOT NULL DEFAULT 'operator',
            created_at TEXT NOT NULL,
            UNIQUE(camera_id, tag)
        );
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_camera_tags_tag ON camera_tags(tag, camera_id);")


def _m024_runbook_auto_triggers_v5_6(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS runbook_auto_triggers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rule_name TEXT NOT NULL UNIQUE,
            alertname_pattern TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'any',
            run_capture_verify INTEGER NOT NULL DEFAULT 1,
            enabled INTEGER NOT NULL DEFAULT 1,
            updated_by TEXT NOT NULL DEFAULT 'system',
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS runbook_auto_executions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rule_id INTEGER NOT NULL,
            ticket_id INTEGER NOT NULL,
            execution_id INTEGER NOT NULL,
            triggered_by TEXT NOT NULL DEFAULT 'operator',
            triggered_at TEXT NOT NULL,
            UNIQUE(rule_id, ticket_id)
        );
        """
    )
    now = "2026-12-20T00:00:00Z"
    conn.executemany(
        "INSERT OR IGNORE INTO runbook_auto_triggers(rule_name, alertname_pattern, severity, run_capture_verify, enabled, updated_by, updated_at) "
        "VALUES (?,?,?,?,1,'system',?)",
        (
            ("红外严重超温自动抓图排障", "InfraredHotspot", "critical", 1, now),
            ("摄像头离线自动连通性诊断", "CameraOffline", "any", 1, now),
        ),
    )


def _m025_camera_pagination_indexes(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE INDEX IF NOT EXISTS idx_camera_active_id ON camera_ledger(id) WHERE deleted_at IS NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_camera_active_status_id ON camera_ledger(status, id) WHERE deleted_at IS NULL")


def _m026_ir_monitoring_indexes(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ir_hotspots_temperature ON ir_hotspots(max_temp_c DESC)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_ir_hotspots_alert_temperature "
        "ON ir_hotspots(max_temp_c DESC) WHERE max_temp_c >= threshold_c"
    )
    # SQLite appends the rowid to each index, preserving sample ID order within each camera.
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ir_hotspots_camera_order ON ir_hotspots(camera_name)")


MIGRATIONS: Tuple[Tuple[int, str, MigrationFn], ...] = (
    (1, "001_core_tables_v4_2_compat", _m001_core_tables),
    (2, "002_camera_custom_attrs_json", _m002_custom_attrs_column),
    (3, "003_soft_delete_and_kb_archive", _m003_soft_delete_and_archive),
    (4, "004_ir_thresholds_sync", _m004_ir_thresholds_table),
    (5, "005_query_performance_indexes", _m005_indexes_for_wal_perf),
    (6, "006_federation_nodes_v2_6", _m006_federation_nodes_table),
    (7, "007_patrol_runs_and_alert_tickets_v2_7", _m007_patrol_and_alert_tickets_v2_7),
    (8, "008_runbook_executions_v2_9", _m008_runbook_executions_v2_9),
    (9, "009_rbac_users_persistence_v3_1", _m009_rbac_users_persistence_v3_1),
    (10, "010_persistent_audit_logs_v3_2", _m010_persistent_audit_logs_v3_2),
    (11, "011_outbound_notifications_v3_3", _m011_outbound_notifications_v3_3),
    (12, "012_maintenance_windows_v3_6", _m012_maintenance_windows_v3_6),
    (13, "013_shift_handovers_v3_7", _m013_shift_handovers_v3_7),
    (14, "014_federation_snapshots_v3_8", _m014_federation_snapshots_v3_8),
    (15, "015_thermal_profiles_v3_9", _m015_thermal_profiles_v3_9),
    (16, "016_ledger_revisions_v4_0", _m016_ledger_revisions_v4_0),
    (17, "017_sync_preview_and_cabinet_overrides_v4_1", _m017_sync_preview_and_cabinet_overrides_v4_1),
    (18, "018_failover_events_v4_3", _m018_failover_events_v4_3),
    (19, "019_chunk_resume_states_v4_4", _m019_chunk_resume_states_v4_4),
    (20, "020_ledger_field_rules_v4_5", _m020_ledger_field_rules_v4_5),
    (21, "021_alert_escalation_v4_8", _m021_alert_escalation_v4_8),
    (22, "022_oncall_and_firmware_v5_1", _m022_oncall_and_firmware_v5_1),
    (23, "023_report_archives_and_camera_tags_v5_4", _m023_report_archives_and_camera_tags_v5_4),
    (24, "024_runbook_auto_triggers_v5_6", _m024_runbook_auto_triggers_v5_6),
    (25, "025_camera_pagination_indexes", _m025_camera_pagination_indexes),
    (26, "026_ir_monitoring_indexes", _m026_ir_monitoring_indexes),
)


def apply_migrations(
    conn: sqlite3.Connection,
    *,
    db_path: Optional[str] = None,
    backup_before_upgrade: bool = True,
) -> Dict[str, Any]:
    """幂等执行全部未应用迁移；若存在旧版磁盘库且有待执行迁移，先生成 .pre_migrate.bak 备份。"""
    had_tables = bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchone())
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL
        );
        """
    )
    applied_set = {
        int(r[0]) for r in conn.execute("SELECT version FROM schema_migrations").fetchall()
    }
    pending = [m for m in MIGRATIONS if m[0] not in applied_set]

    backup_file: Optional[str] = None
    if pending and backup_before_upgrade and db_path and db_path != ":memory:" and os.path.exists(db_path):
        if had_tables:
            ts_tag = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
            backup_file = f"{db_path}.pre_migrate_{ts_tag}_{uuid.uuid4().hex[:8]}.bak"
            snapshot_sqlite(conn, Path(backup_file), require_office=False)

    newly_applied: List[int] = []
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    for version, name, fn in pending:
        # SQLite does not implicitly start a transaction for DDL. Commit each
        # step and its version together, or roll the whole step back on failure.
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (version,)).fetchone():
                # A concurrent process may have upgraded while we backed up.
                continue
            fn(conn)
            conn.execute(
                "INSERT INTO schema_migrations(version, name, applied_at) VALUES (?,?,?)",
                (version, name, now),
            )
        newly_applied.append(version)

    current_version = max(
        (int(r[0]) for r in conn.execute("SELECT version FROM schema_migrations").fetchall()),
        default=0,
    )
    return {
        "current_version": current_version,
        "latest_version": MIGRATIONS[-1][0],
        "newly_applied": newly_applied,
        "backup_file": backup_file,
        "up_to_date": current_version == MIGRATIONS[-1][0],
    }
