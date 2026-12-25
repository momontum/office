"""HTTP telemetry handlers. Called only after the central request guard."""
from __future__ import annotations

from alertmanager_rules_v4 import build_alertmanager_rules_v4
from grafana_dashboard_v4 import build_grafana_dashboard_v4
from ir_camera_adapter import CaptureRequest, validate_capture_request
from ir_observability import generate_alertmanager_rules_yaml
from ir_observability import generate_grafana_dashboard_json
from ir_observability import render_prometheus_metrics
from observability_stack_bundle import build_observability_stack_zip
from reporting_export_service import export_ir_hotspots_csv
from security_headers import build_security_headers
import json
import time
from .common import _RE_IR_HISTORY, _RE_IR_THRESHOLD_ID


def handle_get(self, rid, path, qs, actor) -> bool:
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
        return True

    if path == "/api/v1/ir/hotspots":
        limit = int(qs.get("limit", ["5"])[0])
        rows = self.server.repo.query_top_hotspots(limit=limit)
        self._send_json(200, {"ok": True, "total": len(rows), "items": rows, "request_id": rid}, rid)
        return True

    if path == "/api/v1/ir/hotspots/alerts":
        rows = self.server.repo.query_top_hotspots(limit=20, alerts_only=True)
        self._send_json(200, {"ok": True, "total": len(rows), "items": rows, "request_id": rid}, rid)
        return True

    m_hist = _RE_IR_HISTORY.match(path)
    if m_hist:
        limit = int(qs.get("limit", ["30"])[0])
        hist = self.server.repo.get_camera_ir_history(int(m_hist.group(1)), limit=limit)
        if not hist:
            self._send_json(404, {"ok": False, "code": "CAMERA_NOT_FOUND", "request_id": rid}, rid)
            return True
        self._send_json(200, {"ok": True, **hist, "request_id": rid}, rid)
        return True

    if path == "/api/v1/ir/thresholds":
        rows = self.server.repo.list_ir_thresholds()
        self._send_json(200, {"ok": True, "total": len(rows), "items": rows, "request_id": rid}, rid)
        return True

    if path == "/api/v1/ir/alertmanager-rules":
        self._send_raw(200, generate_alertmanager_rules_yaml().encode("utf-8"), "application/x-yaml; charset=utf-8", rid)
        return True

    if path == "/api/v1/ir/grafana-dashboard":
        uid = qs.get("datasource_uid", ["prometheus-ops"])[0]
        self._send_json(200, generate_grafana_dashboard_json(datasource_uid=uid), rid)
        return True

    if path == "/api/v1/ir/capture-diagnostics":
        active_probe = qs.get("active_probe", ["0"])[0].lower() in ("1", "true", "yes")
        diag = self.server.repo.diagnose_ir_capture(active_probe=active_probe)
        self._send_json(200, {"ok": True, **diag, "request_id": rid}, rid)
        return True

    if path == "/api/v1/events/recent":
        limit = int(qs.get("limit", ["20"])[0])
        after_id = int(qs.get("after_id", ["0"])[0])
        items = self.server.alert_hub.recent(limit=limit, after_id=after_id)
        self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
        return True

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
                    return True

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
        return True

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
        return True

    if path == "/api/v1/ir/trends":
        delta = float(qs.get("rapid_rise_delta_c", ["5.0"])[0])
        res = self.server.repo.analyze_ir_trends(rapid_rise_delta_c=delta)
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/ir/trends/anomalies":
        delta = float(qs.get("rapid_rise_delta_c", ["5.0"])[0])
        res = self.server.repo.analyze_ir_trends(rapid_rise_delta_c=delta)
        self._send_json(
            200,
            {"ok": True, "total": res["anomaly_count"], "items": res["anomalies"], "analyzed_at": res["analyzed_at"], "request_id": rid},
            rid,
        )
        return True

    if path == "/api/v1/ir/profiles":
        res = self.server.repo.list_thermal_profiles()
        self._send_json(200, {"ok": True, **res, "request_id": rid}, rid)
        return True

    if path == "/api/v1/ir/profiles/cabinet-overrides":
        items = self.server.repo.list_cabinet_overrides()
        self._send_json(200, {"ok": True, "total": len(items), "items": items, "request_id": rid}, rid)
        return True

    if path == "/api/v1/observability/grafana/dashboard-v4":
        uid = qs.get("datasource_uid", ["prometheus-ops"])[0]
        dash = build_grafana_dashboard_v4(datasource_uid=uid)
        self._send_json(200, {"ok": True, "dashboard": dash, "request_id": rid}, rid)
        return True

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
        return True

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
        return True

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
        return True

    return False


