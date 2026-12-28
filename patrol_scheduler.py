"""P256: 定时巡检调度器与自动化巡检日报生成器（Markdown / HTML + SQLite 历史落库）"""
from __future__ import annotations

import html
import json
import sqlite3
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from ir_camera_adapter import CameraCaptureManager, CaptureRequest


def _render_markdown_report(run_data: Dict[str, Any]) -> str:
    s = run_data["summary"]
    lines = [
        f"# 运维定时巡检日报 (Run #{run_data.get('id', '-')})",
        "",
        f"- 巡检时间（UTC）：`{run_data['finished_at']}`",
        f"- 触发方式：`{run_data['trigger']}` | 耗时：`{run_data['elapsed_ms']} ms`",
        f"- 摄像头台账：总数 **{s['total_cameras']}** / 在线 **{s['online_cameras']}** / 离线 **{s['offline_cameras']}**",
        f"- 本轮抓图采集：成功 **{s['capture_ok']}** / 失败 **{s['capture_failed']}**",
        f"- 红外越限点位：**{s['ir_alert_count']}** | 活跃告警工单：**{s['open_tickets']}**",
        "",
        "## 一、红外测温 Top-5 热点",
        "",
        "| 汇集屏柜 | 摄像头名称 | 最高温 (°C) | 阈值 (°C) | 状态 |",
        "| :--- | :--- | ---: | ---: | :---: |",
    ]
    for h in run_data.get("top_hotspots", []):
        st = "越限告警" if h.get("is_alert") == 1 else "正常"
        lines.append(
            f"| {h.get('cabinet', '')} | {h.get('camera_name', '')} | {float(h.get('max_temp_c', 0)):.1f} | {float(h.get('threshold_c', 75)):.1f} | {st} |"
        )
    if not run_data.get("top_hotspots"):
        lines.append("| - | 暂无测温记录 | - | - | - |")

    lines.extend(["", "## 二、异常项与知识库排障建议", ""])
    findings = run_data.get("findings", [])
    if findings:
        for f in findings:
            lines.append(
                f"- **[{f.get('severity', 'info').upper()}] `{f.get('code', '')}`** {f.get('cabinet', '')} / {f.get('camera_name', '')}：{f.get('detail', '')} → *建议：{f.get('action', '')}*"
            )
    else:
        lines.append("- 本轮巡检未发现异常项。")

    kbs = run_data.get("recommended_kb", [])
    if kbs:
        lines.extend(["", "### 关联运维知识库条目", ""])
        for kb in kbs:
            lines.append(f"- **#{kb.get('id')} {kb.get('symptom', '')}**：{kb.get('solution', '')}")

    return "\n".join(lines) + "\n"


def _render_html_report(run_data: Dict[str, Any]) -> str:
    esc = html.escape
    s = run_data["summary"]
    hotspot_rows = []
    for h in run_data.get("top_hotspots", []):
        is_alert = h.get("is_alert") == 1
        badge = '<span style="color:#c62828;font-weight:bold;">越限告警</span>' if is_alert else '<span style="color:#2e7d32;">正常</span>'
        hotspot_rows.append(
            f"<tr><td>{esc(str(h.get('cabinet', '')))}</td>"
            f"<td>{esc(str(h.get('camera_name', '')))}</td>"
            f"<td style='text-align:right;'>{float(h.get('max_temp_c', 0)):.1f}</td>"
            f"<td style='text-align:right;'>{float(h.get('threshold_c', 75)):.1f}</td>"
            f"<td style='text-align:center;'>{badge}</td></tr>"
        )
    if not hotspot_rows:
        hotspot_rows.append("<tr><td colspan='5'>暂无测温记录</td></tr>")

    finding_items = []
    for f in run_data.get("findings", []):
        finding_items.append(
            f"<li><strong>[{esc(str(f.get('severity', '')).upper())}] {esc(str(f.get('code', '')))}</strong> "
            f"{esc(str(f.get('cabinet', '')))} / {esc(str(f.get('camera_name', '')))}: "
            f"{esc(str(f.get('detail', '')))} <em>({esc(str(f.get('action', '')))})</em></li>"
        )
    findings_html = f"<ul>{''.join(finding_items)}</ul>" if finding_items else "<p>本轮巡检未发现异常项。</p>"

    return (
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
        f"<title>运维定时巡检日报 #{esc(str(run_data.get('id', '-')))}</title>"
        "<style>body{font-family:system-ui,-apple-system,sans-serif;max-width:960px;margin:24px auto;padding:0 16px;color:#222;}"
        "table{border-collapse:collapse;width:100%;margin:12px 0;}th,td{border:1px solid #ddd;padding:8px;}"
        "th{background:#f5f7fa;text-align:left;}.kpi{display:flex;gap:12px;flex-wrap:wrap;margin:12px 0;}"
        ".card{background:#f6f8fa;border-radius:8px;padding:10px 14px;min-width:140px;}</style></head><body>"
        f"<h1>运维定时巡检日报 (Run #{esc(str(run_data.get('id', '-')))})</h1>"
        f"<p>巡检时间(UTC): <code>{esc(str(run_data['finished_at']))}</code> | 触发: <code>{esc(str(run_data['trigger']))}</code> | 耗时: {run_data['elapsed_ms']} ms</p>"
        "<div class='kpi'>"
        f"<div class='card'><div>台账在线/总数</div><strong>{s['online_cameras']} / {s['total_cameras']}</strong></div>"
        f"<div class='card'><div>抓图成功/失败</div><strong>{s['capture_ok']} / {s['capture_failed']}</strong></div>"
        f"<div class='card'><div>红外越限点位</div><strong>{s['ir_alert_count']}</strong></div>"
        f"<div class='card'><div>待处置工单</div><strong>{s['open_tickets']}</strong></div>"
        "</div>"
        "<h2>一、红外测温 Top-5 热点</h2>"
        "<table><thead><tr><th>汇集屏柜</th><th>摄像头名称</th><th>最高温(°C)</th><th>阈值(°C)</th><th>状态</th></tr></thead>"
        f"<tbody>{''.join(hotspot_rows)}</tbody></table>"
        "<h2>二、异常诊断与处置建议</h2>"
        f"{findings_html}"
        "</body></html>"
    )


