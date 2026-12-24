"""HTTP reporting handlers. Called only after the central request guard."""
from __future__ import annotations

from cabinet_sla_report import render_cabinet_sla_csv
from cabinet_sla_report import render_cabinet_sla_markdown
from ops_digest_bundle import generate_ops_digest_markdown
from periodic_ops_report import archive_periodic_ops_report
from periodic_ops_report import build_periodic_ops_report
from periodic_ops_report import build_periodic_ops_summary
from reporting_export_service import build_cabinet_summary_report
from reporting_export_service import render_cabinet_summary_csv
from reporting_export_service import render_cabinet_summary_markdown
import json
from .common import _RE_ARCHIVE_ID, _RE_PATROL_REPORT


def handle_get(self, rid, path, qs, actor) -> bool:
    if path == "/api/v1/patrol/runs":
        limit = int(qs.get("limit", ["20"])[0])
        items = self.server.repo.list_patrol_runs(limit=limit)
        self._send_json(
            200,
            {"ok": True, "total": len(items), "scheduler": self.server.patrol_scheduler.status_dict(), "items": items, "request_id": rid},
            rid,
        )
        return True

    m_pat = _RE_PATROL_REPORT.match(path)
    if m_pat:
        rid_num = int(m_pat.group(1))
        rec = self.server.repo.get_patrol_run(rid_num)
        if not rec:
            self._send_json(404, {"ok": False, "code": "PATROL_RUN_NOT_FOUND", "request_id": rid}, rid)
            return True
        fmt = qs.get("format", ["markdown"])[0].lower()
        if fmt == "html":
            self._send_raw(200, rec["report_html"].encode("utf-8"), "text/html; charset=utf-8", rid)
        elif fmt == "json":
            self._send_json(200, {"ok": True, "run": rec, "request_id": rid}, rid)
        else:
            self._send_raw(200, rec["report_md"].encode("utf-8"), "text/markdown; charset=utf-8", rid)
        return True

    if path == "/api/v1/patrol/latest/report":
        rec = self.server.repo.get_patrol_run(None)
        if not rec:
            self._send_json(404, {"ok": False, "code": "NO_PATROL_RUN_YET", "request_id": rid}, rid)
            return True
        fmt = qs.get("format", ["markdown"])[0].lower()
        if fmt == "html":
            self._send_raw(200, rec["report_html"].encode("utf-8"), "text/html; charset=utf-8", rid)
        elif fmt == "json":
            self._send_json(200, {"ok": True, "run": rec, "request_id": rid}, rid)
        else:
            self._send_raw(200, rec["report_md"].encode("utf-8"), "text/markdown; charset=utf-8", rid)
        return True

    if path == "/api/v1/patrol/scheduler":
        self._send_json(200, {"ok": True, "scheduler": self.server.patrol_scheduler.status_dict(), "request_id": rid}, rid)
        return True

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
        return True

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
            return True
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/reports/ops-digest":
        digest = generate_ops_digest_markdown(self.server)
        fmt = qs.get("format", ["json"])[0].lower()
        if fmt == "markdown":
            self._send_raw(200, digest["markdown"].encode("utf-8"), "text/markdown; charset=utf-8", rid)
        else:
            self._send_json(200, {"ok": True, **digest, "request_id": rid}, rid)
        return True

    if path == "/api/v1/reports/ops-digest/summary":
        digest = generate_ops_digest_markdown(self.server)
        summary = {k: v for k, v in digest.items() if k != "markdown"}
        self._send_json(200, {"ok": True, **summary, "request_id": rid}, rid)
        return True

    if path == "/api/v1/reports/archives":
        rtype = qs.get("report_type", [None])[0]
        q_kw = qs.get("q", [None])[0]
        limit = int(qs.get("limit", ["30"])[0])
        items = self.server.repo.list_report_archives(report_type=rtype, query=q_kw, limit=limit)
        self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
        return True

    m_arc = _RE_ARCHIVE_ID.match(path)
    if m_arc:
        rec = self.server.repo.get_report_archive(int(m_arc.group(1)))
        if not rec:
            self._send_json(404, {"ok": False, "code": "ARCHIVE_NOT_FOUND", "request_id": rid}, rid)
            return True
        self._send_json(200, {"ok": True, "archive": rec, "request_id": rid}, rid)
        return True

    if path == "/api/v1/reports/archives/scheduler":
        self._send_json(200, {"ok": True, "scheduler": self.server.archive_scheduler.status_dict(), "request_id": rid}, rid)
        return True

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
        return True

    if path == "/api/v1/reports/periodic":
        period = qs.get("period", ["weekly"])[0]
        fmt = qs.get("format", ["json"])[0].lower()
        try:
            rep = build_periodic_ops_report(self.server, period=period)
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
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
        return True

    if path == "/api/v1/reports/periodic/summary":
        period = qs.get("period", ["weekly"])[0]
        try:
            summary = build_periodic_ops_summary(self.server, period=period)
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        self._send_json(200, {"ok": True, **summary, "request_id": rid}, rid)
        return True

    return False


