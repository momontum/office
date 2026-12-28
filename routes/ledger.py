"""HTTP ledger handlers. Called only after the central request guard."""
from __future__ import annotations

from field_rules_remediation import apply_field_rule_defaults
from firmware_audit_service import export_firmware_audit_csv
from ledger_field_rules import delete_field_rule
from ledger_field_rules import list_field_rules
from ledger_field_rules import upsert_field_rule
from ledger_field_rules import validate_ledger_against_rules
from ledger_import_service import generate_csv_template
from ledger_history_service import BatchConflict
from camera_lifecycle_timeline import TIMELINE_EVENT_TYPES
from ledger_qa_remediation import build_quality_remediation_plan
from ledger_qa_remediation import export_remediation_plan_csv
from qa_batch_apply_service import apply_orphan_remediation_drafts
from reporting_export_service import export_cameras_ledger_csv
import json
import urllib.parse
from .common import _RE_CAMERA_ID, _RE_CAMERA_TIMELINE, _RE_FIELD_RULE_ID, _RE_KB_ID, _RE_REV_ROLLBACK, _RE_TAG_CSV, _RE_TAG_PROBE


def handle_get(self, rid, path, qs, actor) -> bool:
    if path == "/api/v1/cameras":
        if any(key in qs for key in ("limit", "after_id", "q")):
            try:
                if any(len(qs.get(key, [])) > 1 for key in ("limit", "after_id", "q", "cabinet", "status")):
                    raise ValueError("duplicate camera query parameter")
                def number(key, default):
                    raw = qs.get(key, [str(default)])[0]
                    if len(raw) > 19 or not raw.isascii() or not raw.isdecimal():
                        raise ValueError(f"invalid {key}")
                    return int(raw)
                page = self.server.repo.query_cameras_page(
                    cabinet=qs.get("cabinet", [None])[0], status=qs.get("status", [None])[0],
                    keyword=qs.get("q", [None])[0], limit=number("limit", 100),
                    after_id=number("after_id", 0),
                )
            except ValueError as exc:
                self._send_json(400, {"ok": False, "code": "INVALID_CAMERA_PAGE", "message": str(exc), "request_id": rid}, rid)
                return True
            self._send_json(200, {"ok": True, **page, "request_id": rid}, rid)
        else:
            rows = self.server.repo.query_cameras(cabinet=qs.get("cabinet", [None])[0], status=qs.get("status", [None])[0])
            self._send_json(200, {"ok": True, "total": len(rows), "items": rows, "request_id": rid}, rid)
        return True

    if path == "/api/v1/cameras/cabinets":
        rows = self.server.repo.query_cabinet_stats()
        self._send_json(200, {"ok": True, "total": len(rows), "items": rows, "request_id": rid}, rid)
        return True

    if path == "/api/v1/cameras/offline":
        rows = self.server.repo.query_cameras(status="offline")
        self._send_json(200, {"ok": True, "total": len(rows), "items": rows, "request_id": rid}, rid)
        return True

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
        return True

    m_cam = _RE_CAMERA_ID.match(path)
    if m_cam:
        item = self.server.repo.get_camera(int(m_cam.group(1)))
        if not item:
            self._send_json(404, {"ok": False, "code": "CAMERA_NOT_FOUND", "request_id": rid}, rid)
            return True
        self._send_json(200, {"ok": True, "item": item, "request_id": rid}, rid)
        return True

    if path == "/api/v1/kb/articles":
        rows = self.server.repo.search_kb(keyword=qs.get("q", [""])[0])
        self._send_json(200, {"ok": True, "total": len(rows), "items": rows, "request_id": rid}, rid)
        return True

    if path == "/api/v1/kb/categories":
        cats = self.server.repo.list_kb_categories()
        self._send_json(200, {"ok": True, "total": len(cats), "items": cats, "request_id": rid}, rid)
        return True

    m_kb = _RE_KB_ID.match(path)
    if m_kb:
        art = self.server.repo.get_kb_article(int(m_kb.group(1)))
        if not art:
            self._send_json(404, {"ok": False, "code": "KB_NOT_FOUND", "request_id": rid}, rid)
            return True
        self._send_json(200, {"ok": True, "item": art, "request_id": rid}, rid)
        return True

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
        return True

    if path == "/api/v1/kb/search/ranked":
        q = qs.get("q", [""])[0]
        cat = qs.get("category", [""])[0]
        limit = int(qs.get("limit", ["20"])[0])
        res = self.server.repo.search_kb_ranked(q, category=cat, limit=limit)
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/cameras/revisions":
        cam_raw = qs.get("camera_id", [None])[0]
        limit = int(qs.get("limit", ["50"])[0])
        items = self.server.repo.list_ledger_revisions(camera_id=int(cam_raw) if cam_raw else None, limit=limit)
        self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
        return True

    if path == "/api/v1/cameras/quality-audit":
        qa = self.server.repo.audit_ledger_quality()
        self._send_json(200, {"ok": True, **qa, "request_id": rid}, rid)
        return True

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
        return True

    if path == "/api/v1/cameras/field-rules":
        with self.server.repo._lock:
            items = list_field_rules(self.server.repo._conn)
        self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
        return True

    if path == "/api/v1/cameras/field-rules/validate":
        with self.server.repo._lock:
            rep = validate_ledger_against_rules(self.server.repo._conn)
        self._send_json(200, {"ok": True, **rep, "request_id": rid}, rid)
        return True

    m_tl = _RE_CAMERA_TIMELINE.match(path)
    if m_tl:
        try:
            raw_id, raw_limit = m_tl.group(1), qs.get("limit", ["50"])[0]
            event_type = qs.get("event_type", [None])[0]
            if (len(raw_id) > 19 or len(raw_limit) > 3 or not raw_limit.isascii() or not raw_limit.isdecimal()
                    or not 1 <= int(raw_id) <= 2**63 - 1 or not 1 <= int(raw_limit) <= 200
                    or (event_type is not None and event_type not in TIMELINE_EVENT_TYPES)
                    or any(len(qs.get(key, [])) > 1 for key in ("limit", "event_type"))):
                raise ValueError("INVALID_TIMELINE_QUERY")
            cid, limit = int(raw_id), int(raw_limit)
        except ValueError:
            self._send_json(400, {"ok": False, "code": "INVALID_TIMELINE_QUERY", "request_id": rid}, rid)
            return True
        tl = self.server.repo.get_camera_timeline(cid, limit=limit, event_type=event_type)
        if not tl:
            self._send_json(404, {"ok": False, "code": "CAMERA_NOT_FOUND", "request_id": rid}, rid)
            return True
        self._send_json(200, {"ok": True, **tl, "request_id": rid}, rid)
        return True

    if path == "/api/v1/cameras/firmware-audit":
        rep = self.server.repo.get_firmware_audit_report()
        self._send_json(200, {"ok": True, **rep, "request_id": rid}, rid)
        return True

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
        return True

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
        return True

    if path == "/api/v1/cameras/tags":
        tf = qs.get("tag", [None])[0]
        res = self.server.repo.list_camera_tags_summary(tag_filter=tf)
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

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
        return True

    return False