def handle_post(self, rid, path, qs, actor, raw_body) -> bool:
    if path == "/api/v1/ir/samples":
        if not self._require_role("operator", actor, rid):
            return True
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
        return True

    if path == "/api/v1/ir/capture/run":
        if not self._require_role("operator", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            if not isinstance(body, dict):
                raise ValueError()
        except (ValueError, UnicodeError):
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        try:
            cam_id = body.get("camera_id", 1)
            if type(cam_id) is not int or cam_id < 1:
                raise ValueError("INVALID_CAMERA_ID")
            cam = self.server.repo.get_camera(cam_id)
            if not cam:
                self._send_json(404, {"ok": False, "code": "CAMERA_NOT_FOUND", "request_id": rid}, rid)
                return True
            strings = ("driver", "username", "password", "simulate_mode", "auth_mode", "rtsp_profile")
            if any(key in body and not isinstance(body[key], str) for key in strings):
                raise ValueError("INVALID_CAPTURE_PARAMETERS")
            cap_req = CaptureRequest(
                camera_id=cam["id"],
                camera_name=cam["camera_name"],
                cabinet=cam["cabinet"],
                channel_no=cam["channel_no"],
                ip_address=cam["ip_address"],
                driver=body.get("driver", "simulated"),
                username=body.get("username", ""),
                password=body.get("password", ""),
                rtsp_port=body.get("rtsp_port", 554),
                http_port=body.get("http_port", 80),
                timeout_sec=body.get("timeout_sec", 3.0),
                simulate_mode=body.get("simulate_mode", "normal"),
                simulate_temp_c=body.get("simulate_temp_c"),
                auth_mode=body.get("auth_mode", "digest"),
                rtsp_profile=body.get("rtsp_profile", "hikvision"),
                rtsp_stream=body.get("rtsp_stream", 0),
                max_retries=body.get("max_retries", 0),
                retry_delay_sec=body.get("retry_delay_sec", 0.25),
                thermal_channel=body.get("thermal_channel", 2),
            )
            validate_capture_request(cap_req)
        except (ValueError, TypeError, OverflowError):
            self._send_json(422, {"ok": False, "code": "INVALID_CAPTURE_PARAMETERS", "request_id": rid}, rid)
            return True
        cap_res = self.server.capture_manager.capture(cap_req)
        recorded_sample = None
        sample_error = None
        if cap_res.ok and cap_res.max_temp_c is not None:
            # A valid JPEG can accompany a temperature beyond the ledger's
            # accepted range. Keep capture success distinct from sample persistence.
            try:
                recorded_sample = self.server.repo.record_ir_sample({
                    "camera_name": cam["camera_name"],
                    "cabinet": cam["cabinet"],
                    "max_temp_c": cap_res.max_temp_c,
                })
            except ValueError:
                sample_error = "SAMPLE_REJECTED"
            if recorded_sample is not None and recorded_sample.get("is_alert") == 1:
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
        self.server.auth.record_audit(actor, "ir.capture.run", f"cam_id={cam_id}", "ok" if cap_res.ok else "failed", str(cap_res.error_code or sample_error or "captured"))
        self._send_json(
            200,
            {
                "ok": cap_res.ok,
                "capture": cap_res.to_dict(),
                "recorded_sample": recorded_sample,
                "sample_error": sample_error,
                "breaker": self.server.capture_manager.breaker_status(cam_id),
                "request_id": rid,
            },
            rid,
        )
        return True

    if path == "/api/v1/ir/profiles/apply":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            pkey = str(body.get("profile_key", "")).strip()
            ov = float(body["override_threshold_c"]) if body.get("override_threshold_c") is not None else None
            applied = self.server.repo.apply_thermal_profile(profile_key=pkey, actor=actor or "admin", override_threshold_c=ov)
        except KeyError as exc:
            self._send_json(404, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "admin", "ir.profile.apply", applied["profile_key"], "ok", f"threshold={applied['applied_threshold_c']}")
        self._send_json(200, {"ok": True, **applied, "request_id": rid}, rid)
        return True

    if path == "/api/v1/ir/profiles/cabinet-overrides":
        if not self._require_role("admin", actor, rid):
            return True
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            if body.get("remove"):
                cab = str(body.get("cabinet", "")).strip()
                removed = self.server.repo.remove_cabinet_override(cabinet=cab)
                if not removed:
                    self._send_json(404, {"ok": False, "code": "OVERRIDE_NOT_FOUND", "request_id": rid}, rid)
                    return True
                self.server.auth.record_audit(actor or "admin", "ir.override.remove", cab, "ok", "removed")
                self._send_json(200, {"ok": True, "removed": True, "cabinet": cab, "request_id": rid}, rid)
                return True
            ov = self.server.repo.set_cabinet_override(
                cabinet=str(body.get("cabinet", "")),
                threshold_c=float(body.get("threshold_c", 75.0)),
                reason=str(body.get("reason", "")),
                actor=actor or "admin",
            )
        except ValueError as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        except Exception:
            self._send_json(400, {"ok": False, "code": "INVALID_JSON", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor or "admin", "ir.override.set", ov["cabinet"], "ok", f"threshold={ov['threshold_c']}")
        self._send_json(201, {"ok": True, "override": ov, "request_id": rid}, rid)
        return True

    return False


def handle_put(self, rid, path, qs, actor, body) -> bool:
    m_th = _RE_IR_THRESHOLD_ID.match(path)
    if m_th:
        tid = int(m_th.group(1))
        try:
            new_val = float(body["threshold_c"])
            updated = self.server.repo.update_ir_threshold(tid, new_val)
        except (KeyError, TypeError, ValueError) as exc:
            self._send_json(422, {"ok": False, "code": str(exc), "request_id": rid}, rid)
            return True
        if not updated:
            self._send_json(404, {"ok": False, "code": "THRESHOLD_NOT_FOUND", "request_id": rid}, rid)
            return True
        self.server.auth.record_audit(actor, "ir.threshold.update", f"id={tid}", "ok", f"threshold_c={new_val}")
        self._send_json(200, {"ok": True, "item": updated, "request_id": rid}, rid)
        return True

    return False