def handle_post(self, rid, path, qs, actor, raw_body) -> bool:
    if path == "/api/v1/patrol/run":
        if not self._require_role("operator", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        res = self.server.patrol_scheduler.run_once(
            trigger="manual_api",
            driver=body.get("driver"),
            simulate_mode=str(body.get("simulate_mode", "normal")),
        )
        self.server.auth.record_audit(actor, "patrol.run", f"run_id={res['id']}", "ok", res["status"])
        self._send_json(201, {"ok": True, "run": res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/patrol/scheduler":
        if not self._require_role("operator", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            st = self.server.patrol_scheduler.configure(
                enabled=body.get("enabled"),
                interval_sec=body.get("interval_sec"),
                default_driver=body.get("default_driver"),
            )
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(
            actor or "operator",
            "patrol.scheduler.configure",
            f"running={st['running']}",
            "ok",
            f"interval={st['interval_sec']}s,driver={st['default_driver']}",
        )
        self._send_json(200, {"ok": True, "scheduler": st, "request_id": rid}, rid)
        return True

    if path == "/api/v1/reports/ops-digest/export":
        if not self._require_role("admin", actor, rid):
            return True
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
        return True

    if path == "/api/v1/reports/archives":
        if not self._require_role("operator", actor, rid):
            return True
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
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "operator", "reports.archive.create", f"id={rec['id']}", "ok", rec["report_type"])
        self._send_json(201, {"ok": True, "archive": rec, "request_id": rid}, rid)
        return True

    if path == "/api/v1/reports/archives/scheduler":
        if not self._require_role("operator", actor, rid):
            return True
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
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "operator", "reports.archive_scheduler.configure", f"running={st['running']}", "ok", f"type={st['report_type']}")
        self._send_json(200, {"ok": True, "scheduler": st, "run_now_result": run_res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/reports/periodic/archive":
        if not self._require_role("operator", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            res = archive_periodic_ops_report(
                self.server,
                period=str(body.get("period", "weekly")),
                actor=actor or "operator",
            )
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "operator", "reports.periodic.archive", res["period_label"], "ok", f"id={res['archive']['id']}")
        self._send_json(201, {"ok": True, **res, "request_id": rid}, rid)
        return True

    return False


def handle_delete(self, rid, path, qs, actor) -> bool:
    m_arc_del = _RE_ARCHIVE_ID.match(path)
    if m_arc_del:
        aid = int(m_arc_del.group(1))
        removed = self.server.repo.delete_report_archive(aid)
        if not removed:
            self._send_json(404, {"ok": False, "code": "ARCHIVE_NOT_FOUND", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "admin", "reports.archive.delete", f"id={aid}", "ok", "deleted")
        self._send_json(200, {"ok": True, "deleted_id": aid, "request_id": rid}, rid)
        return True

    return False