def handle_post(self, rid, path, qs, actor, raw_body) -> bool:
    if path == "/api/v1/cameras":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8"))
            if isinstance(body, dict) and "batch_action" in body:
                try:
                    result = self.server.repo.apply_camera_batch(body, actor=actor)
                except BatchConflict as exc:
                    self._send_json(409, {"ok": False, "code": str(exc), "request_id": rid}, rid)
                    return True
                action = result["batch_action"]
                for item in result.pop("_offline_items", []):
                    self.server.alert_hub.publish(
                        event_type="camera_offline", severity="warning",
                        source=f"{item['cabinet']}/{item['camera_name']}",
                        message=f"点位 {item['channel_no']} ({item['ip_address']}) 状态变更为离线",
                        payload=item,
                    )
                self.server.auth.record_audit(actor, f"cameras.batch.{action}",
                                              result.get("batch_id", "preview"), "ok",
                                              f"changed={result['changed']}")
                self._send_json(200, {"ok": True, **result, "request_id": rid}, rid)
                return True
            created = self.server.repo.create_camera(body)
            self.server.auth.record_audit(actor, "cameras.create", f"id={created['id']}", "ok", created["camera_name"])
            self._send_json(201, {"ok": True, "item": created, "request_id": rid}, rid)
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
        return True

    if path in ("/api/v1/cameras/import/preview", "/api/v1/cameras/import/commit"):
        if not self._require_role("admin", actor, rid):
            return True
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
        return True

    if path == "/api/v1/kb/articles":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8"))
            art = self.server.repo.create_kb_article(body)
            self.server.auth.record_audit(actor, "kb.create", f"id={art['id']}", "ok", art["category"])
            self._send_json(201, {"ok": True, "item": art, "request_id": rid}, rid)
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
        return True

    if path == "/api/v1/cameras/probe-batch":
        if not self._require_role("operator", actor, rid):
            return True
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
            return True
        self.server.auth.record_audit(actor or "operator", "cameras.probe_batch", f"probed={res['total_probed']}", "ok", f"updated={res['updated_count']}")
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    m_rev = _RE_REV_ROLLBACK.match(path)
    if m_rev:
        if not self._require_role("admin", actor, rid):
            return True
        try:
            res = self.server.repo.rollback_ledger_revision(revision_id=int(m_rev.group(1)), actor=actor or "admin")
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        if not res:
            self._send_json(404, {"ok": False, "code": "REVISION_NOT_FOUND", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "admin", "cameras.rollback", f"rev_id={m_rev.group(1)}", "ok", str(res.get("camera", {}).get("id", "")))
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/cameras/quality-remediation/apply":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            dry_run = bool(body.get("dry_run", False))
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        with self.server.repo._lock:
            res = apply_orphan_remediation_drafts(self.server.repo._conn, dry_run=dry_run, actor=actor or "admin")
        if not dry_run and res.get("inserted_count", 0) > 0:
            self.server.auth.record_audit(actor or "admin", "cameras.qa_remediation.apply", f"inserted={res['inserted_count']}", "ok", "")
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/cameras/field-rules":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            with self.server.repo._lock:
                rule = upsert_field_rule(self.server.repo._conn, body, actor=actor or "admin")
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "admin", "cameras.field_rule.upsert", rule["field_name"], "ok", rule["rule_type"])
        self._send_json(201, {"ok": True, "rule": rule, "request_id": rid}, rid)
        return True

    if path == "/api/v1/cameras/field-rules/remediate":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            dry_run = bool(body.get("dry_run", False))
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        with self.server.repo._lock:
            res = apply_field_rule_defaults(self.server.repo._conn, dry_run=dry_run, actor=actor or "admin")
        if not dry_run and res.get("patched_cameras_count", 0) > 0:
            self.server.auth.record_audit(actor or "admin", "cameras.field_rules.remediate", f"patched={res['patched_cameras_count']}", "ok", "")
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/cameras/firmware-audit":
        if not self._require_role("operator", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            items = body.get("items") if isinstance(body, dict) else body
            res = self.server.repo.record_camera_firmware_batch(items, actor=actor or "operator")
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "operator", "cameras.firmware_audit.record", f"saved={res['saved_count']}", "ok", f"skipped={res['skipped_count']}")
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/cameras/firmware-audit/tickets":
        if not self._require_role("operator", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            dry_run = bool(body.get("dry_run", False))
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        res = self.server.repo.create_firmware_drift_tickets(dry_run=dry_run, actor=actor or "operator")
        if not dry_run and res.get("created_or_updated", 0) > 0:
            self.server.auth.record_audit(actor or "operator", "cameras.firmware_audit.tickets", f"created={res['created_or_updated']}", "ok", "")
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/cameras/firmware-audit/schedule-maintenance":
        if not self._require_role("operator", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            cab_flt = body.get("cabinet")
            auto_sil = bool(body.get("auto_silence", True))
            dry_run = bool(body.get("dry_run", False))
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        res = self.server.repo.schedule_firmware_maintenance(
            cabinet_filter=str(cab_flt) if cab_flt else None,
            auto_silence=auto_sil,
            dry_run=dry_run,
            actor=actor or "operator",
        )
        if not dry_run and res.get("created_count", 0) > 0:
            self.server.auth.record_audit(actor or "operator", "cameras.firmware.schedule_maintenance", f"created={res['created_count']}", "ok", f"auto_silence={auto_sil}")
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/cameras/tags/batch":
        if not self._require_role("operator", actor, rid):
            return True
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
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "operator", "cameras.tags.batch", res["mode"], "ok", f"cams={res['affected_cameras']}")
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    m_tp = _RE_TAG_PROBE.match(path)
    if m_tp:
        if not self._require_role("operator", actor, rid):
            return True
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
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "operator", "cameras.tags.probe", tag_val, "ok", f"probed={res['total_probed']}")
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    return False