def save_patrol_run(conn: sqlite3.Connection, run_data: Dict[str, Any]) -> Dict[str, Any]:
    report_md = _render_markdown_report(run_data)
    report_html = _render_html_report(run_data)
    cur = conn.execute(
        "INSERT INTO patrol_runs(trigger, status, total_cameras, online_cameras, capture_ok, capture_failed, "
        "ir_alert_count, open_tickets, elapsed_ms, summary_json, report_md, report_html, finished_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            run_data["trigger"],
            run_data["status"],
            run_data["summary"]["total_cameras"],
            run_data["summary"]["online_cameras"],
            run_data["summary"]["capture_ok"],
            run_data["summary"]["capture_failed"],
            run_data["summary"]["ir_alert_count"],
            run_data["summary"]["open_tickets"],
            run_data["elapsed_ms"],
            json.dumps(run_data, ensure_ascii=False),
            report_md,
            report_html,
            run_data["finished_at"],
        ),
    )
    conn.commit()
    run_id = int(cur.lastrowid)
    run_data["id"] = run_id
    # 回填带真实 run_id 的报告文本
    report_md = _render_markdown_report(run_data)
    report_html = _render_html_report(run_data)
    conn.execute("UPDATE patrol_runs SET report_md=?, report_html=? WHERE id=?", (report_md, report_html, run_id))
    conn.commit()
    return {
        "id": run_id,
        "trigger": run_data["trigger"],
        "status": run_data["status"],
        "summary": run_data["summary"],
        "elapsed_ms": run_data["elapsed_ms"],
        "finished_at": run_data["finished_at"],
        "report_md": report_md,
        "report_html": report_html,
    }


