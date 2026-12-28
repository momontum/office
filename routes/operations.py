"""HTTP operations handlers. Called only after the central request guard."""
from __future__ import annotations

from oncall_alert_router import dispatch_oncall_routed_alert
from oncall_alert_router import resolve_oncall_alert_route
from runbook_auto_trigger import evaluate_runbook_auto_triggers
import json
from alert_ticket_service import TicketConflict
from .common import _RE_MNT_COMPLETE, _RE_NTF_CHANNEL_ID, _RE_ONCALL_SHIFT_ID, _RE_RB_TRIGGER_ID, _RE_RUNBOOK_ID, _RE_SHF_ACK, _RE_SILENCE_ID, _RE_TICKET_ACK


def handle_get(self, rid, path, qs, actor) -> bool:
    if path == "/api/v1/alerts/tickets":
        if "workbench" in qs:
            try:
                if qs["workbench"] != ["1"] or any(len(qs.get(k, [])) > 1 for k in ("status","limit","camera_id","q")):
                    raise ValueError("INVALID_TICKET_QUERY")
                raw_limit=qs.get("limit",["50"])[0]
                raw_id=qs.get("camera_id",[None])[0]
                if len(raw_limit)>3 or not raw_limit.isascii() or not raw_limit.isdecimal() or (raw_id is not None and (len(raw_id)>19 or not raw_id.isascii() or not raw_id.isdecimal())):
                    raise ValueError("INVALID_TICKET_QUERY")
                result=self.server.repo.query_ticket_workbench(status=qs.get("status",[None])[0],
                    limit=int(raw_limit), camera_id=int(raw_id) if raw_id else None,q=qs.get("q",[None])[0])
            except ValueError:
                self._send_json(400, {"ok":False,"code":"INVALID_TICKET_QUERY","request_id":rid},rid)
                return True
            if result is None:
                self._send_json(404, {"ok":False,"code":"CAMERA_NOT_FOUND","request_id":rid},rid)
                return True
            self._send_json(200, {"ok":True,**result,"request_id":rid},rid)
            return True
        status_f = qs.get("status", [None])[0]
        try:
            limit = int(qs.get("limit", ["50"])[0])
        except ValueError:
            self._send_json(400, {"ok":False,"code":"INVALID_TICKET_QUERY","request_id":rid},rid)
            return True
        items = self.server.repo.list_alert_tickets(status=status_f, limit=limit)
        self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
        return True

    if path == "/api/v1/alerts/silences":
        include_exp = qs.get("include_expired", ["0"])[0].lower() in ("1", "true")
        items = self.server.repo.list_alert_silences(include_expired=include_exp)
        self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
        return True

    if path == "/api/v1/runbooks/executions":
        limit = int(qs.get("limit", ["20"])[0])
        items = self.server.repo.list_runbook_executions(limit=limit)
        self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
        return True

    m_rb = _RE_RUNBOOK_ID.match(path)
    if m_rb:
        rec = self.server.repo.get_runbook_execution(int(m_rb.group(1)))
        if not rec:
            self._send_json(404, {"ok": False, "code": "RUNBOOK_EXECUTION_NOT_FOUND", "request_id": rid}, rid)
            return True
        self._send_json(200, {"ok": True, "execution": rec, "request_id": rid}, rid)
        return True

    if path == "/api/v1/notifications/channels":
        items = self.server.notifier.list_channels()
        self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
        return True

    if path == "/api/v1/notifications/outbox":
        status_f = qs.get("status", [None])[0]
        limit = int(qs.get("limit", ["50"])[0])
        items = self.server.notifier.list_outbox(status=status_f, limit=limit)
        self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
        return True

    if path == "/api/v1/notifications/bridge":
        self._send_json(200, {"ok": True, "bridge": self.server.alert_bridge.status_dict(), "request_id": rid}, rid)
        return True

    if path == "/api/v1/maintenance/windows":
        status_f = qs.get("status", [None])[0]
        limit = int(qs.get("limit", ["50"])[0])
        items = self.server.repo.list_maintenance_windows(status=status_f, limit=limit)
        self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
        return True

    if path == "/api/v1/handovers":
        limit = int(qs.get("limit", ["30"])[0])
        items = self.server.repo.list_shift_handovers(limit=limit)
        self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
        return True

    if path == "/api/v1/alerts/escalation/rules":
        items = self.server.repo.list_escalation_rules()
        self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
        return True

    if path == "/api/v1/alerts/escalation/logs":
        limit = int(qs.get("limit", ["50"])[0])
        items = self.server.repo.list_escalation_logs(limit=limit)
        self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
        return True

    if path == "/api/v1/alerts/escalation/scheduler":
        self._send_json(200, {"ok": True, "scheduler": self.server.escalation_scheduler.status_dict(), "request_id": rid}, rid)
        return True

    if path == "/api/v1/oncall/shifts":
        h_raw = qs.get("hour", [None])[0]
        at_h = int(h_raw) if h_raw is not None else None
        res = self.server.repo.list_oncall_shifts(at_hour=at_h)
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/oncall/route-preview":
        h_raw = qs.get("hour", [None])[0]
        sev = qs.get("severity", ["warning"])[0]
        at_h = int(h_raw) if h_raw is not None else None
        # 注意: resolve_oncall_alert_route 内部调用 notifier.list_channels() 会获取 repo._lock，故不外层持锁
        route = resolve_oncall_alert_route(self.server.repo._conn, self.server.notifier, at_hour=at_h, severity=sev)
        self._send_json(200, {"ok": True, **route, "request_id": rid}, rid)
        return True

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
        return True

    if path == "/api/v1/runbooks/auto-triggers":
        items = self.server.repo.list_runbook_auto_triggers()
        self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
        return True

    return False