def handle_put(self, rid, path, qs, actor, body) -> bool:
    m_cam = _RE_CAMERA_ID.match(path)
    if m_cam:
        cid = int(m_cam.group(1))
        try:
            updated = self.server.repo.update_camera(cid, body)
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        if not updated:
            self._send_json(404, {"ok": False, "code": "CAMERA_NOT_FOUND", "request_id": rid}, rid)
            return True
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
        return True

    m_kb = _RE_KB_ID.match(path)
    if m_kb:
        kid = int(m_kb.group(1))
        try:
            updated = self.server.repo.update_kb_article(kid, body)
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        if not updated:
            self._send_json(404, {"ok": False, "code": "KB_NOT_FOUND", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor, "kb.update", f"id={kid}", "ok", updated["category"])
        self._send_json(200, {"ok": True, "item": updated, "request_id": rid}, rid)
        return True

    return False


def handle_delete(self, rid, path, qs, actor) -> bool:
    m_cam = _RE_CAMERA_ID.match(path)
    if m_cam:
        cid = int(m_cam.group(1))
        deleted = self.server.repo.delete_camera(cid)
        if not deleted:
            self._send_json(404, {"ok": False, "code": "CAMERA_NOT_FOUND", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor, "cameras.delete", f"id={cid}", "ok", "soft_deleted")
        self._send_json(200, {"ok": True, "deleted_id": cid, "request_id": rid}, rid)
        return True

    m_kb = _RE_KB_ID.match(path)
    if m_kb:
        kid = int(m_kb.group(1))
        archived = self.server.repo.delete_kb_article(kid)
        if not archived:
            self._send_json(404, {"ok": False, "code": "KB_NOT_FOUND", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor, "kb.delete", f"id={kid}", "ok", "archived")
        self._send_json(200, {"ok": True, "archived_id": kid, "request_id": rid}, rid)
        return True

    m_fr = _RE_FIELD_RULE_ID.match(path)
    if m_fr:
        fid = int(m_fr.group(1))
        with self.server.repo._lock:
            removed = delete_field_rule(self.server.repo._conn, fid)
        if not removed:
            self._send_json(404, {"ok": False, "code": "FIELD_RULE_NOT_FOUND", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "admin", "cameras.field_rule.delete", f"id={fid}", "ok", "deleted")
        self._send_json(200, {"ok": True, "deleted_id": fid, "request_id": rid}, rid)
        return True

    return False