def list_patrol_runs(conn: sqlite3.Connection, limit: int = 20) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 100))
    rows = conn.execute(
        "SELECT id, trigger, status, total_cameras, online_cameras, capture_ok, capture_failed, "
        "ir_alert_count, open_tickets, elapsed_ms, finished_at "
        "FROM patrol_runs ORDER BY id DESC LIMIT ?",
        (safe_limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_patrol_run_detail(conn: sqlite3.Connection, run_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    if run_id is None:
        row = conn.execute("SELECT * FROM patrol_runs ORDER BY id DESC LIMIT 1").fetchone()
    else:
        row = conn.execute("SELECT * FROM patrol_runs WHERE id = ?", (run_id,)).fetchone()
    if not row:
        return None
    item = dict(row)
    try:
        item["detail"] = json.loads(item.pop("summary_json", "{}") or "{}")
    except Exception:
        item["detail"] = {}
    return item


class PatrolScheduler:
    """后台定时巡检调度器（支持单次手动触发与周期守护线程）。"""

    def __init__(
        self,
        *,
        repo: Any,
        capture_manager: CameraCaptureManager,
        alert_hub: Any,
        default_driver: str = "simulated",
    ) -> None:
        self.repo = repo
        self.capture_manager = capture_manager
        self.alert_hub = alert_hub
        self.default_driver = default_driver
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.interval_sec: float = 300.0
        self.running: bool = False
        self.last_run_at: Optional[str] = None
        self.total_runs: int = 0

    def run_once(
        self,
        *,
        trigger: str = "manual",
        driver: Optional[str] = None,
        simulate_mode: str = "normal",
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        use_driver = driver or self.default_driver
        cameras = self.repo.query_cameras()
        online_cams = [c for c in cameras if c.get("status") == "online"]
        offline_cams = [c for c in cameras if c.get("status") != "online"]

        cap_ok = 0
        cap_fail = 0
        capture_results: List[Dict[str, Any]] = []
        for cam in online_cams:
            req = CaptureRequest(
                camera_id=cam["id"],
                camera_name=cam["camera_name"],
                cabinet=cam["cabinet"],
                channel_no=cam["channel_no"],
                ip_address=cam["ip_address"],
                driver=use_driver,
                simulate_mode=simulate_mode,
            )
            res = self.capture_manager.capture(req)
            capture_results.append(res.to_dict())
            if res.ok:
                cap_ok += 1
                if res.max_temp_c is not None:
                    sample = self.repo.record_ir_sample({
                        "camera_name": cam["camera_name"],
                        "cabinet": cam["cabinet"],
                        "max_temp_c": res.max_temp_c,
                    })
                    if sample.get("is_alert") == 1 and self.alert_hub:
                        self.alert_hub.publish(
                            event_type="ir_overtemp_alert",
                            severity="warning",
                            source=f"{cam['cabinet']}/{cam['camera_name']}",
                            message=f"定时巡检发现超温 {res.max_temp_c}°C (阈值 {sample['threshold_c']}°C)",
                            payload=sample,
                        )
            else:
                cap_fail += 1
                if self.alert_hub:
                    self.alert_hub.publish(
                        event_type="capture_failed",
                        severity="warning",
                        source=f"{cam['cabinet']}/{cam['camera_name']}",
                        message=f"定时巡检抓图失败 [{res.error_code}]: {res.error_detail}",
                        payload=res.to_dict(),
                    )

        diag = self.repo.diagnose_ir_capture(active_probe=False)
        top_hotspots = self.repo.query_top_hotspots(limit=5)
        ir_alerts = self.repo.query_top_hotspots(limit=20, alerts_only=True)
        open_tickets = len(self.repo.list_alert_tickets(status="firing")) + len(self.repo.list_alert_tickets(status="acked"))

        status = "healthy" if (len(offline_cams) == 0 and cap_fail == 0 and len(ir_alerts) == 0) else "attention_needed"
        finished_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        run_payload = {
            "trigger": trigger,
            "status": status,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
            "finished_at": finished_at,
            "summary": {
                "total_cameras": len(cameras),
                "online_cameras": len(online_cams),
                "offline_cameras": len(offline_cams),
                "capture_ok": cap_ok,
                "capture_failed": cap_fail,
                "ir_alert_count": len(ir_alerts),
                "open_tickets": open_tickets,
            },
            "top_hotspots": top_hotspots,
            "findings": diag.get("findings", []),
            "recommended_kb": diag.get("recommended_kb", []),
            "captures": capture_results,
        }

        saved = self.repo.save_patrol_run(run_payload)
        with self._lock:
            self.last_run_at = finished_at
            self.total_runs += 1
        return saved

    def start(self, interval_sec: float = 300.0) -> None:
        with self._lock:
            if self.running:
                return
            self.interval_sec = max(1.0, float(interval_sec))
            self._stop_event.clear()
            self.running = True
            self._thread = threading.Thread(target=self._loop, name="ops-patrol-scheduler", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self.running = False
            self._stop_event.set()
            t = self._thread
            self._thread = None
        if t and t.is_alive():
            t.join(timeout=2.0)

    def _loop(self) -> None:
        while not self._stop_event.wait(self.interval_sec):
            try:
                self.run_once(trigger="scheduled")
            except Exception:
                pass

    def configure(
        self,
        *,
        enabled: Optional[bool] = None,
        interval_sec: Optional[float] = None,
        default_driver: Optional[str] = None,
    ) -> Dict[str, Any]:
        """运行期热配置定时巡检调度器：支持动态调整采样间隔/驱动以及启停后台守护线程。"""
        if interval_sec is not None:
            val = float(interval_sec)
            if not (1.0 <= val <= 86400.0):
                raise ValueError("INVALID_PATROL_INTERVAL_RANGE_1_TO_86400")
            with self._lock:
                self.interval_sec = val

        if default_driver is not None:
            drv = str(default_driver).strip()
            if drv not in ("simulated", "hikvision_isapi", "dahua_http", "rtsp_ffmpeg"):
                raise ValueError(f"INVALID_PATROL_DRIVER:{drv}")
            with self._lock:
                self.default_driver = drv

        if enabled is True:
            if self.running:
                self.stop()
            self.start(interval_sec=self.interval_sec)
        elif enabled is False:
            self.stop()

        return self.status_dict()

    def status_dict(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "running": self.running,
                "interval_sec": self.interval_sec,
                "total_runs": self.total_runs,
                "last_run_at": self.last_run_at,
                "default_driver": self.default_driver,
            }
