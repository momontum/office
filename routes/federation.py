"""HTTP federation handlers. Called only after the central request guard."""
from __future__ import annotations

from federation_diff_report import build_federation_diff_markdown
from federation_diff_service import diff_federation_snapshots
from federation_failover_service import score_federation_nodes
from federation_trend_service import analyze_federation_sync_trends
import json
from .common import _RE_FED_NODE_ID, _RE_SYNC_PREVIEW_APPLY


def handle_get(self, rid, path, qs, actor) -> bool:
    if path == "/api/v1/federation/nodes":
        nodes = self.server.repo.list_federation_nodes()
        self._send_json(200, {"ok": True, "total": len(nodes), "items": nodes, "request_id": rid}, rid)
        return True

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
        return True

    if path == "/api/v1/federation/sync":
        limit = int(qs.get("limit", ["20"])[0])
        snaps = self.server.repo.list_federation_snapshots(limit=limit)
        self._send_json(
            200,
            {"ok": True, "scheduler": self.server.federation_sync.status_dict(), "snapshots": snaps, "request_id": rid},
            rid,
        )
        return True

    if path == "/api/v1/sync/preview-sessions":
        limit = int(qs.get("limit", ["30"])[0])
        items = self.server.repo.list_sync_preview_sessions(limit=limit)
        self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
        return True

    if path == "/api/v1/federation/failover-plan":
        summary = self.server.repo.get_federation_summary(timeout_sec=1.5)
        plan = score_federation_nodes(summary)
        self._send_json(200, {"ok": True, **plan, "request_id": rid}, rid)
        return True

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
        return True

    if path == "/api/v1/federation/sync/trends":
        limit = int(qs.get("limit", ["30"])[0])
        with self.server.repo._lock:
            tr = analyze_federation_sync_trends(self.server.repo._conn, limit=limit)
        self._send_json(200, {"ok": True, **tr, "request_id": rid}, rid)
        return True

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
            return True
        self._send_json(200, {"ok": True, **diff, "request_id": rid}, rid)
        return True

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
            return True
        fmt = qs.get("format", ["markdown"])[0].lower()
        if fmt == "json":
            self._send_json(200, {"ok": True, **rep, "request_id": rid}, rid)
        else:
            self._send_raw(200, rep["markdown"].encode("utf-8"), "text/markdown; charset=utf-8", rid)
        return True

    return False


def handle_post(self, rid, path, qs, actor, raw_body) -> bool:
    if path == "/api/v1/federation/nodes":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8"))
            node = self.server.repo.upsert_federation_node(body, policy=self.server.policy)
            self.server.auth.record_audit(actor, "federation.node.upsert", node["node_name"], "ok", node["base_url"])
            self._send_json(201, {"ok": True, "item": node, "request_id": rid}, rid)
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
        return True

    if path == "/api/v1/sync/export":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            passphrase = str(body.get("passphrase", ""))
            source_node = str(body.get("source_node", "momontum-office"))
            bundle_bytes, meta = self.server.repo.export_encrypted_sync(passphrase=passphrase, source_node=source_node)
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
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
        return True

    if path == "/api/v1/sync/import":
        if not self._require_role("admin", actor, rid):
            return True
        passphrase = self.headers.get("X-Sync-Passphrase", "")
        dry_run = qs.get("dry_run", ["0"])[0].lower() in ("1", "true", "yes")
        try:
            res = self.server.repo.import_encrypted_sync(envelope_bytes=raw_body, passphrase=passphrase, dry_run=dry_run)
        except PermissionError as exc:
            self._send_json(403, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor, "sync.import", f"dry_run={dry_run}", "ok", res.get("source_node", ""))
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/federation/sync":
        if not self._require_role("operator", actor, rid):
            return True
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
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "operator", "federation.sync.configure", f"running={st['running']}", "ok", f"run_now={bool(run_res)}")
        self._send_json(200, {"ok": True, "scheduler": st, "run_now_result": run_res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/sync/diff-preview":
        if not self._require_role("admin", actor, rid):
            return True
        passphrase = self.headers.get("X-Sync-Passphrase", "")
        try:
            diff = self.server.repo.preview_sync_diff(envelope_bytes=raw_body, passphrase=passphrase)
        except PermissionError as exc:
            self._send_json(403, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        self._send_json(200, {"ok": True, **diff, "request_id": rid}, rid)
        return True

    if path == "/api/v1/sync/merge":
        if not self._require_role("admin", actor, rid):
            return True
        passphrase = self.headers.get("X-Sync-Passphrase", "")
        strategy = qs.get("strategy", ["merge_prefer_online"])[0]
        try:
            res = self.server.repo.merge_encrypted_sync(envelope_bytes=raw_body, passphrase=passphrase, strategy=strategy, actor=actor or "admin")
        except PermissionError as exc:
            self._send_json(403, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "admin", "sync.merge", strategy, "ok", f"sha256={res['receipt_sha256'][:12]}")
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/sync/preview-sessions":
        if not self._require_role("admin", actor, rid):
            return True
        passphrase = self.headers.get("X-Sync-Passphrase", "")
        try:
            res = self.server.repo.create_sync_preview_session(envelope_bytes=raw_body, passphrase=passphrase, actor=actor or "admin")
        except PermissionError as exc:
            self._send_json(403, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "admin", "sync.preview.create", f"id={res['preview_id']}", "ok", res.get("source_node", ""))
        self._send_json(201, {"ok": True, **res, "request_id": rid}, rid)
        return True

    m_sp = _RE_SYNC_PREVIEW_APPLY.match(path)
    if m_sp:
        if not self._require_role("admin", actor, rid):
            return True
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
            return True
        except PermissionError as exc:
            self._send_json(403, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "admin", "sync.preview.apply", f"id={pid}", "ok", strategy)
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/federation/failover-evaluate":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            force = bool(body.get("force", False))
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        summary = self.server.repo.get_federation_summary(timeout_sec=1.5)
        res = self.server.failover_ctrl.evaluate_and_record(summary, force=force, actor=actor or "admin")
        if res.get("switched"):
            self.server.auth.record_audit(actor or "admin", "federation.failover.switch", str(res.get("active_primary")), "ok", res.get("switch_reason", ""))
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    return False


def handle_delete(self, rid, path, qs, actor) -> bool:
    m_fed = _RE_FED_NODE_ID.match(path)
    if m_fed:
        nid = int(m_fed.group(1))
        deleted = self.server.repo.delete_federation_node(nid)
        if not deleted:
            self._send_json(404, {"ok": False, "code": "FEDERATION_NODE_NOT_FOUND", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor, "federation.node.delete", f"id={nid}", "ok", "removed")
        self._send_json(200, {"ok": True, "deleted_id": nid, "request_id": rid}, rid)
        return True

    return False