def handle_post(self, rid, path, qs, actor, raw_body) -> bool:
    if path == "/api/v1/webhooks/alertmanager":
        if self.server.webhook_secret:
            supplied_sec = self.headers.get("X-Alertmanager-Secret", "")
            if supplied_sec != self.server.webhook_secret:
                self._send_json(401, {"ok": False, "code": "INVALID_WEBHOOK_SECRET", "request_id": rid}, rid)
                return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            res = self.server.repo.ingest_alertmanager_webhook(body)
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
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
        return True

    m_ack = _RE_TICKET_ACK.match(path)
    if m_ack:
        if not self._require_role("operator", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            action = str(body.get("action", "ack"))
            note = str(body.get("note", ""))
            token = body.get("expected_token")
            if "expected_token" in body and (not isinstance(token, str) or len(note)>500):
                raise ValueError("INVALID_TICKET_VERSION_OR_NOTE")
            updated = self.server.repo.transition_alert_ticket(int(m_ack.group(1)), action=action, actor=actor, note=note, expected_token=token)
        except TicketConflict as exc:
            self._send_json(409, {"ok":False,"code":str(exc),"request_id":rid},rid)
            return True
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        if not updated:
            self._send_json(404, {"ok": False, "code": "TICKET_NOT_FOUND", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor, f"alerts.ticket.{action}", f"id={updated['id']}", "ok", note[:60])
        self._send_json(200, {"ok": True, "ticket": updated, "request_id": rid}, rid)
        return True

    if path == "/api/v1/alerts/silences":
        if not self._require_role("operator", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            sil = self.server.repo.create_alert_silence(body, actor=actor)
            self.server.auth.record_audit(actor, "alerts.silence.create", f"id={sil['id']}", "ok", sil["reason"][:60])
            self._send_json(201, {"ok": True, "silence": sil, "request_id": rid}, rid)
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
        return True

    if path == "/api/v1/runbooks/execute":
        if not self._require_role("operator", actor, rid):
            return True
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
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor, "runbook.execute", rec["target_ref"], "ok", rec["verdict"])
        self._send_json(201, {"ok": True, "execution": rec, "request_id": rid}, rid)
        return True

    if path == "/api/v1/notifications/channels":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            ch = self.server.notifier.upsert_channel(body)
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "admin", "notifications.channel.upsert", ch["name"], "ok", ch["channel_type"])
        self._send_json(201, {"ok": True, "item": ch, "request_id": rid}, rid)
        return True

    if path == "/api/v1/notifications/test":
        if not self._require_role("operator", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        if body.get("retry_pending"):
            res = self.server.notifier.retry_pending(max_attempts=int(body.get("max_attempts", 3)))
            self.server.auth.record_audit(actor or "operator", "notifications.outbox.retry", f"processed={res['processed']}", "ok", f"recovered={res['recovered']}")
            self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
            return True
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
        return True

    if path == "/api/v1/notifications/bridge":
        if not self._require_role("operator", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            st = self.server.alert_bridge.configure(
                enabled=body.get("enabled"),
                min_severity=body.get("min_severity"),
            )
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(
            actor or "operator",
            "notifications.bridge.configure",
            f"enabled={st['enabled']}",
            "ok",
            f"min_severity={st['min_severity']}",
        )
        self._send_json(200, {"ok": True, "bridge": st, "request_id": rid}, rid)
        return True

    if path == "/api/v1/maintenance/windows":
        if not self._require_role("operator", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            win = self.server.repo.create_maintenance_window(body, actor=actor or "operator")
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "operator", "maintenance.window.create", win["cabinet"], "ok", win["title"][:60])
        self._send_json(201, {"ok": True, "window": win, "request_id": rid}, rid)
        return True

    m_mnt = _RE_MNT_COMPLETE.match(path)
    if m_mnt:
        if not self._require_role("operator", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            note = str(body.get("note", ""))
            revoke = bool(body.get("revoke_silence", True))
            updated = self.server.repo.complete_maintenance_window(int(m_mnt.group(1)), actor=actor or "operator", note=note, revoke_silence=revoke)
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        if not updated:
            self._send_json(404, {"ok": False, "code": "MAINTENANCE_WINDOW_NOT_FOUND", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "operator", "maintenance.window.complete", f"id={updated['id']}", "ok", f"silence_revoked={updated['silence_revoked']}")
        self._send_json(200, {"ok": True, "window": updated, "request_id": rid}, rid)
        return True

    if path == "/api/v1/handovers":
        if not self._require_role("operator", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            rec = self.server.repo.create_shift_handover(body, outgoing_actor=actor or "operator")
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "operator", "handover.create", f"id={rec['id']}", "ok", rec["shift_name"])
        self._send_json(201, {"ok": True, "handover": rec, "request_id": rid}, rid)
        return True

    m_shf = _RE_SHF_ACK.match(path)
    if m_shf:
        if not self._require_role("operator", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            note = str(body.get("note", ""))
            rec = self.server.repo.acknowledge_shift_handover(int(m_shf.group(1)), actor=actor or "operator", note=note)
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        if not rec:
            self._send_json(404, {"ok": False, "code": "HANDOVER_NOT_FOUND", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "operator", "handover.ack", f"id={rec['id']}", "ok", note[:60])
        self._send_json(200, {"ok": True, "handover": rec, "request_id": rid}, rid)
        return True

    if path == "/api/v1/alerts/escalation/rules":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            rule = self.server.repo.upsert_escalation_rule(body, actor=actor or "admin")
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "admin", "alerts.escalation_rule.upsert", rule["severity"], "ok", f"timeout={rule['timeout_minutes']}m")
        self._send_json(201, {"ok": True, "rule": rule, "request_id": rid}, rid)
        return True

    if path == "/api/v1/alerts/escalation/evaluate":
        if not self._require_role("operator", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            dry_run = bool(body.get("dry_run", False))
            now_ep = float(body["now_epoch"]) if body.get("now_epoch") is not None else None
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        res = self.server.repo.evaluate_alert_escalations(
            dry_run=dry_run,
            actor=actor or "operator",
            alert_hub=self.server.alert_hub,
            now_epoch=now_ep,
        )
        if not dry_run and res.get("escalated_count", 0) > 0:
            self.server.auth.record_audit(actor or "operator", "alerts.escalation.evaluate", f"escalated={res['escalated_count']}", "ok", "")
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/alerts/escalation/scheduler":
        if not self._require_role("operator", actor, rid):
            return True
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
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "operator", "alerts.escalation_scheduler.configure", f"running={st['running']}", "ok", f"interval={st['interval_sec']}s")
        self._send_json(200, {"ok": True, "scheduler": st, "run_now_result": run_res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/oncall/shifts":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            shift = self.server.repo.upsert_oncall_shift(body, actor=actor or "admin")
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "admin", "oncall.shift.upsert", shift["shift_name"], "ok", f"{shift['oncall_actor']}->{shift['channel_name']}")
        self._send_json(201, {"ok": True, "shift": shift, "request_id": rid}, rid)
        return True

    if path == "/api/v1/oncall/dispatch":
        if not self._require_role("operator", actor, rid):
            return True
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
            return True
        res = dispatch_oncall_routed_alert(self.server.repo._conn, self.server.notifier, ev, at_hour=at_h, dry_run=dry_run)
        if not dry_run:
            self.server.auth.record_audit(actor or "operator", "oncall.dispatch", res["route"]["oncall_actor"], "ok", f"ch={res['dispatched_channels']}")
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/runbooks/auto-triggers":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            rule = self.server.repo.upsert_runbook_auto_trigger(body, actor=actor or "admin")
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "admin", "runbooks.auto_trigger.upsert", rule["rule_name"], "ok", rule["alertname_pattern"])
        self._send_json(201, {"ok": True, "rule": rule, "request_id": rid}, rid)
        return True

    if path == "/api/v1/runbooks/auto-triggers/evaluate":
        if not self._require_role("operator", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            dry_run = bool(body.get("dry_run", False))
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        res = evaluate_runbook_auto_triggers(
            repo=self.server.repo,
            runbook_engine=self.server.runbook_engine,
            dry_run=dry_run,
            actor=actor or "operator",
        )
        if not dry_run and res.get("triggered_count", 0) > 0:
            self.server.auth.record_audit(actor or "operator", "runbooks.auto_trigger.evaluate", f"triggered={res['triggered_count']}", "ok", "")
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    return False


def handle_delete(self, rid, path, qs, actor) -> bool:
    m_sil = _RE_SILENCE_ID.match(path)
    if m_sil:
        sid_num = int(m_sil.group(1))
        removed = self.server.repo.delete_alert_silence(sid_num)
        if not removed:
            self._send_json(404, {"ok": False, "code": "SILENCE_NOT_FOUND", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor, "alerts.silence.delete", f"id={sid_num}", "ok", "revoked")
        self._send_json(200, {"ok": True, "deleted_id": sid_num, "request_id": rid}, rid)
        return True

    m_ntf = _RE_NTF_CHANNEL_ID.match(path)
    if m_ntf:
        nid = int(m_ntf.group(1))
        removed = self.server.notifier.delete_channel(nid)
        if not removed:
            self._send_json(404, {"ok": False, "code": "NOTIFICATION_CHANNEL_NOT_FOUND", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "admin", "notifications.channel.delete", f"id={nid}", "ok", "deleted")
        self._send_json(200, {"ok": True, "deleted_id": nid, "request_id": rid}, rid)
        return True

    m_onc = _RE_ONCALL_SHIFT_ID.match(path)
    if m_onc:
        sid = int(m_onc.group(1))
        removed = self.server.repo.delete_oncall_shift(sid)
        if not removed:
            self._send_json(404, {"ok": False, "code": "ONCALL_SHIFT_NOT_FOUND", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "admin", "oncall.shift.delete", f"id={sid}", "ok", "deleted")
        self._send_json(200, {"ok": True, "deleted_id": sid, "request_id": rid}, rid)
        return True

    m_rbt = _RE_RB_TRIGGER_ID.match(path)
    if m_rbt:
        rid_num = int(m_rbt.group(1))
        removed = self.server.repo.delete_runbook_auto_trigger(rid_num)
        if not removed:
            self._send_json(404, {"ok": False, "code": "AUTO_TRIGGER_NOT_FOUND", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "admin", "runbooks.auto_trigger.delete", f"id={rid_num}", "ok", "deleted")
        self._send_json(200, {"ok": True, "deleted_id": rid_num, "request_id": rid}, rid)
        return True

    return False
