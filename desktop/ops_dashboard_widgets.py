"""P213 + P226: momontum/office Windows 10 x64 PySide6 全功能运维工作台组件与无头控制器"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import queue
import threading
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from desktop.ledger_spreadsheet import LEDGER_FILE_FILTER, load_ledger_file, save_ledger_export, save_path_with_suffix


def export_ticket_csv(path: str, data: Dict[str, Any]) -> None:
    """Export only the current verified query result, with formula-safe text and atomic replacement."""
    cols = ("id","status","severity","alertname","cabinet","camera_name","summary","ack_note","created_at","updated_at")
    def cell(value):
        text = "" if value is None else str(value)
        return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t","\r","\n")) else text
    pending = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8-sig", newline="", dir=os.path.dirname(os.path.abspath(path)), delete=False) as stream:
            pending = stream.name
            writer = csv.writer(stream)
            writer.writerow(("工单ID","状态","级别","告警名称","屏柜","相机","摘要","确认备注","创建时间","更新时间"))
            for item in data["items"]:
                writer.writerow([cell(item.get(key)) for key in cols])
        os.replace(pending,path)
        pending = None
    finally:
        if pending is not None:
            os.unlink(pending)


SCHEDULER_NAMES = {
    "patrol": "定时巡检",
    "backup": "自动热备",
    "federation_sync": "联邦同步",
    "alert_escalation": "告警升级",
    "report_archive": "报告归档",
}
SCHEDULER_MODES = {
    "day_ops": "白班常态运维",
    "night_watch": "夜间值守",
    "maintenance_quiet": "计划检修静默",
    "all_paused": "全部暂停",
}


def scheduler_status_count(states: Any) -> int:
    """Reject incomplete/ambiguous readbacks rather than reporting false zero."""
    if not isinstance(states, dict) or set(states) != set(SCHEDULER_NAMES):
        raise ValueError("调度器状态不完整")
    for state in states.values():
        if not isinstance(state, dict) or type(state.get("running")) is not bool:
            raise ValueError("调度器运行态无效")
        interval = state.get("interval_sec")
        if type(interval) not in (int, float) or not math.isfinite(interval) or interval <= 0:
            raise ValueError("调度器间隔无效")
    return sum(state["running"] for state in states.values())


def scheduler_profile_preview(result: Dict[str, Any], profile: str) -> str:
    """Use projected 'applied' values, not the API's actual running_count."""
    if (profile not in SCHEDULER_MODES or result.get("http_status") != 200
            or result.get("ok") is not True or result.get("dry_run") is not True
            or result.get("profile") != profile):
        raise ValueError("模式预检失败，未提交切换")
    current, projected = result.get("schedulers"), result.get("applied")
    before, after = scheduler_status_count(current), scheduler_status_count(projected)
    if result.get("running_count") != before:
        raise ValueError("模式预检状态不一致")
    lines = [f"{SCHEDULER_MODES[profile]}：当前 {before}/5 → 预期 {after}/5 运行"]
    for key, label in SCHEDULER_NAMES.items():
        a, b = current[key], projected[key]
        lines.append(f"{label}：{'运行' if a['running'] else '停止'} ({a['interval_sec']:g} 秒) → "
                     f"{'运行' if b['running'] else '停止'} ({b['interval_sec']:g} 秒)")
    lines.append("此操作影响巡检、告警升级、备份等后台任务。请确认现场运维安排；预检不是事务锁。")
    return "\n".join(lines)


CAMERA_CAPTURE_DRIVERS = {
    "hikvision_isapi": "海康 ISAPI HTTP",
    "dahua_http": "大华 CGI HTTP",
    "rtsp_ffmpeg": "RTSP / FFmpeg",
}
CAPTURE_ERROR_LABELS = {
    "CAPTURE_TIMEOUT": "抓图超时，请检查链路、设备负载和超时设置。",
    "CAPTURE_AUTH_FAILED": "设备认证失败，请核对账号、密码及认证方式。",
    "CAPTURE_UNREACHABLE": "连接或协议请求失败，请检查地址、端口及设备接口。",
    "CAPTURE_INVALID_PARAM": "抓图参数或设备响应无效。",
    "CAPTURE_DRIVER_ERROR": "驱动执行失败；RTSP 模式请检查本机 FFmpeg。",
    "CAPTURE_CIRCUIT_OPEN": "该设备已触发熔断，请等待冷却后核实再试。",
    "UNKNOWN_DRIVER": "服务端不支持此抓图驱动。",
}


class _NoCaptureRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def local_capture_origin(base_url: str) -> bool:
    """Real camera credentials may only be submitted to the local workbench."""
    try:
        url = urllib.parse.urlsplit(base_url)
        return (url.scheme in ("http", "https") and url.hostname in ("127.0.0.1", "::1")
                and url.username is None and url.password is None
                and url.path in ("", "/") and not url.query and not url.fragment
                and url.port is not None and 1 <= url.port <= 65535)
    except (TypeError, ValueError):
        return False


def _finite_number(value: Any) -> bool:
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def camera_capture_result_summary(result: Any, camera_id: int, driver: str) -> str:
    """Present only validated fields; never display raw device errors or credentials."""
    uncertain = "抓图结果无法确认，请核实告警、测温历史与设备状态，不要立即重复提交。"
    if not isinstance(result, dict):
        return uncertain
    status = result.get("http_status")
    if status in (401, 403, 405):
        return "操作未获授权，请检查 Office 登录状态与运维员权限。"
    if status == 422:
        return "服务端拒绝抓图参数，请检查台账地址及所填参数。"
    if status == 404:
        return "相机台账记录或抓图接口不存在，请刷新台账并确认版本。"
    if status != 200:
        return uncertain
    item = result.get("capture")
    if (not isinstance(item, dict) or item.get("camera_id") != camera_id
            or item.get("driver") != driver or type(item.get("ok")) is not bool
            or result.get("ok") is not item["ok"]):
        return uncertain
    breaker = result.get("breaker")
    breaker_note = ""
    if isinstance(breaker, dict) and breaker.get("state") == "open":
        delay = breaker.get("retry_after_sec")
        breaker_note = "\n熔断：开启" + (f"，剩余约 {delay:.1f} 秒" if _finite_number(delay) and delay >= 0 else "")
    if not item["ok"]:
        code = item.get("error_code")
        message = CAPTURE_ERROR_LABELS.get(code, "抓图失败，请检查设备及服务端诊断。") if isinstance(code, str) else "抓图失败，请检查设备及服务端诊断。"
        if item.get("error_detail") == "FFMPEG_NOT_INSTALLED":
            message = "本机未找到 FFmpeg，请安装后确认服务进程 PATH。"
        return message + breaker_note
    size, elapsed = item.get("snapshot_bytes"), item.get("elapsed_ms")
    if type(size) is not int or size <= 0 or not _finite_number(elapsed) or elapsed < 0:
        return uncertain
    lines = [f"抓图成功：{size:,} 字节，耗时 {elapsed:.1f} 毫秒。"]
    if item.get("snapshot_path"):
        lines.append("服务端已写入快照。")
    temperatures = [item.get(k) for k in ("max_temp_c", "min_temp_c", "avg_temp_c")]
    if any(v is not None and not _finite_number(v) for v in temperatures):
        return uncertain
    for label, value in zip(("最高", "最低", "平均"), temperatures):
        if value is not None:
            lines.append(f"{label}温度：{value:.2f} °C")
    recorded = result.get("recorded_sample")
    if result.get("sample_error") == "SAMPLE_REJECTED" and recorded is None:
        lines.append("测温值未通过台账校验，本次未写入测温历史。")
    elif temperatures[0] is None and recorded is None:
        lines.append("未读取最高温度；本次未写入测温历史。")
    elif isinstance(recorded, dict) and temperatures[0] is not None and _finite_number(recorded.get("max_temp_c")):
        lines.append("已写入测温历史。")
    else:
        lines.append("测温写入状态无法确认，请检查历史记录。")
    return "\n".join(lines)


@dataclass(frozen=True)
class HotspotCardItem:
    rank: int
    camera_name: str
    cabinet: str
    max_temp_c: float
    threshold_c: float
    delta_c: float
    severity: str  # normal | warning | critical


class OpsWorkbenchController:
    """纯 Python 控制器（无 GUI 依赖），封装全部桌面端与只读治理后台的 REST 交互。"""

    def __init__(self, base_url: str = "http://127.0.0.1:8765") -> None:
        self.base_url = base_url.rstrip("/")
        self.bearer_token: Optional[str] = None
        self.logged_in_user: Optional[str] = None
        self.logged_in_role: Optional[str] = None

    def _call(
        self,
        path: str,
        *,
        method: str = "GET",
        raw_body: Optional[bytes] = None,
        content_type: str = "application/json",
        timeout: float = 8.0,
    ) -> Tuple[int, Dict[str, str], bytes]:
        headers: Dict[str, str] = {}
        if raw_body is not None:
            headers["Content-Type"] = content_type
        if self.bearer_token:
            headers["Authorization"] = f"Bearer {self.bearer_token}"
        req = urllib.request.Request(f"{self.base_url}{path}", data=raw_body, headers=headers, method=method)
        try:
            # Do not forward a local camera request (credentials + bearer) to
            # a proxy or redirected endpoint, even with system proxy settings.
            open_request = urllib.request.urlopen
            if path == "/api/v1/ir/capture/run" and local_capture_origin(self.base_url):
                open_request = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoCaptureRedirect()).open
            with open_request(req, timeout=timeout) as resp:
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
        except urllib.error.HTTPError as err:
            return err.code, {k.lower(): v for k, v in err.headers.items()}, err.read()

    def _call_json(
        self,
        path: str,
        *,
        method: str = "GET",
        payload: Optional[Dict[str, Any]] = None,
        timeout: float = 8.0,
    ) -> Tuple[int, Dict[str, Any]]:
        raw = json.dumps(payload).encode("utf-8") if payload is not None else None
        code, _, resp_raw = self._call(path, method=method, raw_body=raw, timeout=timeout)
        data = json.loads(resp_raw.decode("utf-8")) if resp_raw else {}
        data["http_status"] = code
        return code, data

    # ---------- 管理员鉴权 ----------

    def admin_login(self, username: str, password: str) -> bool:
        code, data = self._call_json(
            "/api/v1/auth/login",
            method="POST",
            payload={"username": username, "password": password},
        )
        if code == 200 and data.get("access_token"):
            self.bearer_token = data["access_token"]
            self.logged_in_user = data.get("username", username)
            self.logged_in_role = data.get("role", "admin")
            return True
        return False

    def admin_logout(self) -> bool:
        if not self.bearer_token:
            return False
        code, data = self._call_json("/api/v1/auth/logout", method="POST")
        self.bearer_token = None
        self.logged_in_user = None
        self.logged_in_role = None
        return code == 200 and bool(data.get("ok"))

    @property
    def is_admin_authenticated(self) -> bool:
        return bool(self.bearer_token)

    # ---------- 红外测温与可观测性 ----------

    def fetch_top5_hotspot_cards(self) -> List[HotspotCardItem]:
        code, data = self._call_json("/api/v1/ir/hotspots?limit=5")
        if code != 200:
            raise RuntimeError(f"Failed to fetch IR hotspots: HTTP {code}")
        items = data.get("items", [])
        cards: List[HotspotCardItem] = []
        for idx, item in enumerate(items, start=1):
            temp = float(item["max_temp_c"])
            thresh = float(item["threshold_c"])
            delta = round(temp - thresh, 2)
            sev = "critical" if delta >= 10.0 else ("warning" if delta >= 0.0 else "normal")
            cards.append(
                HotspotCardItem(
                    rank=idx,
                    camera_name=str(item["camera_name"]),
                    cabinet=str(item["cabinet"]),
                    max_temp_c=temp,
                    threshold_c=thresh,
                    delta_c=delta,
                    severity=sev,
                )
            )
        return cards

    def fetch_camera_ir_history(self, camera_id: int, limit: int) -> Dict[str, Any]:
        if (type(camera_id) is not int or not 1 <= camera_id <= 2**63 - 1
                or type(limit) is not int or not 1 <= limit <= 200):
            raise ValueError("测温历史查询参数无效。")
        code, data = self._call_json(f"/api/v1/ir/cameras/{camera_id}/history?limit={limit}", timeout=5)
        if code == 404:
            raise LookupError("点位已不存在，请刷新台账。")
        if code != 200:
            raise RuntimeError(f"读取测温历史失败（HTTP {code}）。")
        points = data.get("points")
        if (data.get("ok") is not True or data.get("camera_id") != camera_id
                or not isinstance(points, list) or len(points) > limit
                or any(not isinstance(data.get(key), str) for key in ("cabinet", "channel_no", "camera_name"))):
            raise ValueError("测温历史响应格式无效。")
        for point in points:
            if (not isinstance(point, dict) or point.get("cabinet") != data["cabinet"]
                    or point.get("camera_name") != data["camera_name"]
                    or not isinstance(point.get("sampled_at"), str)
                    or not all(_finite_number(point.get(key)) for key in ("max_temp_c", "threshold_c"))
                    or point.get("is_alert") not in (0, 1)):
                raise ValueError("测温历史包含无效或不匹配的采样。")
        return data

    def export_observability_bundle(self, output_dir: str, datasource_uid: str = "prometheus-ops") -> Dict[str, str]:
        os.makedirs(output_dir, exist_ok=True)
        code_am, _, raw_am = self._call("/api/v1/ir/alertmanager-rules")
        code_gf, _, raw_gf = self._call(f"/api/v1/ir/grafana-dashboard?datasource_uid={urllib.parse.quote(datasource_uid)}")
        if code_am != 200 or code_gf != 200:
            raise RuntimeError(f"Observability export failed: am={code_am}, grafana={code_gf}")

        am_path = os.path.join(output_dir, "ir_alertmanager_rules.yml")
        gf_path = os.path.join(output_dir, "ir_grafana_dashboard.json")
        with open(am_path, "wb") as f:
            f.write(raw_am)
        with open(gf_path, "w", encoding="utf-8") as f:
            json.dump(json.loads(raw_gf.decode("utf-8")), f, ensure_ascii=False, indent=2)
        return {"alertmanager_yaml": am_path, "grafana_json": gf_path}

    def run_capture_diagnostics(self, active_probe: bool = False) -> Dict[str, Any]:
        flag = "1" if active_probe else "0"
        _, data = self._call_json(f"/api/v1/ir/capture-diagnostics?active_probe={flag}")
        return data

    # ---------- 摄像头台账 CRUD 与模板/批量导入 ----------

    def list_cameras(self, cabinet: Optional[str] = None, status: Optional[str] = None) -> List[Dict[str, Any]]:
        params: List[str] = []
        if cabinet:
            params.append(f"cabinet={urllib.parse.quote(cabinet)}")
        if status:
            params.append(f"status={urllib.parse.quote(status)}")
        qs = ("?" + "&".join(params)) if params else ""
        code, data = self._call_json(f"/api/v1/cameras{qs}")
        if code != 200:
            raise RuntimeError(f"Failed to list cameras: HTTP {code}")
        return list(data.get("items", []))

    def list_cameras_page(
        self, cabinet: Optional[str] = None, status: Optional[str] = None,
        keyword: Optional[str] = None, limit: int = 100, after_id: int = 0,
    ) -> Dict[str, Any]:
        params = {"limit": limit, "after_id": after_id}
        if cabinet:
            params["cabinet"] = cabinet
        if status:
            params["status"] = status
        if keyword:
            params["q"] = keyword
        code, data = self._call_json("/api/v1/cameras?" + urllib.parse.urlencode(params))
        if code != 200 or data.get("ok") is not True:
            raise RuntimeError(f"Failed to list camera page: HTTP {code}")
        items = data.get("items")
        if not isinstance(items, list) or len(items) > limit or data.get("returned") != len(items):
            raise RuntimeError("Invalid camera page response")
        ids = [item.get("id") for item in items]
        more = data.get("has_more")
        if (any(type(cid) is not int or cid <= after_id for cid in ids)
                or ids != sorted(set(ids)) or type(more) is not bool
                or data.get("after_id") != after_id or data.get("limit") != limit
                or type(data.get("total")) is not int or data["total"] < len(items)
                or (more and (len(ids) != limit or data.get("next_after_id") != ids[-1]))
                or (not more and data.get("next_after_id") is not None)):
            raise RuntimeError("Invalid camera pagination metadata")
        return data

    def camera_batch_preview(self, camera_ids: List[int], changes: Dict[str, Any]) -> Dict[str, Any]:
        _, result = self._call_json("/api/v1/cameras", method="POST", payload={
            "batch_action": "preview", "camera_ids": camera_ids, "changes": changes})
        return result

    def camera_batch_commit(self, camera_ids: List[int], changes: Dict[str, Any], preview_token: str) -> Dict[str, Any]:
        _, result = self._call_json("/api/v1/cameras", method="POST", payload={
            "batch_action": "commit", "camera_ids": camera_ids, "changes": changes, "preview_token": preview_token})
        return result

    def camera_batch_undo(self, batch_id: str) -> Dict[str, Any]:
        _, result = self._call_json("/api/v1/cameras", method="POST", payload={
            "batch_action": "undo", "batch_id": batch_id})
        return result

    def create_camera(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/cameras", method="POST", payload=payload)
        return data

    def update_camera(self, camera_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
        _, data = self._call_json(f"/api/v1/cameras/{camera_id}", method="PUT", payload=payload)
        return data

    def delete_camera(self, camera_id: int) -> Dict[str, Any]:
        _, data = self._call_json(f"/api/v1/cameras/{camera_id}", method="DELETE")
        return data

    def download_ledger_template(self, output_path: str, custom_fields: Optional[List[str]] = None) -> str:
        qs = ""
        if custom_fields:
            qs = "?custom_fields=" + urllib.parse.quote(",".join(custom_fields))
        code, _, raw = self._call(f"/api/v1/cameras/export/template{qs}")
        if code != 200:
            raise RuntimeError(f"Template export failed: HTTP {code}")
        save_ledger_export(output_path, raw)
        return output_path

    def import_ledger_csv(self, csv_path: str, *, commit: bool = False, mode: str = "insert_only") -> Dict[str, Any]:
        with open(csv_path, "rb") as source:
            raw = source.read()
        return self.submit_ledger_import(raw, commit=commit, mode=mode)

    def submit_ledger_import(self, raw: bytes, *, commit: bool = False, mode: str = "insert_only") -> Dict[str, Any]:
        endpoint = "/api/v1/cameras/import/commit" if commit else "/api/v1/cameras/import/preview"
        code, _, resp_raw = self._call(
            f"{endpoint}?mode={urllib.parse.quote(mode)}",
            method="POST",
            raw_body=raw,
            content_type="text/csv; charset=utf-8",
        )
        data = json.loads(resp_raw.decode("utf-8"))
        data["http_status"] = code
        return data

    # ---------- 运维知识库 CRUD ----------

    def list_kb_articles(self, keyword: str = "") -> List[Dict[str, Any]]:
        qs = f"?q={urllib.parse.quote(keyword)}" if keyword else ""
        code, data = self._call_json(f"/api/v1/kb/articles{qs}")
        if code != 200:
            raise RuntimeError(f"Failed to list KB articles: HTTP {code}")
        return list(data.get("items", []))

    def create_kb_article(self, symptom: str, solution: str, category: str = "camera") -> Dict[str, Any]:
        _, data = self._call_json(
            "/api/v1/kb/articles",
            method="POST",
            payload={"symptom": symptom, "solution": solution, "category": category},
        )
        return data

    def update_kb_article(self, article_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
        _, data = self._call_json(f"/api/v1/kb/articles/{article_id}", method="PUT", payload=payload)
        return data

    def archive_kb_article(self, article_id: int) -> Dict[str, Any]:
        _, data = self._call_json(f"/api/v1/kb/articles/{article_id}", method="DELETE")
        return data

    # ---------- v2.6.0 实时告警、工业抓图触发与多节点联邦巡检 ----------

    def list_recent_alerts(self, limit: int = 20) -> List[Dict[str, Any]]:
        code, data = self._call_json(f"/api/v1/events/recent?limit={limit}")
        if code != 200:
            raise RuntimeError(f"Failed to fetch recent alerts: HTTP {code}")
        return list(data.get("items", []))

    def run_ir_capture(
        self,
        camera_id: int,
        *,
        driver: str = "simulated",
        simulate_mode: str = "normal",
        simulate_temp_c: Optional[float] = None,
        username: str = "",
        password: str = "",
        http_port: int = 80,
        rtsp_port: int = 554,
        timeout_sec: float = 3.0,
        auth_mode: str = "digest",
        rtsp_profile: str = "hikvision",
        rtsp_stream: int = 0,
        max_retries: int = 0,
        retry_delay_sec: float = 0.25,
        thermal_channel: int = 2,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "camera_id": camera_id, "driver": driver, "simulate_mode": simulate_mode,
            "username": username, "password": password, "http_port": http_port,
            "rtsp_port": rtsp_port, "timeout_sec": timeout_sec, "auth_mode": auth_mode,
            "rtsp_profile": rtsp_profile, "rtsp_stream": rtsp_stream,
            "max_retries": max_retries, "retry_delay_sec": retry_delay_sec,
            "thermal_channel": thermal_channel,
        }
        if simulate_temp_c is not None:
            payload["simulate_temp_c"] = simulate_temp_c
        # Four sequential HTTP exchanges may be needed for snapshot + thermal Digest.
        # Cap the client deadline independently of untrusted user input.
        _, data = self._call_json("/api/v1/ir/capture/run", method="POST", payload=payload, timeout=47.0)
        return data

    def list_federation_nodes(self) -> List[Dict[str, Any]]:
        code, data = self._call_json("/api/v1/federation/nodes")
        if code != 200:
            raise RuntimeError(f"Failed to list federation nodes: HTTP {code}")
        return list(data.get("items", []))

    def register_federation_node(self, node_name: str, base_url: str, region: str = "武汉") -> Dict[str, Any]:
        _, data = self._call_json(
            "/api/v1/federation/nodes",
            method="POST",
            payload={"node_name": node_name, "base_url": base_url, "region": region},
        )
        return data

    def delete_federation_node(self, node_id: int) -> Dict[str, Any]:
        _, data = self._call_json(f"/api/v1/federation/nodes/{node_id}", method="DELETE")
        return data

    def fetch_federation_summary(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/federation/summary")
        if code != 200:
            raise RuntimeError(f"Failed to fetch federation summary: HTTP {code}")
        return data

    # ---------- v2.7.0 定时巡检日报与 Alertmanager 告警工单 ----------

    def trigger_patrol_run(self, *, driver: str = "simulated", simulate_mode: str = "normal") -> Dict[str, Any]:
        _, data = self._call_json(
            "/api/v1/patrol/run",
            method="POST",
            payload={"driver": driver, "simulate_mode": simulate_mode},
        )
        return data

    def list_patrol_runs(self, limit: int = 20) -> Dict[str, Any]:
        code, data = self._call_json(f"/api/v1/patrol/runs?limit={limit}")
        if code != 200:
            raise RuntimeError(f"Failed to list patrol runs: HTTP {code}")
        return data

    def export_patrol_report(self, run_id: int, output_path: str, *, fmt: str = "markdown") -> str:
        code, _, raw = self._call(f"/api/v1/patrol/runs/{run_id}/report?format={urllib.parse.quote(fmt)}")
        if code != 200:
            raise RuntimeError(f"Failed to export patrol report: HTTP {code}")
        with open(output_path, "wb") as f:
            f.write(raw)
        return output_path

    def list_alert_tickets(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        qs = f"?status={urllib.parse.quote(status)}" if status else ""
        code, data = self._call_json(f"/api/v1/alerts/tickets{qs}")
        if code != 200:
            raise RuntimeError(f"Failed to list alert tickets: HTTP {code}")
        return list(data.get("items", []))

    def fetch_ticket_workbench(self, *, camera_id=None, status=None, q=None, limit=100):
        params = {"workbench": 1, "limit": limit}
        for key, value in (("camera_id", camera_id), ("status", status), ("q", q)):
            if value is not None and value != "":
                params[key] = value
        code, data = self._call_json("/api/v1/alerts/tickets?" + urllib.parse.urlencode(params))
        if code != 200 or data.get("ok") is not True:
            raise RuntimeError(f"工单查询失败（HTTP {code}）")
        items, counts, scope = data.get("items"), data.get("counts"), data.get("scope")
        if (not isinstance(items,list) or len(items)>limit or not isinstance(counts,dict)
                or not isinstance(data.get("total"),int) or data["total"]<len(items)
                or any(type(counts.get(state)) is not int or counts[state]<0 for state in ("firing","acked","silenced","resolved"))
                or (camera_id is not None and (not isinstance(scope,dict) or scope.get("id")!=camera_id))):
            raise ValueError("工单响应格式无效")
        for row in items:
            if (not isinstance(row,dict) or type(row.get("id")) is not int
                    or not isinstance(row.get("version_token"),str) or len(row["version_token"])!=64
                    or (status and row.get("status")!=status)
                    or (scope is not None and (row.get("cabinet")!=scope["cabinet"] or row.get("camera_name") not in ("",scope["camera_name"])))):
                raise ValueError("工单数据不匹配")
        return data

    def ack_alert_ticket(self, ticket_id: int, *, action: str = "ack", note: str = "", expected_token=None) -> Dict[str, Any]:
        _, data = self._call_json(
            f"/api/v1/alerts/tickets/{ticket_id}/ack",
            method="POST",
            payload={"action": action, "note": note, **({"expected_token": expected_token} if expected_token is not None else {})},
        )
        return data

    def create_alert_silence(self, *, alertname: str = "", cabinet: str = "", duration_minutes: int = 60, reason: str = "") -> Dict[str, Any]:
        _, data = self._call_json(
            "/api/v1/alerts/silences",
            method="POST",
            payload={
                "alertname": alertname,
                "cabinet": cabinet,
                "duration_minutes": duration_minutes,
                "reason": reason,
            },
        )
        return data

    def delete_alert_silence(self, silence_id: int) -> Dict[str, Any]:
        _, data = self._call_json(f"/api/v1/alerts/silences/{silence_id}", method="DELETE")
        return data

    def get_retention_status(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/storage/retention/status")
        if code != 200:
            raise RuntimeError(f"Failed to fetch retention status: HTTP {code}")
        return data

    def run_retention_cleanup(
        self,
        *,
        dry_run: bool = False,
        max_snapshot_age_days: int = 14,
        max_snapshot_mb: float = 512.0,
        max_patrol_runs: int = 200,
    ) -> Dict[str, Any]:
        _, data = self._call_json(
            "/api/v1/storage/retention/cleanup",
            method="POST",
            payload={
                "dry_run": dry_run,
                "max_snapshot_age_days": max_snapshot_age_days,
                "max_snapshot_mb": max_snapshot_mb,
                "max_patrol_runs": max_patrol_runs,
            },
        )
        return data

    # ---------- v2.9.0 自动化 Runbook 与离线加密同步 ----------

    def execute_runbook(
        self,
        *,
        camera_id: Optional[int] = None,
        ticket_id: Optional[int] = None,
        run_capture_verify: bool = True,
        simulate_mode: str = "normal",
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"run_capture_verify": run_capture_verify, "simulate_mode": simulate_mode}
        if camera_id is not None:
            payload["camera_id"] = camera_id
        if ticket_id is not None:
            payload["ticket_id"] = ticket_id
        _, data = self._call_json("/api/v1/runbooks/execute", method="POST", payload=payload)
        return data

    def list_runbook_executions(self, limit: int = 20) -> List[Dict[str, Any]]:
        code, data = self._call_json(f"/api/v1/runbooks/executions?limit={limit}")
        if code != 200:
            raise RuntimeError(f"Failed to list runbook executions: HTTP {code}")
        return list(data.get("items", []))

    def export_encrypted_sync(self, output_path: str, *, passphrase: str, source_node: str = "momontum-office") -> Dict[str, Any]:
        raw = json.dumps({"passphrase": passphrase, "source_node": source_node}).encode("utf-8")
        code, hdrs, resp_raw = self._call("/api/v1/sync/export", method="POST", raw_body=raw)
        if code != 200:
            err = json.loads(resp_raw.decode("utf-8")) if resp_raw else {}
            err["http_status"] = code
            return err
        with open(output_path, "wb") as f:
            f.write(resp_raw)
        return {"ok": True, "http_status": code, "path": output_path, "size_bytes": len(resp_raw), "sha256": hdrs.get("x-sync-sha256", "")}

    def import_encrypted_sync(self, bundle_path: str, *, passphrase: str, dry_run: bool = False) -> Dict[str, Any]:
        with open(bundle_path, "rb") as f:
            raw = f.read()
        qs = "?dry_run=1" if dry_run else "?dry_run=0"
        headers = {"Content-Type": "application/octet-stream", "X-Sync-Passphrase": passphrase}
        if self.bearer_token:
            headers["Authorization"] = f"Bearer {self.bearer_token}"
        req = urllib.request.Request(f"{self.base_url}/api/v1/sync/import{qs}", data=raw, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                d = json.loads(r.read().decode("utf-8"))
                d["http_status"] = r.status
                return d
        except urllib.error.HTTPError as err:
            d = json.loads(err.read().decode("utf-8"))
            d["http_status"] = err.code
            return d

    # ---------- v3.0.0 RBAC、全站体检与一键诊断支持包 ----------

    def get_auth_me(self) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/auth/me")
        return data

    def upsert_rbac_user(self, username: str, password: str, role: str) -> Dict[str, Any]:
        _, data = self._call_json(
            "/api/v1/auth/users",
            method="POST",
            payload={"username": username, "password": password, "role": role},
        )
        return data

    def get_site_health_check(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/diagnostics/health-check")
        if code != 200:
            raise RuntimeError(f"Health check failed: HTTP {code}")
        return data

    def export_support_bundle(self, output_zip_path: str) -> Dict[str, Any]:
        code, hdrs, raw = self._call("/api/v1/diagnostics/support-bundle", method="POST")
        if code != 200:
            err = json.loads(raw.decode("utf-8")) if raw else {}
            err["http_status"] = code
            return err
        if hashlib.sha256(raw).hexdigest() != hdrs.get("x-support-bundle-sha256"):
            return {"ok": False, "http_status": code, "error": "SUPPORT_BUNDLE_HASH_MISMATCH"}
        with open(output_zip_path, "wb") as f:
            f.write(raw)
        return {
            "ok": True,
            "http_status": code,
            "path": output_zip_path,
            "size_bytes": len(raw),
            "sha256": hdrs.get("x-support-bundle-sha256", ""),
        }

    def unlock_rbac_user(self, username: str) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/auth/unlock", method="POST", payload={"username": username})
        return data

    def get_mcp_capabilities(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/mcp/capabilities")
        if code != 200:
            raise RuntimeError(f"MCP capabilities fetch failed: HTTP {code}")
        return data

    # ---------- v3.2.0 审计日志 CSV 导出与定时巡检热配置 ----------

    def export_audit_logs_csv(self, output_path: str, *, actor: Optional[str] = None, action: Optional[str] = None) -> str:
        params: List[str] = []
        if actor:
            params.append(f"actor={urllib.parse.quote(actor)}")
        if action:
            params.append(f"action={urllib.parse.quote(action)}")
        qs = ("?" + "&".join(params)) if params else ""
        code, _, raw = self._call(f"/api/v1/governance/audit-logs/export{qs}")
        if code != 200:
            raise RuntimeError(f"Audit log export failed: HTTP {code}")
        with open(output_path, "wb") as f:
            f.write(raw)
        return output_path

    def get_patrol_scheduler(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/patrol/scheduler")
        if code != 200:
            raise RuntimeError(f"Failed to query patrol scheduler: HTTP {code}")
        return data

    def configure_patrol_scheduler(
        self,
        *,
        enabled: Optional[bool] = None,
        interval_sec: Optional[float] = None,
        default_driver: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {}
        if enabled is not None:
            payload["enabled"] = enabled
        if interval_sec is not None:
            payload["interval_sec"] = interval_sec
        if default_driver is not None:
            payload["default_driver"] = default_driver
        _, data = self._call_json("/api/v1/patrol/scheduler", method="POST", payload=payload)
        return data

    # ---------- v3.3.0 企业 IM 外发通道与定时自动热备调度 ----------

    def list_notification_channels(self) -> List[Dict[str, Any]]:
        code, data = self._call_json("/api/v1/notifications/channels")
        if code != 200:
            raise RuntimeError(f"List notification channels failed: HTTP {code}")
        return list(data.get("items", []))

    def upsert_notification_channel(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/notifications/channels", method="POST", payload=payload)
        return data

    def delete_notification_channel(self, channel_id: int) -> Dict[str, Any]:
        _, data = self._call_json(f"/api/v1/notifications/channels/{channel_id}", method="DELETE")
        return data

    def trigger_notification_test(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/notifications/test", method="POST", payload=payload or {})
        return data

    def list_notification_outbox(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        qs = f"?status={urllib.parse.quote(status)}" if status else ""
        code, data = self._call_json(f"/api/v1/notifications/outbox{qs}")
        if code != 200:
            raise RuntimeError(f"List notification outbox failed: HTTP {code}")
        return list(data.get("items", []))

    def get_backup_scheduler(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/backup/scheduler")
        if code != 200:
            raise RuntimeError(f"Query backup scheduler failed: HTTP {code}")
        return data

    def configure_backup_scheduler(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/backup/scheduler", method="POST", payload=payload)
        return data

    # ---------- v3.4.0 告警自动桥接与 Excel/CSV 批量报表导出 ----------

    def get_notification_bridge(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/notifications/bridge")
        if code != 200:
            raise RuntimeError(f"Query notification bridge failed: HTTP {code}")
        return data

    def configure_notification_bridge(self, *, enabled: Optional[bool] = None, min_severity: Optional[str] = None) -> Dict[str, Any]:
        payload: Dict[str, Any] = {}
        if enabled is not None:
            payload["enabled"] = enabled
        if min_severity is not None:
            payload["min_severity"] = min_severity
        _, data = self._call_json("/api/v1/notifications/bridge", method="POST", payload=payload)
        return data

    def export_cameras_csv(self, output_path: str, *, cabinet: Optional[str] = None, status: Optional[str] = None) -> str:
        params: List[str] = []
        if cabinet:
            params.append(f"cabinet={urllib.parse.quote(cabinet)}")
        if status:
            params.append(f"status={urllib.parse.quote(status)}")
        qs = ("?" + "&".join(params)) if params else ""
        code, _, raw = self._call(f"/api/v1/cameras/export/csv{qs}")
        if code != 200:
            raise RuntimeError(f"Camera CSV export failed: HTTP {code}")
        save_ledger_export(output_path, raw)
        return output_path

    def export_ir_hotspots_csv(self, output_path: str, *, alerts_only: bool = False) -> str:
        qs = "?alerts_only=1" if alerts_only else ""
        code, _, raw = self._call(f"/api/v1/ir/hotspots/export/csv{qs}")
        if code != 200:
            raise RuntimeError(f"IR hotspots CSV export failed: HTTP {code}")
        with open(output_path, "wb") as f:
            f.write(raw)
        return output_path

    def fetch_cabinet_summary_report(self, *, fmt: str = "json") -> Any:
        code, _, raw = self._call(f"/api/v1/reports/cabinet-summary?format={urllib.parse.quote(fmt)}")
        if code != 200:
            raise RuntimeError(f"Cabinet summary report failed: HTTP {code}")
        if fmt == "json":
            return json.loads(raw.decode("utf-8"))
        return raw

    # ---------- v3.5.0 温升趋势分析、巡检对比与系统预检 ----------

    def get_ir_trends(self, rapid_rise_delta_c: float = 5.0) -> Dict[str, Any]:
        code, data = self._call_json(f"/api/v1/ir/trends?rapid_rise_delta_c={rapid_rise_delta_c}")
        if code != 200:
            raise RuntimeError(f"IR trends failed: HTTP {code}")
        return data

    def compare_patrol_runs(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/patrol/compare")
        if code != 200:
            raise RuntimeError(f"Patrol compare failed: HTTP {code}")
        return data

    def get_upgrade_preflight(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/system/upgrade-preflight")
        if code != 200:
            raise RuntimeError(f"Upgrade preflight failed: HTTP {code}")
        return data

    def get_system_overview(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/system/overview")
        if code != 200:
            raise RuntimeError(f"System overview failed: HTTP {code}")
        return data

    def get_runtime_config(self) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/system/config")
        return data

    # ---------- v3.6.0 知识库相关性检索与计划检修窗口 ----------

    def search_kb_ranked(self, query: str, *, category: str = "") -> Dict[str, Any]:
        qs = f"?q={urllib.parse.quote(query)}" + (f"&category={urllib.parse.quote(category)}" if category else "")
        code, data = self._call_json(f"/api/v1/kb/search/ranked{qs}")
        if code != 200:
            raise RuntimeError(f"KB ranked search failed: HTTP {code}")
        return data

    def list_maintenance_windows(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        qs = f"?status={urllib.parse.quote(status)}" if status else ""
        code, data = self._call_json(f"/api/v1/maintenance/windows{qs}")
        if code != 200:
            raise RuntimeError(f"List maintenance windows failed: HTTP {code}")
        return list(data.get("items", []))

    def create_maintenance_window(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/maintenance/windows", method="POST", payload=payload)
        return data

    def complete_maintenance_window(self, window_id: int, *, note: str = "", revoke_silence: bool = True) -> Dict[str, Any]:
        _, data = self._call_json(
            f"/api/v1/maintenance/windows/{window_id}/complete",
            method="POST",
            payload={"note": note, "revoke_silence": revoke_silence},
        )
        return data

    # ---------- v3.7.0 交接班日志、批量测活与双语/主题偏好 ----------

    def list_shift_handovers(self) -> List[Dict[str, Any]]:
        code, data = self._call_json("/api/v1/handovers")
        if code != 200:
            raise RuntimeError(f"List handovers failed: HTTP {code}")
        return list(data.get("items", []))

    def create_shift_handover(self, *, shift_name: str, incoming_actor: str, summary_note: str = "") -> Dict[str, Any]:
        _, data = self._call_json(
            "/api/v1/handovers",
            method="POST",
            payload={"shift_name": shift_name, "incoming_actor": incoming_actor, "summary_note": summary_note},
        )
        return data

    def acknowledge_shift_handover(self, handover_id: int, *, note: str = "") -> Dict[str, Any]:
        _, data = self._call_json(f"/api/v1/handovers/{handover_id}/ack", method="POST", payload={"note": note})
        return data

    def probe_cameras_batch(self, *, cabinet: Optional[str] = None, apply_status: bool = False) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"apply_status": apply_status}
        if cabinet:
            payload["cabinet"] = cabinet
        _, data = self._call_json("/api/v1/cameras/probe-batch", method="POST", payload=payload)
        return data

    def update_ui_preferences(self, *, locale: Optional[str] = None, theme: Optional[str] = None, config_path: Optional[str] = None) -> Dict[str, Any]:
        payload: Dict[str, Any] = {}
        if locale is not None:
            payload["locale"] = locale
        if theme is not None:
            payload["theme"] = theme
        if config_path is not None:
            payload["config_path"] = config_path
        _, data = self._call_json("/api/v1/system/ui-preferences", method="POST", payload=payload)
        return data

    # ---------- v3.8.0 联邦周期同步与分卷备份 ----------

    def get_federation_sync_status(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/federation/sync")
        if code != 200:
            raise RuntimeError(f"Federation sync status failed: HTTP {code}")
        return data

    def configure_federation_sync(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/federation/sync", method="POST", payload=payload)
        return data

    def export_chunked_backup(self, output_path: str, *, chunk_size_kb: int = 64, mask_ips: bool = True) -> Dict[str, Any]:
        raw = json.dumps({"chunk_size_kb": chunk_size_kb, "mask_ips": mask_ips}).encode("utf-8")
        code, hdrs, resp_raw = self._call("/api/v1/backup/export-chunked", method="POST", raw_body=raw)
        if code != 200:
            err = json.loads(resp_raw.decode("utf-8")) if resp_raw else {}
            err["http_status"] = code
            return err
        with open(output_path, "wb") as f:
            f.write(resp_raw)
        return {"ok": True, "http_status": code, "path": output_path, "parts": hdrs.get("x-part-count", "0"), "source_sha256": hdrs.get("x-source-sha256", "")}

    def verify_chunked_backup(self, archive_path: str) -> Dict[str, Any]:
        raw = open(archive_path, "rb").read()
        code, _, resp_raw = self._call("/api/v1/backup/verify-chunked", method="POST", raw_body=raw, content_type="application/zip")
        data = json.loads(resp_raw.decode("utf-8")) if resp_raw else {}
        data["http_status"] = code
        return data

    # ---------- v3.9.0 同步差异预览、阈值模板与全量运维合集报告 ----------

    def preview_encrypted_sync_diff(self, bundle_path: str, *, passphrase: str) -> Dict[str, Any]:
        raw = open(bundle_path, "rb").read()
        headers = {"Content-Type": "application/octet-stream", "X-Sync-Passphrase": passphrase}
        if self.bearer_token:
            headers["Authorization"] = f"Bearer {self.bearer_token}"
        req = urllib.request.Request(f"{self.base_url}/api/v1/sync/diff-preview", data=raw, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                d = json.loads(r.read().decode("utf-8"))
                d["http_status"] = r.status
                return d
        except urllib.error.HTTPError as err:
            d = json.loads(err.read().decode("utf-8"))
            d["http_status"] = err.code
            return d

    def list_thermal_profiles(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/ir/profiles")
        if code != 200:
            raise RuntimeError(f"List thermal profiles failed: HTTP {code}")
        return data

    def apply_thermal_profile(self, profile_key: str, *, override_threshold_c: Optional[float] = None) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"profile_key": profile_key}
        if override_threshold_c is not None:
            payload["override_threshold_c"] = override_threshold_c
        _, data = self._call_json("/api/v1/ir/profiles/apply", method="POST", payload=payload)
        return data

    def export_ops_digest_markdown(self, output_path: str) -> Dict[str, Any]:
        code, _, raw = self._call("/api/v1/reports/ops-digest/export", method="POST")
        if code != 200:
            err = json.loads(raw.decode("utf-8")) if raw else {}
            err["http_status"] = code
            return err
        with open(output_path, "wb") as f:
            f.write(raw)
        return {"ok": True, "http_status": code, "path": output_path, "size_bytes": len(raw)}

    # ---------- v4.0.0 台账快照回滚与联邦冲突策略合并 ----------

    def list_ledger_revisions(self, *, camera_id: Optional[int] = None) -> List[Dict[str, Any]]:
        qs = f"?camera_id={camera_id}" if camera_id is not None else ""
        code, data = self._call_json(f"/api/v1/cameras/revisions{qs}")
        if code != 200:
            raise RuntimeError(f"List revisions failed: HTTP {code}")
        return list(data.get("items", []))

    def rollback_ledger_revision(self, revision_id: int) -> Dict[str, Any]:
        _, data = self._call_json(f"/api/v1/cameras/revisions/{revision_id}/rollback", method="POST")
        return data

    def merge_encrypted_sync(self, bundle_path: str, *, passphrase: str, strategy: str = "merge_prefer_online") -> Dict[str, Any]:
        raw = open(bundle_path, "rb").read()
        headers = {"Content-Type": "application/octet-stream", "X-Sync-Passphrase": passphrase}
        if self.bearer_token:
            headers["Authorization"] = f"Bearer {self.bearer_token}"
        req = urllib.request.Request(
            f"{self.base_url}/api/v1/sync/merge?strategy={urllib.parse.quote(strategy)}",
            data=raw,
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                d = json.loads(r.read().decode("utf-8"))
                d["http_status"] = r.status
                return d
        except urllib.error.HTTPError as err:
            d = json.loads(err.read().decode("utf-8"))
            d["http_status"] = err.code
            return d

    def get_ops_digest_summary(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/reports/ops-digest/summary")
        if code != 200:
            raise RuntimeError(f"Ops digest summary failed: HTTP {code}")
        return data

    # ---------- v4.1.0 同步预览会话、屏柜差异阈值与分卷续传 ----------

    def create_sync_preview_session(self, bundle_path: str, *, passphrase: str) -> Dict[str, Any]:
        import base64
        raw = open(bundle_path, "rb").read()
        headers = {"Content-Type": "application/octet-stream", "X-Sync-Passphrase": passphrase}
        if self.bearer_token:
            headers["Authorization"] = f"Bearer {self.bearer_token}"
        req = urllib.request.Request(f"{self.base_url}/api/v1/sync/preview-sessions", data=raw, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                d = json.loads(r.read().decode("utf-8"))
                d["http_status"] = r.status
                return d
        except urllib.error.HTTPError as err:
            d = json.loads(err.read().decode("utf-8"))
            d["http_status"] = err.code
            return d

    def list_sync_preview_sessions(self) -> List[Dict[str, Any]]:
        code, data = self._call_json("/api/v1/sync/preview-sessions")
        if code != 200:
            raise RuntimeError(f"List sync previews failed: HTTP {code}")
        return list(data.get("items", []))

    def apply_sync_preview_session(self, preview_id: int, bundle_path: str, *, passphrase: str, strategy: str = "merge_prefer_online", allow_conflicts: bool = True) -> Dict[str, Any]:
        raw = open(bundle_path, "rb").read()
        flag = "1" if allow_conflicts else "0"
        headers = {"Content-Type": "application/octet-stream", "X-Sync-Passphrase": passphrase}
        if self.bearer_token:
            headers["Authorization"] = f"Bearer {self.bearer_token}"
        req = urllib.request.Request(
            f"{self.base_url}/api/v1/sync/preview-sessions/{preview_id}/apply?strategy={urllib.parse.quote(strategy)}&allow_conflicts={flag}",
            data=raw,
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                d = json.loads(r.read().decode("utf-8"))
                d["http_status"] = r.status
                return d
        except urllib.error.HTTPError as err:
            d = json.loads(err.read().decode("utf-8"))
            d["http_status"] = err.code
            return d

    def set_cabinet_threshold_override(self, cabinet: str, threshold_c: float, *, reason: str = "") -> Dict[str, Any]:
        _, data = self._call_json(
            "/api/v1/ir/profiles/cabinet-overrides",
            method="POST",
            payload={"cabinet": cabinet, "threshold_c": threshold_c, "reason": reason},
        )
        return data

    def remove_cabinet_threshold_override(self, cabinet: str) -> Dict[str, Any]:
        _, data = self._call_json(
            "/api/v1/ir/profiles/cabinet-overrides",
            method="POST",
            payload={"cabinet": cabinet, "remove": True},
        )
        return data

    def list_cabinet_threshold_overrides(self) -> List[Dict[str, Any]]:
        code, data = self._call_json("/api/v1/ir/profiles/cabinet-overrides")
        if code != 200:
            raise RuntimeError(f"List cabinet overrides failed: HTTP {code}")
        return list(data.get("items", []))

    def resume_chunked_backup(self, archive_path: str, *, patch_parts: Optional[Dict[int, bytes]] = None, inspect_only: bool = False) -> Dict[str, Any]:
        import base64
        arc_b64 = base64.b64encode(open(archive_path, "rb").read()).decode("ascii")
        patches_b64 = {str(k): base64.b64encode(v).decode("ascii") for k, v in (patch_parts or {}).items()}
        _, data = self._call_json(
            "/api/v1/backup/resume-chunked",
            method="POST",
            payload={"archive_b64": arc_b64, "patch_parts": patches_b64, "inspect_only": inspect_only},
        )
        return data

    # ---------- v4.2.0 联邦主备评分、台账质量体检与托盘动作清单 ----------

    def get_federation_failover_plan(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/federation/failover-plan")
        if code != 200:
            raise RuntimeError(f"Failover plan failed: HTTP {code}")
        return data

    def get_ledger_quality_audit(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/cameras/quality-audit")
        if code != 200:
            raise RuntimeError(f"Quality audit failed: HTTP {code}")
        return data

    def list_tray_actions(self) -> List[Dict[str, Any]]:
        code, data = self._call_json("/api/v1/system/tray-actions")
        if code != 200:
            raise RuntimeError(f"Tray actions failed: HTTP {code}")
        return list(data.get("actions", []))

    # ---------- v4.3.0 质量修复导出、故障转移历史与迁移查询 ----------

    def export_quality_remediation_csv(self, output_path: str) -> str:
        code, _, raw = self._call("/api/v1/cameras/quality-remediation?format=csv")
        if code != 200:
            raise RuntimeError(f"Remediation CSV export failed: HTTP {code}")
        with open(output_path, "wb") as f:
            f.write(raw)
        return output_path

    def list_failover_events(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/federation/failover-events")
        if code != 200:
            raise RuntimeError(f"Failover events failed: HTTP {code}")
        return data

    def evaluate_failover(self, *, force: bool = False) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/federation/failover-evaluate", method="POST", payload={"force": force})
        return data

    def get_migrations_status(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/system/migrations")
        if code != 200:
            raise RuntimeError(f"Migrations status failed: HTTP {code}")
        return data

    # ---------- v4.4.0 质量补录入库、联邦同步趋势与分卷续传状态 ----------

    def apply_quality_remediation_drafts(self, *, dry_run: bool = False) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/cameras/quality-remediation/apply", method="POST", payload={"dry_run": dry_run})
        return data

    def get_federation_sync_trends(self, *, limit: int = 30) -> Dict[str, Any]:
        code, data = self._call_json(f"/api/v1/federation/sync/trends?limit={limit}")
        if code != 200:
            raise RuntimeError(f"Federation sync trends failed: HTTP {code}")
        return data

    def list_chunk_resume_states(self, *, limit: int = 30) -> Dict[str, Any]:
        code, data = self._call_json(f"/api/v1/backup/resume-states?limit={limit}")
        if code != 200:
            raise RuntimeError(f"Chunk resume states failed: HTTP {code}")
        return data

    def get_capabilities_matrix(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/system/capabilities-matrix")
        if code != 200:
            raise RuntimeError(f"Capabilities matrix failed: HTTP {code}")
        return data

    # ---------- v4.5.0 扩展字段校验规则与联邦快照对比 ----------

    def list_field_rules(self) -> List[Dict[str, Any]]:
        code, data = self._call_json("/api/v1/cameras/field-rules")
        if code != 200:
            raise RuntimeError(f"List field rules failed: HTTP {code}")
        return list(data.get("items", []))

    def upsert_field_rule(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/cameras/field-rules", method="POST", payload=payload)
        return data

    def validate_ledger_field_rules(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/cameras/field-rules/validate")
        if code != 200:
            raise RuntimeError(f"Validate field rules failed: HTTP {code}")
        return data

    def diff_federation_snapshots(self, *, base_id: Optional[int] = None, target_id: Optional[int] = None) -> Dict[str, Any]:
        qs = ""
        if base_id is not None and target_id is not None:
            qs = f"?base_id={base_id}&target_id={target_id}"
        code, data = self._call_json(f"/api/v1/federation/sync/diff{qs}")
        if code != 200:
            raise RuntimeError(f"Federation diff failed: HTTP {code}")
        return data

    # ---------- v4.6.0 字段规则修复、联邦差异简报与合规总览 ----------

    def apply_field_rule_defaults(self, *, dry_run: bool = False) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/cameras/field-rules/remediate", method="POST", payload={"dry_run": dry_run})
        return data

    def fetch_federation_diff_report(self, *, base_id: Optional[int] = None, target_id: Optional[int] = None, fmt: str = "markdown") -> Any:
        params = [f"format={urllib.parse.quote(fmt)}"]
        if base_id is not None and target_id is not None:
            params.extend([f"base_id={base_id}", f"target_id={target_id}"])
        code, _, raw = self._call(f"/api/v1/federation/sync/diff/report?{'&'.join(params)}")
        if code != 200:
            raise RuntimeError(f"Federation diff report failed: HTTP {code}")
        return json.loads(raw.decode("utf-8")) if fmt == "json" else raw

    def get_compliance_summary(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/system/compliance-summary")
        if code != 200:
            raise RuntimeError(f"Compliance summary failed: HTTP {code}")
        return data

    # ---------- v4.7.0 规则删除、全景治理快照与里程碑汇总 ----------

    def delete_field_rule(self, rule_id: int) -> Dict[str, Any]:
        _, data = self._call_json(f"/api/v1/cameras/field-rules/{rule_id}", method="DELETE")
        return data

    def get_governance_snapshot(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/system/governance-snapshot")
        if code != 200:
            raise RuntimeError(f"Governance snapshot failed: HTTP {code}")
        return data

    def get_milestone_summary(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/system/milestones")
        if code != 200:
            raise RuntimeError(f"Milestone summary failed: HTTP {code}")
        return data

    def get_mcp_health(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/mcp/health")
        if code != 200:
            raise RuntimeError(f"MCP health failed: HTTP {code}")
        return data

    # ---------- v4.8.0 Grafana v4 仪表盘与告警 SLA 超时升级 ----------

    def fetch_grafana_dashboard_v4(self, *, datasource_uid: str = "prometheus-ops") -> Dict[str, Any]:
        code, data = self._call_json(f"/api/v1/observability/grafana/dashboard-v4?datasource_uid={urllib.parse.quote(datasource_uid)}")
        if code != 200:
            raise RuntimeError(f"Grafana v4 dashboard failed: HTTP {code}")
        return data

    def list_escalation_rules(self) -> List[Dict[str, Any]]:
        code, data = self._call_json("/api/v1/alerts/escalation/rules")
        if code != 200:
            raise RuntimeError(f"List escalation rules failed: HTTP {code}")
        return list(data.get("items", []))

    def upsert_escalation_rule(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/alerts/escalation/rules", method="POST", payload=payload)
        return data

    def evaluate_alert_escalations(self, *, dry_run: bool = False, now_epoch: Optional[float] = None) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"dry_run": dry_run}
        if now_epoch is not None:
            payload["now_epoch"] = now_epoch
        _, data = self._call_json("/api/v1/alerts/escalation/evaluate", method="POST", payload=payload)
        return data

    def list_escalation_logs(self, *, limit: int = 50) -> List[Dict[str, Any]]:
        code, data = self._call_json(f"/api/v1/alerts/escalation/logs?limit={limit}")
        if code != 200:
            raise RuntimeError(f"List escalation logs failed: HTTP {code}")
        return list(data.get("items", []))

    # ---------- v4.9.0 SLA 升级调度器与 Alertmanager v4 规则导出 ----------

    def get_escalation_scheduler(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/alerts/escalation/scheduler")
        if code != 200:
            raise RuntimeError(f"Escalation scheduler query failed: HTTP {code}")
        return data

    def configure_escalation_scheduler(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/alerts/escalation/scheduler", method="POST", payload=payload)
        return data

    def fetch_alertmanager_rules_v4(self, *, fmt: str = "yaml") -> Any:
        code, _, raw = self._call(f"/api/v1/observability/alertmanager/rules-v4?format={urllib.parse.quote(fmt)}")
        if code != 200:
            raise RuntimeError(f"Alertmanager rules v4 failed: HTTP {code}")
        return json.loads(raw.decode("utf-8")) if fmt == "json" else raw.decode("utf-8")

    # ---------- v5.0.0 可观测性一键部署包与摄像头全生命周期时间线 ----------

    def export_observability_stack_zip(self, output_path: str, *, ops_target: str = "host.docker.internal:8765") -> Dict[str, Any]:
        qs = f"?ops_target={urllib.parse.quote(ops_target)}"
        code, hdrs, raw = self._call(f"/api/v1/observability/stack-bundle{qs}")
        if code != 200:
            raise RuntimeError(f"Observability stack export failed: HTTP {code}")
        with open(output_path, "wb") as f:
            f.write(raw)
        return {
            "ok": True,
            "path": output_path,
            "size_bytes": len(raw),
            "bundle_sha256": hdrs.get("x-bundle-sha256", ""),
            "file_count": int(hdrs.get("x-bundle-files", "0") or 0),
        }

    def get_camera_lifecycle_timeline(self, camera_id: int, *, limit: int = 50, event_type: Optional[str] = None) -> Dict[str, Any]:
        params = {"limit": int(limit)}
        if event_type is not None:
            params["event_type"] = event_type
        code, data = self._call_json(f"/api/v1/cameras/{int(camera_id)}/timeline?" + urllib.parse.urlencode(params))
        data["http_status"] = code
        return data

    def fetch_camera_timeline(self, camera_id: int, limit: int, event_type: Optional[str] = None) -> Dict[str, Any]:
        from camera_lifecycle_timeline import TIMELINE_EVENT_TYPES
        if (type(camera_id) is not int or not 1 <= camera_id <= 2**63 - 1
                or type(limit) is not int or not 1 <= limit <= 200
                or (event_type is not None and event_type not in TIMELINE_EVENT_TYPES)):
            raise ValueError("生命周期查询参数无效。")
        data = self.get_camera_lifecycle_timeline(camera_id, limit=limit, event_type=event_type)
        if data["http_status"] == 404:
            raise LookupError("点位已不存在，请刷新台账。")
        if data["http_status"] != 200:
            raise RuntimeError(f"读取生命周期失败（HTTP {data['http_status']}）。")
        camera, events = data.get("camera"), data.get("timeline")
        counts = data.get("counts")
        if (data.get("ok") is not True or not isinstance(camera, dict) or camera.get("id") != camera_id
                or any(not isinstance(camera.get(key), str) for key in ("cabinet", "channel_no", "camera_name"))
                or not isinstance(events, list) or len(events) > limit or not isinstance(counts, dict)
                or counts.get("timeline_events") != len(events)):
            raise ValueError("生命周期响应格式无效。")
        for event in events:
            if (not isinstance(event, dict) or event.get("event_type") not in TIMELINE_EVENT_TYPES
                    or (event_type is not None and event.get("event_type") != event_type)
                    or any(not isinstance(event.get(key), str) for key in ("ts", "severity", "summary"))
                    or type(event.get("ref_id")) is not int or event["ref_id"] < 1
                    or not isinstance(event.get("detail"), dict)):
                raise ValueError("生命周期事件格式无效。")
            kind, detail = event["event_type"], event["detail"]
            if (kind == "ir_sample" and (detail.get("cabinet") != camera["cabinet"] or detail.get("camera_name") != camera["camera_name"])
                    or kind in ("alert_ticket", "sla_escalation") and (detail.get("cabinet") != camera["cabinet"] or detail.get("camera_name") not in ("", camera["camera_name"]))
                    or kind == "maintenance_window" and detail.get("cabinet") != camera["cabinet"]
                    or kind == "ledger_revision" and detail.get("camera_id") != camera_id):
                raise ValueError("生命周期包含不匹配的事件。")
        return data

    # ---------- v5.1.0 值班排班路由与固件/配置基线巡检 ----------

    def list_oncall_shifts(self, *, at_hour: Optional[int] = None) -> Dict[str, Any]:
        qs = f"?hour={int(at_hour)}" if at_hour is not None else ""
        code, data = self._call_json(f"/api/v1/oncall/shifts{qs}")
        if code != 200:
            raise RuntimeError(f"List oncall shifts failed: HTTP {code}")
        return data

    def upsert_oncall_shift(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/oncall/shifts", method="POST", payload=payload)
        return data

    def delete_oncall_shift(self, shift_id: int) -> Dict[str, Any]:
        _, data = self._call_json(f"/api/v1/oncall/shifts/{int(shift_id)}", method="DELETE")
        return data

    def get_firmware_audit_report(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/cameras/firmware-audit")
        if code != 200:
            raise RuntimeError(f"Firmware audit query failed: HTTP {code}")
        return data

    def record_camera_firmware_batch(self, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/cameras/firmware-audit", method="POST", payload={"items": items})
        return data

    def export_firmware_audit_csv(self, output_path: str) -> str:
        code, _, raw = self._call("/api/v1/cameras/firmware-audit/export/csv")
        if code != 200:
            raise RuntimeError(f"Firmware audit CSV export failed: HTTP {code}")
        with open(output_path, "wb") as f:
            f.write(raw)
        return output_path

    # ---------- v5.2.0 值班外发路由与固件漂移工单/整改计划 ----------

    def get_oncall_route_preview(self, *, at_hour: Optional[int] = None, severity: str = "warning") -> Dict[str, Any]:
        params = [f"severity={urllib.parse.quote(severity)}"]
        if at_hour is not None:
            params.append(f"hour={int(at_hour)}")
        code, data = self._call_json(f"/api/v1/oncall/route-preview?{'&'.join(params)}")
        if code != 200:
            raise RuntimeError(f"Oncall route preview failed: HTTP {code}")
        return data

    def dispatch_oncall_routed_alert(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/oncall/dispatch", method="POST", payload=payload)
        return data

    def create_firmware_drift_tickets(self, *, dry_run: bool = False) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/cameras/firmware-audit/tickets", method="POST", payload={"dry_run": dry_run})
        return data

    def get_firmware_upgrade_plan(self, *, fmt: str = "json") -> Any:
        code, _, raw = self._call(f"/api/v1/cameras/firmware-audit/upgrade-plan?format={urllib.parse.quote(fmt)}")
        if code != 200:
            raise RuntimeError(f"Firmware upgrade plan failed: HTTP {code}")
        return json.loads(raw.decode("utf-8")) if fmt == "json" else raw.decode("utf-8")

    # ---------- v5.3.0 固件计划转检修窗口、值班汇总与桌面标签页清单 ----------

    def schedule_firmware_maintenance(self, *, cabinet: Optional[str] = None, auto_silence: bool = True, dry_run: bool = False) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"auto_silence": auto_silence, "dry_run": dry_run}
        if cabinet:
            payload["cabinet"] = cabinet
        _, data = self._call_json("/api/v1/cameras/firmware-audit/schedule-maintenance", method="POST", payload=payload)
        return data

    def get_oncall_summary(self, *, at_hour: Optional[int] = None) -> Dict[str, Any]:
        qs = f"?hour={int(at_hour)}" if at_hour is not None else ""
        code, data = self._call_json(f"/api/v1/oncall/summary{qs}")
        if code != 200:
            raise RuntimeError(f"Oncall summary failed: HTTP {code}")
        return data

    def list_desktop_tabs(self) -> List[Dict[str, Any]]:
        code, data = self._call_json("/api/v1/system/desktop-tabs")
        if code != 200:
            raise RuntimeError(f"List desktop tabs failed: HTTP {code}")
        return list(data.get("tabs", []))

    # ---------- v5.4.0 报告归档检索与摄像头批量标签治理 ----------

    def create_report_archive(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/reports/archives", method="POST", payload=payload)
        return data

    def list_report_archives(self, *, report_type: Optional[str] = None, query: Optional[str] = None, limit: int = 30) -> List[Dict[str, Any]]:
        params = [f"limit={int(limit)}"]
        if report_type:
            params.append(f"report_type={urllib.parse.quote(report_type)}")
        if query:
            params.append(f"q={urllib.parse.quote(query)}")
        code, data = self._call_json(f"/api/v1/reports/archives?{'&'.join(params)}")
        if code != 200:
            raise RuntimeError(f"List report archives failed: HTTP {code}")
        return list(data.get("items", []))

    def get_report_archive(self, archive_id: int) -> Dict[str, Any]:
        code, data = self._call_json(f"/api/v1/reports/archives/{int(archive_id)}")
        data["http_status"] = code
        return data

    def batch_update_camera_tags(self, *, camera_ids: List[int], tags: List[str], mode: str = "add") -> Dict[str, Any]:
        _, data = self._call_json(
            "/api/v1/cameras/tags/batch",
            method="POST",
            payload={"camera_ids": camera_ids, "tags": tags, "mode": mode},
        )
        return data

    def list_camera_tags(self, *, tag_filter: Optional[str] = None) -> Dict[str, Any]:
        qs = f"?tag={urllib.parse.quote(tag_filter)}" if tag_filter else ""
        code, data = self._call_json(f"/api/v1/cameras/tags{qs}")
        if code != 200:
            raise RuntimeError(f"List camera tags failed: HTTP {code}")
        return data

    def probe_cameras_by_tag(self, tag: str, *, ports: Optional[List[int]] = None, timeout_sec: float = 0.1, apply_status: bool = False) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"timeout_sec": timeout_sec, "apply_status": apply_status}
        if ports:
            payload["ports"] = ports
        _, data = self._call_json(f"/api/v1/cameras/tags/{urllib.parse.quote(tag)}/probe", method="POST", payload=payload)
        return data

    def export_cameras_by_tag_csv(self, tag: str, output_path: str) -> str:
        code, _, raw = self._call(f"/api/v1/cameras/tags/{urllib.parse.quote(tag)}/export/csv")
        if code != 200:
            raise RuntimeError(f"Tag CSV export failed: HTTP {code}")
        with open(output_path, "wb") as f:
            f.write(raw)
        return output_path

    # ---------- v5.5.0 报告归档周期调度器、删除与 P400 终验总览 ----------

    def get_archive_scheduler(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/reports/archives/scheduler")
        if code != 200:
            raise RuntimeError(f"Archive scheduler status failed: HTTP {code}")
        return data

    def configure_archive_scheduler(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/reports/archives/scheduler", method="POST", payload=payload)
        return data

    def delete_report_archive(self, archive_id: int) -> Dict[str, Any]:
        _, data = self._call_json(f"/api/v1/reports/archives/{int(archive_id)}", method="DELETE")
        return data

    def get_p400_signoff(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/system/p400-signoff")
        if code != 200:
            raise RuntimeError(f"P400 signoff failed: HTTP {code}")
        return data

    # ---------- v5.6.0 Runbook 自动触发联动、屏柜 SLA/MTTR 与五调度器汇总 ----------

    def list_runbook_auto_triggers(self) -> List[Dict[str, Any]]:
        code, data = self._call_json("/api/v1/runbooks/auto-triggers")
        if code != 200:
            raise RuntimeError(f"List runbook auto triggers failed: HTTP {code}")
        return list(data.get("items", []))

    def upsert_runbook_auto_trigger(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/runbooks/auto-triggers", method="POST", payload=payload)
        return data

    def delete_runbook_auto_trigger(self, rule_id: int) -> Dict[str, Any]:
        _, data = self._call_json(f"/api/v1/runbooks/auto-triggers/{int(rule_id)}", method="DELETE")
        return data

    def evaluate_runbook_auto_triggers(self, *, dry_run: bool = False) -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/runbooks/auto-triggers/evaluate", method="POST", payload={"dry_run": dry_run})
        return data

    def get_cabinet_sla_report(self, *, fmt: str = "json") -> Any:
        code, _, raw = self._call(f"/api/v1/reports/cabinet-sla?format={urllib.parse.quote(fmt)}")
        if code != 200:
            raise RuntimeError(f"Cabinet SLA report failed: HTTP {code}")
        return json.loads(raw.decode("utf-8")) if fmt == "json" else raw

    def get_system_schedulers_overview(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/system/schedulers")
        if code != 200:
            raise RuntimeError(f"Schedulers overview failed: HTTP {code}")
        return data

    # ---------- v5.7.0 200 端点整百里程碑：调度器编排、周报/月报与统计签收 ----------

    def list_scheduler_profiles(self) -> List[Dict[str, Any]]:
        code, data = self._call_json("/api/v1/system/schedulers/profiles")
        if code != 200:
            raise RuntimeError(f"List scheduler profiles failed: HTTP {code}")
        return list(data.get("items", []))

    def apply_scheduler_profile(self, profile: str, *, dry_run: bool = False) -> Dict[str, Any]:
        _, data = self._call_json(
            "/api/v1/system/schedulers/apply-profile",
            method="POST",
            payload={"profile": profile, "dry_run": dry_run},
        )
        return data

    def batch_configure_schedulers(self, schedulers: Dict[str, Dict[str, Any]], *, dry_run: bool = False) -> Dict[str, Any]:
        _, data = self._call_json(
            "/api/v1/system/schedulers/batch",
            method="POST",
            payload={"schedulers": schedulers, "dry_run": dry_run},
        )
        return data

    def get_periodic_ops_report(self, *, period: str = "weekly", fmt: str = "json") -> Any:
        code, _, raw = self._call(f"/api/v1/reports/periodic?period={urllib.parse.quote(period)}&format={urllib.parse.quote(fmt)}")
        if code != 200:
            raise RuntimeError(f"Periodic ops report failed: HTTP {code}")
        return json.loads(raw.decode("utf-8")) if fmt == "json" else raw.decode("utf-8")

    def export_periodic_ops_markdown(self, period: str, output_path: str) -> str:
        if period not in ("weekly", "monthly"):
            raise ValueError("报告周期无效")
        report = self.get_periodic_ops_report(period=period, fmt="markdown")
        if not isinstance(report, str) or not report.strip():
            raise ValueError("报告内容为空")
        # Only replace a user-selected file after fetching and writing a complete report.
        dest = os.path.abspath(output_path)
        pending = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                             dir=os.path.dirname(dest), delete=False) as stream:
                pending = stream.name
                stream.write(report)
            os.replace(pending, dest)
            pending = None
        finally:
            if pending is not None:
                os.unlink(pending)
        return dest

    def archive_periodic_ops_report(self, *, period: str = "weekly") -> Dict[str, Any]:
        _, data = self._call_json("/api/v1/reports/periodic/archive", method="POST", payload={"period": period})
        return data

    def get_periodic_ops_summary(self, *, period: str = "weekly") -> Dict[str, Any]:
        code, data = self._call_json(f"/api/v1/reports/periodic/summary?period={urllib.parse.quote(period)}")
        if code != 200:
            raise RuntimeError(f"Periodic ops summary failed: HTTP {code}")
        return data

    def get_200_endpoints_signoff(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/system/200-endpoints-signoff")
        if code != 200:
            raise RuntimeError(f"200-endpoint signoff failed: HTTP {code}")
        return data

    def get_endpoints_stats(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/system/endpoints/stats")
        if code != 200:
            raise RuntimeError(f"Endpoints stats failed: HTTP {code}")
        return data

    def get_mcp_tools_catalog(self) -> Dict[str, Any]:
        code, data = self._call_json("/api/v1/mcp/tools/catalog")
        if code != 200:
            raise RuntimeError(f"MCP tools catalog failed: HTTP {code}")
        return data

    # ---------- 脱敏热备导出 ----------

    def export_sanitized_backup(self, output_zip_path: str, *, mask_ips: bool = True) -> Dict[str, Any]:
        flag = "1" if mask_ips else "0"
        code, hdrs, raw = self._call(f"/api/v1/backup/export?mask_ips={flag}", method="POST")
        if code != 200:
            err = json.loads(raw.decode("utf-8")) if raw else {}
            err["http_status"] = code
            return err
        with open(output_zip_path, "wb") as f:
            f.write(raw)
        return {
            "ok": True,
            "http_status": code,
            "path": output_zip_path,
            "size_bytes": len(raw),
            "sha256": hdrs.get("x-backup-sha256", ""),
        }


# ==============================================================================
# PySide6 桌面组件（延迟导入，保障 CI 无头环境零依赖导入）
# ==============================================================================
try:
    from PySide6.QtCore import Qt, QTimer, Signal
    from desktop.ir_history_view import CameraIrHistoryDialog
    from desktop.camera_timeline_view import CameraTimelineDialog
    from desktop.ui_layout import FlowLayout, prepare_table, place_window, scroll_page
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import (
        QComboBox,
        QDialog,
        QDialogButtonBox,
        QDoubleSpinBox,
        QFileDialog,
        QFormLayout,
        QInputDialog,
        QLabel,
        QLineEdit,
        QMessageBox,
        QPushButton,
        QSpinBox,
        QTableWidget,
        QTableWidgetItem,
        QTextEdit,
        QVBoxLayout,
        QWidget,
    )

    class AdminLoginDialog(QDialog):
        """管理员鉴权登录弹窗（解锁写操作、批量导入与脱敏备份导出）"""

        def __init__(self, controller: OpsWorkbenchController, parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self.controller = controller
            self.setWindowTitle("管理员身份验证")
            self.resize(360, 170)
            layout = QVBoxLayout(self)
            form = QFormLayout()
            self.username_edit = QLineEdit("admin")
            self.password_edit = QLineEdit()
            self.password_edit.setEchoMode(QLineEdit.Password)
            self.password_edit.setPlaceholderText("请输入本机设置的密码")
            form.addRow("管理员账号:", self.username_edit)
            form.addRow("登录密码:", self.password_edit)
            layout.addLayout(form)

            buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            buttons.accepted.connect(self._attempt_login)
            buttons.rejected.connect(self.reject)
            layout.addWidget(buttons)
            place_window(self, preferred=(400, 180))

        def _attempt_login(self) -> None:
            ok = self.controller.admin_login(self.username_edit.text().strip(), self.password_edit.text())
            if ok:
                self.accept()
            else:
                QMessageBox.warning(self, "认证失败", "账号或密码错误，请重试。")

    class CameraCaptureDialog(QDialog):
        """One-shot real device capture; credentials never persist to app configuration."""

        def __init__(self, controller: OpsWorkbenchController, cameras: List[Dict[str, Any]],
                     parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self.controller = controller
            self._pending = None
            self._timer = QTimer(self)
            self._timer.setInterval(100)
            self._timer.timeout.connect(self._poll_result)
            self.setWindowTitle("真实相机抓图与测温")
            layout = QVBoxLayout(self)
            info = QLabel("从台账选择已授权的现场相机。密码仅用于本次请求；抓图可能写入测温和告警记录。")
            info.setWordWrap(True)
            layout.addWidget(info)
            self.fields = QWidget(self)
            form = QFormLayout(self.fields)
            form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            self.camera = QComboBox()
            self.camera.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            self.camera.setMinimumContentsLength(18)
            self.camera.addItem("请选择台账设备", None)
            for cam in cameras:
                if type(cam.get("id")) is int and cam["id"] > 0:
                    self.camera.addItem(f"{cam['id']} · {cam.get('camera_name', '')} · {cam.get('ip_address', '')} · {cam.get('channel_no', '')}", cam["id"])
            self.driver = QComboBox()
            self.driver.addItem("请选择驱动", None)
            for key, label in CAMERA_CAPTURE_DRIVERS.items():
                self.driver.addItem(label, key)
            self.username = QLineEdit()
            self.username.setMaxLength(256)
            self.password = QLineEdit()
            self.password.setMaxLength(256)
            self.password.setEchoMode(QLineEdit.Password)
            self.auth_mode = QComboBox()
            self.auth_mode.addItem("Digest（默认）", "digest")
            self.auth_mode.addItem("Basic（仅旧设备；明文 HTTP）", "basic")
            self.http_port = QSpinBox()
            self.http_port.setRange(1, 65535)
            self.http_port.setValue(80)
            self.rtsp_port = QSpinBox()
            self.rtsp_port.setRange(1, 65535)
            self.rtsp_port.setValue(554)
            self.thermal_channel = QSpinBox()
            self.thermal_channel.setRange(1, 999)
            self.thermal_channel.setValue(2)
            self.timeout = QDoubleSpinBox()
            self.timeout.setRange(0.2, 10.0)
            self.timeout.setDecimals(1)
            self.timeout.setValue(3.0)
            self.timeout.setSuffix(" 秒")
            self.rtsp_profile = QComboBox()
            for name, desc in (("hikvision", "海康"), ("dahua", "大华"), ("legacy", "旧版通道路径")):
                self.rtsp_profile.addItem(desc, name)
            self.rtsp_stream = QComboBox()
            self.rtsp_stream.addItem("主码流", 0)
            self.rtsp_stream.addItem("子码流", 1)
            self.retries = QSpinBox()
            self.retries.setRange(0, 2)
            self.retries.setValue(1)
            self.delay = QDoubleSpinBox()
            self.delay.setRange(0.0, 1.0)
            self.delay.setDecimals(2)
            self.delay.setSingleStep(0.25)
            self.delay.setValue(0.25)
            self.delay.setSuffix(" 秒")
            for label, field in (
                ("台账设备", self.camera), ("抓图驱动", self.driver),
                ("相机账号", self.username), ("相机密码", self.password),
                ("HTTP 认证", self.auth_mode), ("HTTP 端口", self.http_port),
                ("海康测温通道", self.thermal_channel), ("单次超时", self.timeout),
                ("RTSP 端口", self.rtsp_port), ("RTSP 路径", self.rtsp_profile),
                ("RTSP 码流", self.rtsp_stream), ("RTSP 额外重试", self.retries),
                ("RTSP 重试间隔", self.delay),
            ):
                form.addRow(label, field)
            layout.addWidget(scroll_page(self.fields), 1)
            self.result = QLabel("请选择设备和驱动。")
            self.result.setTextFormat(Qt.PlainText)
            self.result.setWordWrap(True)
            layout.addWidget(self.result)
            buttons = FlowLayout()
            self.run_button = QPushButton("开始真实抓图")
            self.run_button.setAutoDefault(False)
            self.close_button = QPushButton("关闭")
            self.close_button.setAutoDefault(False)
            self.run_button.clicked.connect(self._start_capture)
            self.close_button.clicked.connect(self.reject)
            self.driver.currentIndexChanged.connect(self._update_controls)
            self.camera.currentIndexChanged.connect(self._update_controls)

            buttons.addWidget(self.run_button)
            buttons.addWidget(self.close_button)
            layout.addLayout(buttons)
            self._update_controls()
            place_window(self, preferred=(600, 700))

        def _update_controls(self) -> None:
            driver = self.driver.currentData()
            is_http = driver in ("hikvision_isapi", "dahua_http")
            is_rtsp = driver == "rtsp_ffmpeg"
            for field in (self.auth_mode, self.http_port):
                field.setEnabled(is_http)
            self.thermal_channel.setEnabled(driver == "hikvision_isapi")
            for field in (self.rtsp_port, self.rtsp_profile, self.rtsp_stream, self.retries, self.delay):
                field.setEnabled(is_rtsp)
            self.run_button.setEnabled(self._pending is None and self.camera.currentData() is not None and driver in CAMERA_CAPTURE_DRIVERS)

        def _start_capture(self) -> None:
            if self._pending is not None:
                return
            camera_id, driver = self.camera.currentData(), self.driver.currentData()
            if (type(camera_id) is not int or driver not in CAMERA_CAPTURE_DRIVERS
                    or not local_capture_origin(self.controller.base_url)
                    or not self.controller.is_admin_authenticated
                    or self.controller.logged_in_role not in ("admin", "operator")):
                self.result.setText("请选择设备与驱动，并使用本地运维员或管理员会话。")
                return
            if self.password.text() and not self.username.text():
                self.result.setText("填写密码时必须提供相机账号。")
                return
            warning = "确认设备已获授权？本次可能产生抓图快照、测温记录或告警。"
            if driver == "rtsp_ffmpeg":
                warning += "\nRTSP 依赖本机 FFmpeg；设备凭据可能出现在本机子进程参数中。"
            elif self.auth_mode.currentData() == "basic":
                warning += "\nBasic HTTP 会在相机链路上使用未加密凭据，请仅在隔离网络内使用。"
            if QMessageBox.question(self, "确认真实抓图", warning,
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            options = {
                "driver": driver, "username": self.username.text(), "password": self.password.text(),
                "http_port": self.http_port.value(), "rtsp_port": self.rtsp_port.value(),
                "timeout_sec": self.timeout.value(), "auth_mode": self.auth_mode.currentData(),
                "rtsp_profile": self.rtsp_profile.currentData(), "rtsp_stream": self.rtsp_stream.currentData(),
                "max_retries": self.retries.value() if driver == "rtsp_ffmpeg" else 0,
                "retry_delay_sec": self.delay.value(), "thermal_channel": self.thermal_channel.value(),
            }
            # Capture immutable session credentials; never read or mutate GUI widgets in the worker.
            session = OpsWorkbenchController(self.controller.base_url)
            session.bearer_token = self.controller.bearer_token
            messages = queue.Queue(maxsize=1)
            self._pending = messages
            self.password.clear()
            self.fields.setEnabled(False)
            self.run_button.setEnabled(False)
            self.close_button.setEnabled(False)
            self.result.setText("抓图进行中… 请等待结果，超时后先核实状态，不要重复提交。")
            def run():
                try:
                    reply = session.run_ir_capture(camera_id, **options)
                    summary = camera_capture_result_summary(reply, camera_id, driver)
                except Exception:
                    summary = "抓图请求结果未确认；请核实设备状态、日志与测温历史，不要立即重复提交。"
                finally:
                    options.clear()
                    session.bearer_token = None
                messages.put(summary)
            try:
                threading.Thread(target=run, daemon=True, name="camera-capture-once").start()
            except RuntimeError:
                options.clear()
                session.bearer_token = None
                self._pending = None
                self.fields.setEnabled(True)
                self.close_button.setEnabled(True)
                self._update_controls()
                self.result.setText("无法启动抓图任务，未提交请求。")
                return
            self._timer.start()

        def _poll_result(self) -> None:
            if self._pending is None:
                return
            try:
                result = self._pending.get_nowait()
            except queue.Empty:
                return
            self._timer.stop()
            self._pending = None
            self.result.setText(result)
            self.fields.setEnabled(True)
            self.close_button.setEnabled(True)
            self._update_controls()

        def reject(self) -> None:
            if self._pending is None:
                self.password.clear()
                super().reject()

        def closeEvent(self, event) -> None:
            if self._pending is not None:
                event.ignore()
                return
            self.password.clear()
            super().closeEvent(event)


    def open_real_capture_dialog(controller: OpsWorkbenchController, parent: QWidget) -> None:
        if not local_capture_origin(controller.base_url):
            QMessageBox.warning(parent, "真实抓图不可用", "相机凭据仅可提交到本机回环服务。")
            return
        if not controller.is_admin_authenticated:
            if AdminLoginDialog(controller, parent).exec() != QDialog.Accepted:
                return
        if controller.logged_in_role not in ("admin", "operator"):
            QMessageBox.warning(parent, "权限不足", "真实抓图需要运维员或管理员权限。")
            return
        try:
            cameras = controller.list_cameras()
        except Exception:
            QMessageBox.warning(parent, "台账加载失败", "请检查本机服务与连接状态。")
            return
        dialog = CameraCaptureDialog(controller, cameras, parent)
        dialog.exec()
        dialog.deleteLater()


    class Top5InfraredHotspotCard(QWidget):
        """Tab 1: Top-5 红外测温热点告警卡片 + 一键导出监控配置"""

        def __init__(self, controller: OpsWorkbenchController, parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self.controller = controller
            self._init_ui()

        def _init_ui(self) -> None:
            layout = QVBoxLayout(self)
            header_bar = FlowLayout()
            title = QLabel("红外测温 Top-5 热点告警")
            title_font = title.font()
            title_font.setBold(True)
            title.setFont(title_font)
            header_bar.addWidget(title)


            btn_refresh = QPushButton("刷新热点")
            btn_refresh.clicked.connect(self.refresh_data)
            btn_export = QPushButton("导出 Grafana / Alertmanager")
            btn_export.clicked.connect(self._export_observability)
            header_bar.addWidget(btn_refresh)
            header_bar.addWidget(btn_export)
            layout.addLayout(header_bar)

            self.table = QTableWidget(0, 5)
            self.table.setHorizontalHeaderLabels(["排名", "汇集屏柜", "摄像头名称", "最高温 (°C)", "超限差值"])
            self.table.setEditTriggers(QTableWidget.NoEditTriggers)
            prepare_table(self.table)
            layout.addWidget(self.table)

        def refresh_data(self) -> None:
            try:
                cards = self.controller.fetch_top5_hotspot_cards()
            except Exception as exc:
                QMessageBox.warning(self, "刷新失败", str(exc))
                return

            self.table.setRowCount(len(cards))
            for r, c in enumerate(cards):
                vals = [f"#{c.rank}", c.cabinet, c.camera_name, f"{c.max_temp_c:.1f}", f"{c.delta_c:+.1f}°C"]
                color = QColor("#D32F2F") if c.severity == "critical" else (QColor("#E65100") if c.severity == "warning" else QColor("#2E7D32"))
                for col, text in enumerate(vals):
                    item = QTableWidgetItem(text)
                    item.setTextAlignment(Qt.AlignCenter)
                    if col in (3, 4):
                        item.setForeground(color)
                    self.table.setItem(r, col, item)

        def _export_observability(self) -> None:
            target_dir = QFileDialog.getExistingDirectory(self, "选择 Grafana / Alertmanager 配置导出目录")
            if not target_dir:
                return
            try:
                paths = self.controller.export_observability_bundle(target_dir)
                QMessageBox.information(
                    self,
                    "导出完成",
                    f"已导出：\n1. {paths['alertmanager_yaml']}\n2. {paths['grafana_json']}",
                )
            except Exception as exc:
                QMessageBox.critical(self, "导出失败", str(exc))

    class CameraLedgerWidget(QWidget):
        ticket_scope_requested = Signal(object)
        """Tab 2: 摄像头台账管理（汇集屏柜/通道号/状态筛选、单条新增/软删除、模板下载与 Excel/CSV 导入）"""

        def __init__(self, controller: OpsWorkbenchController, parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self.controller = controller
            self._init_ui()

        def _init_ui(self) -> None:
            layout = QVBoxLayout(self)
            bar = FlowLayout()
            self.cabinet_input = QLineEdit()
            self.cabinet_input.setPlaceholderText("按汇集屏柜过滤 (如 A1)")
            self.keyword_input = QLineEdit()
            self.keyword_input.setPlaceholderText("名称 / IP / 通道 / 屏柜")
            self.keyword_input.setMaxLength(128)
            self.status_combo = QComboBox()
            self.status_combo.addItems(["全部状态", "online", "offline"])
            btn_query = QPushButton("查询")
            btn_add = QPushButton("新增点位")
            btn_del = QPushButton("软删除选中")
            self.batch_edit_button = QPushButton("批量编辑")
            self.batch_undo_button = QPushButton("撤销最近批次")
            self.batch_undo_button.setEnabled(False)
            self._last_batch_id = None
            btn_tpl = QPushButton("导出模板(备注置尾)")
            btn_imp = QPushButton("导入 Excel / CSV")
            self.history_button = QPushButton("测温历史")
            self.history_button.setEnabled(False)
            self.history_button.clicked.connect(self._open_ir_history)
            self.timeline_button = QPushButton("生命周期")
            self.timeline_button.setEnabled(False)
            self.timeline_button.clicked.connect(self._open_timeline)
            self.tickets_button = QPushButton("关联工单")
            self.tickets_button.setEnabled(False)
            self.tickets_button.clicked.connect(self._open_related_tickets)

            btn_query.clicked.connect(self.refresh_table)
            self.keyword_input.returnPressed.connect(self.refresh_table)
            self.cabinet_input.returnPressed.connect(self.refresh_table)
            btn_add.clicked.connect(self._open_add_dialog)
            btn_del.clicked.connect(self._delete_selected)
            self.batch_edit_button.clicked.connect(self._edit_batch)
            self.batch_undo_button.clicked.connect(self._undo_batch)
            btn_tpl.clicked.connect(self._export_template)
            btn_imp.clicked.connect(self._import_ledger)

            for w in (self.cabinet_input, self.keyword_input, self.status_combo, btn_query, btn_add, btn_del, self.batch_edit_button, self.batch_undo_button, btn_tpl, btn_imp, self.history_button, self.timeline_button, self.tickets_button):
                bar.addWidget(w)
            layout.addLayout(bar)

            self.table = QTableWidget(0, 7)
            self.table.setHorizontalHeaderLabels(["ID", "汇集屏柜", "通道号", "摄像头名称", "IP地址", "在线状态", "备注"])
            self.table.setSelectionBehavior(QTableWidget.SelectRows)
            self.table.setSelectionMode(QTableWidget.ExtendedSelection)
            self.table.itemSelectionChanged.connect(self._sync_history_buttons)
            self.table.setEditTriggers(QTableWidget.NoEditTriggers)
            prepare_table(self.table)
            layout.addWidget(self.table)
            nav = FlowLayout()
            self.page_size_combo = QComboBox()
            self.page_size_combo.addItems(["50", "100", "200", "500"])
            self.page_size_combo.setCurrentText("100")
            self.prev_button = QPushButton("上一页")
            self.next_button = QPushButton("下一页")
            self.page_label = QLabel("尚未加载")
            self.page_label.setToolTip("按当前台账实时查询；修改数据后可重新查询第一页。")
            self._cursor_stack = [0]
            self._next_after_id = None
            self._applied_filters = (None, None, None, 100)
            self.prev_button.setEnabled(False)
            self.next_button.setEnabled(False)
            for w in (QLabel("每页条数"), self.page_size_combo, self.prev_button, self.next_button, self.page_label):
                nav.addWidget(w)
            layout.addLayout(nav)
            self.prev_button.clicked.connect(self._previous_page)
            self.next_button.clicked.connect(self._next_page)
            self.page_size_combo.currentIndexChanged.connect(self.refresh_table)

        def _ensure_admin(self) -> bool:
            if self.controller.is_admin_authenticated:
                return True
            dlg = AdminLoginDialog(self.controller, self)
            return dlg.exec() == QDialog.Accepted

        def refresh_table(self) -> None:
            cabinet = self.cabinet_input.text().strip() or None
            status_val = self.status_combo.currentText()
            status = None if status_val == "全部状态" else status_val
            filters = (cabinet, status, self.keyword_input.text().strip() or None,
                       int(self.page_size_combo.currentText()))
            self._load_page([0], filters)

        def _previous_page(self) -> None:
            if len(self._cursor_stack) > 1:
                self._load_page(self._cursor_stack[:-1], self._applied_filters)

        def _next_page(self) -> None:
            if self._next_after_id is not None:
                self._load_page([*self._cursor_stack, self._next_after_id], self._applied_filters)

        def _load_page(self, cursor_stack, filters) -> None:
            cabinet, status, keyword, limit = filters
            try:
                page = self.controller.list_cameras_page(cabinet, status, keyword, limit, cursor_stack[-1])
                rows = page["items"]
            except Exception as exc:
                QMessageBox.warning(self, "加载失败", str(exc))
                return
            self.table.setUpdatesEnabled(False)
            try:
                self.table.clearSelection()
                self.table.setCurrentCell(-1, -1)
                self.table.setRowCount(0)
                self.table.setRowCount(len(rows))
                for r, item in enumerate(rows):
                    vals = [item["id"], item["cabinet"], item["channel_no"],
                            item["camera_name"], item["ip_address"], item["status"], item.get("remark", "")]
                    for c, value in enumerate(vals):
                        self.table.setItem(r, c, QTableWidgetItem(str(value) if value is not None else ""))
            finally:
                self.table.setUpdatesEnabled(True)
            self._cursor_stack = cursor_stack
            self._applied_filters = filters
            self._next_after_id = page["next_after_id"]
            self.prev_button.setEnabled(len(cursor_stack) > 1)
            self.next_button.setEnabled(page["has_more"])
            self.page_label.setText(f"第 {len(cursor_stack)} 页 · 本页 {len(rows)} 条 · 共 {page['total']} 条")

        def _open_add_dialog(self) -> None:
            if not self._ensure_admin():
                return
            dlg = QDialog(self)
            dlg.setWindowTitle("新增摄像头台账")
            form = QFormLayout(dlg)
            e_cab = QLineEdit("A1-汇集屏柜")
            e_ch = QLineEdit("CH-10")
            e_name = QLineEdit()
            e_ip = QLineEdit("192.168.10.")
            e_stat = QComboBox()
            e_stat.addItems(["online", "offline"])
            e_rem = QLineEdit()
            for lbl, w in (("汇集屏柜:", e_cab), ("通道号:", e_ch), ("摄像头名称:", e_name), ("IP地址:", e_ip), ("状态:", e_stat), ("备注:", e_rem)):
                form.addRow(lbl, w)
            btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            btns.accepted.connect(dlg.accept)
            btns.rejected.connect(dlg.reject)
            form.addRow(btns)
            if dlg.exec() == QDialog.Accepted:
                res = self.controller.create_camera({
                    "cabinet": e_cab.text().strip(),
                    "channel_no": e_ch.text().strip(),
                    "camera_name": e_name.text().strip(),
                    "ip_address": e_ip.text().strip(),
                    "status": e_stat.currentText(),
                    "remark": e_rem.text().strip(),
                })
                if res.get("http_status") == 201:
                    self.refresh_table()
                else:
                    QMessageBox.warning(self, "新增失败", json.dumps(res, ensure_ascii=False))

        def _selected_camera_ids(self) -> List[int]:
            return sorted(int(self.table.item(index.row(), 0).text())
                          for index in self.table.selectionModel().selectedRows(0))

        def _sync_history_buttons(self) -> None:
            enabled = len(self.table.selectionModel().selectedRows()) == 1
            self.history_button.setEnabled(enabled)
            self.timeline_button.setEnabled(enabled)
            self.tickets_button.setEnabled(enabled)

        def _open_related_tickets(self) -> None:
            ids = self._selected_camera_ids()
            if len(ids) == 1:
                self.ticket_scope_requested.emit(ids[0])

        def _open_timeline(self) -> None:
            ids = self._selected_camera_ids()
            if len(ids) == 1:
                dialog = CameraTimelineDialog(self.controller.fetch_camera_timeline, ids[0], self)
                try:
                    dialog.exec()
                finally:
                    dialog.deleteLater()

        def _open_ir_history(self) -> None:
            ids = self._selected_camera_ids()
            if len(ids) == 1:
                dialog = CameraIrHistoryDialog(self.controller.fetch_camera_ir_history, ids[0], self)
                try:
                    dialog.exec()
                finally:
                    dialog.deleteLater()

        def _edit_batch(self) -> None:
            ids = self._selected_camera_ids()
            if not 1 <= len(ids) <= 50:
                QMessageBox.information(self, "批量编辑", "请在当前页选中 1–50 条记录（Ctrl / Shift 多选）。")
                return
            if not self._ensure_admin():
                return
            dlg = QDialog(self)
            dlg.setWindowTitle(f"批量编辑 · {len(ids)} 条记录")
            form = QFormLayout(dlg)
            status = QComboBox()
            status.addItems(["不修改", "online", "offline"])
            remark_mode = QComboBox()
            remark_mode.addItems(["不修改", "替换备注（可清空）"])
            remark = QLineEdit()
            remark.setMaxLength(500)
            remark.setEnabled(False)
            remark_mode.currentIndexChanged.connect(lambda index: remark.setEnabled(index == 1))
            form.addRow("状态", status)
            form.addRow("备注操作", remark_mode)
            form.addRow("新备注", remark)
            form.addRow(QLabel("仅修改选中的本页记录，其他字段保持原样。"))
            buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            buttons.accepted.connect(dlg.accept)
            buttons.rejected.connect(dlg.reject)
            form.addRow(buttons)
            place_window(dlg, preferred=(470, 280))
            if dlg.exec() != QDialog.Accepted:
                return
            changes = {}
            if status.currentIndex() != 0:
                changes["status"] = status.currentText()
            if remark_mode.currentIndex() == 1:
                changes["remark"] = remark.text()
            if not changes:
                QMessageBox.information(self, "批量编辑", "未选择要修改的字段。")
                return
            try:
                preview = self.controller.camera_batch_preview(ids, changes)
                if preview.get("http_status") != 200 or preview.get("ok") is not True:
                    raise RuntimeError(preview.get("code", "预览失败"))
                if not preview.get("changed"):
                    QMessageBox.information(self, "批量编辑", "所选记录无需变更。")
                    return
                confirm = QMessageBox(self)
                confirm.setWindowTitle("确认批量编辑")
                confirm.setTextFormat(Qt.PlainText)
                confirm.setText(f"选中 {len(ids)} 条记录，实际修改 {preview['changed']} 条。是否提交？")
                confirm.setDetailedText("\n".join(
                    f"ID {item['id']} · {item['camera_name']}\n"
                    f"  原值: {json.dumps(item['before'], ensure_ascii=False)}\n"
                    f"  新值: {json.dumps(item['after'], ensure_ascii=False)}" for item in preview["items"]))
                confirm.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
                confirm.setDefaultButton(QMessageBox.No)
                if confirm.exec() != QMessageBox.Yes:
                    return
                result = self.controller.camera_batch_commit(ids, changes, preview["preview_token"])
                if result.get("http_status") != 200 or result.get("ok") is not True:
                    raise RuntimeError(result.get("code", "提交失败"))
                self._last_batch_id = result["batch_id"]
                self.batch_undo_button.setEnabled(True)
            except Exception as exc:
                QMessageBox.warning(self, "批量编辑未确认成功", f"{exc}\n请重新查询台账确认实际状态后再操作。")
                return
            self.refresh_table()
            QMessageBox.information(self, "批量编辑完成", f"已修改 {result['changed']} 条记录。")

        def _undo_batch(self) -> None:
            if not self._last_batch_id or not self._ensure_admin():
                return
            if QMessageBox.question(self, "撤销批量编辑", "恢复最近一次批量编辑之前的状态和备注？若有后续修改，整批拒绝撤销。",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            try:
                result = self.controller.camera_batch_undo(self._last_batch_id)
                if result.get("http_status") != 200 or result.get("ok") is not True:
                    raise RuntimeError(result.get("code", "撤销失败"))
            except Exception as exc:
                QMessageBox.warning(self, "撤销未确认成功", f"{exc}\n请重新查询台账确认实际状态。")
                return
            self._last_batch_id = None
            self.batch_undo_button.setEnabled(False)
            self.refresh_table()
            QMessageBox.information(self, "撤销完成", f"已恢复 {result['changed']} 条记录。")

        def _delete_selected(self) -> None:
            ids = self._selected_camera_ids()
            if len(ids) != 1:
                QMessageBox.information(self, "提示", "软删除仅允许选中一条台账记录。")
                return
            if not self._ensure_admin():
                return
            if QMessageBox.question(self, "确认软删除", f"软删除 ID {ids[0]} 的记录？",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            res = self.controller.delete_camera(ids[0])
            if res.get("http_status") == 200:
                self.refresh_table()
            else:
                QMessageBox.warning(self, "删除失败", json.dumps(res, ensure_ascii=False))

        def _export_template(self) -> None:
            path, selected = QFileDialog.getSaveFileName(
                self, "保存台账模板", "camera_ledger_template.xlsx", LEDGER_FILE_FILTER)
            if not path:
                return
            try:
                path = save_path_with_suffix(path, selected)
                self.controller.download_ledger_template(path, custom_fields=["安装高度", "供电方式"])
                QMessageBox.information(self, "导出成功", f"台账模板已保存。\n{path}")
            except Exception as exc:
                QMessageBox.critical(self, "导出失败", str(exc))

        def _import_ledger(self) -> None:
            if not self._ensure_admin():
                return
            path, _ = QFileDialog.getOpenFileName(self, "选择待导入台账", "", LEDGER_FILE_FILTER)
            if not path:
                return
            try:
                raw = load_ledger_file(path)
                preview = self.controller.submit_ledger_import(raw)
            except Exception as exc:
                QMessageBox.warning(self, "预检失败", str(exc))
                return
            if preview.get("http_status") != 200 or preview.get("valid") is not True:
                self._show_import_failure("预检未通过", preview)
                return

            confirm = QMessageBox(self)
            confirm.setWindowTitle("确认导入台账")
            confirm.setTextFormat(Qt.PlainText)
            confirm.setText(f"预检通过，共 {preview['total_rows']} 条。确认新增这些记录？")
            confirm.setDetailedText("\n".join(
                f"第 {row['row_number']} 行  {row['cabinet']} / {row['channel_no']}  "
                f"{row['camera_name']}  {row['ip_address']}"[:400]
                for row in preview["preview_sample"]))
            confirm.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
            confirm.setDefaultButton(QMessageBox.No)
            if confirm.exec() != QMessageBox.Yes:
                return
            try:
                result = self.controller.submit_ledger_import(raw, commit=True)
            except Exception:
                QMessageBox.warning(self, "导入结果待核对", "服务端响应中断，请刷新台账核对后再操作。")
                return
            if result.get("http_status") != 200 or result.get("committed") is not True:
                self._show_import_failure("提交未完成", result)
                return
            self.refresh_table()
            QMessageBox.information(self, "导入完成", f"已新增 {result['inserted']} 条台账记录。")

        def _show_import_failure(self, title: str, result: Dict[str, Any]) -> None:
            issues = result.get("issues", [])
            message = QMessageBox(self)
            message.setIcon(QMessageBox.Warning)
            message.setWindowTitle(title)
            message.setTextFormat(Qt.PlainText)
            if issues:
                message.setText(f"共发现 {len(issues)} 项问题，请查看详情并修改源文件。")
                lines = [issue["message"][:500] for issue in issues[:100]]
                if len(issues) > 100:
                    lines.append("当前展示前 100 项。")
                message.setDetailedText("\n".join(lines))
            else:
                message.setText(f"服务端返回 HTTP {result['http_status']}，请检查登录状态和文件大小。")
            message.exec()

    class OpsKnowledgeBaseWidget(QWidget):
        """Tab 3: 运维问题与解决方案知识库管理"""

        def __init__(self, controller: OpsWorkbenchController, parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self.controller = controller
            self._init_ui()

        def _init_ui(self) -> None:
            layout = QVBoxLayout(self)
            bar = FlowLayout()
            self.search_input = QLineEdit()
            self.search_input.setPlaceholderText("搜索故障现象或处置步骤（如 抓图 / 离线 / readyz）")
            btn_search = QPushButton("检索")
            btn_add = QPushButton("录入排障知识")
            btn_archive = QPushButton("归档选中")
            btn_search.clicked.connect(self.refresh_table)
            btn_add.clicked.connect(self._add_kb)
            btn_archive.clicked.connect(self._archive_selected)
            for w in (self.search_input, btn_search, btn_add, btn_archive):
                bar.addWidget(w)
            layout.addLayout(bar)

            self.table = QTableWidget(0, 4)
            self.table.setHorizontalHeaderLabels(["ID", "分类", "故障现象", "排障解决方案"])
            self.table.setSelectionBehavior(QTableWidget.SelectRows)
            self.table.setEditTriggers(QTableWidget.NoEditTriggers)
            prepare_table(self.table)
            layout.addWidget(self.table)

        def refresh_table(self) -> None:
            try:
                rows = self.controller.list_kb_articles(self.search_input.text().strip())
            except Exception as exc:
                QMessageBox.warning(self, "检索失败", str(exc))
                return
            self.table.setRowCount(len(rows))
            for r, art in enumerate(rows):
                for c, val in enumerate((str(art["id"]), art["category"], art["symptom"], art["solution"])):
                    self.table.setItem(r, c, QTableWidgetItem(val))

        def _add_kb(self) -> None:
            if not self.controller.is_admin_authenticated:
                if AdminLoginDialog(self.controller, self).exec() != QDialog.Accepted:
                    return
            dlg = QDialog(self)
            dlg.setWindowTitle("新增运维排障知识")
            form = QFormLayout(dlg)
            e_cat = QLineEdit("ir_camera")
            e_sym = QLineEdit()
            e_sol = QTextEdit()
            form.addRow("分类:", e_cat)
            form.addRow("故障现象:", e_sym)
            form.addRow("解决方案:", e_sol)
            btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            btns.accepted.connect(dlg.accept)
            btns.rejected.connect(dlg.reject)
            form.addRow(btns)
            if dlg.exec() == QDialog.Accepted:
                res = self.controller.create_kb_article(e_sym.text().strip(), e_sol.toPlainText().strip(), e_cat.text().strip())
                if res.get("http_status") == 201:
                    self.refresh_table()
                else:
                    QMessageBox.warning(self, "录入失败", json.dumps(res, ensure_ascii=False))

        def _archive_selected(self) -> None:
            row = self.table.currentRow()
            if row < 0:
                return
            if not self.controller.is_admin_authenticated:
                if AdminLoginDialog(self.controller, self).exec() != QDialog.Accepted:
                    return
            kid = int(self.table.item(row, 0).text())
            res = self.controller.archive_kb_article(kid)
            if res.get("http_status") == 200:
                self.refresh_table()

    class FederationAndAlertsWidget(QWidget):
        """Tab 5: 实时告警推送流 + 局域网多节点联邦巡检聚合"""

        def __init__(self, controller: OpsWorkbenchController, parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self.controller = controller
            self._init_ui()

        def _init_ui(self) -> None:
            layout = QVBoxLayout(self)
            bar = FlowLayout()
            self.lbl_fed_summary = QLabel("多节点聚合: 未刷新")
            btn_refresh = QPushButton("刷新实时告警与多节点汇总")
            btn_capture = QPushButton("模拟主变1号抓图自检")
            btn_refresh.clicked.connect(self.refresh_all)
            btn_capture.clicked.connect(self._trigger_capture)
            bar.addWidget(self.lbl_fed_summary)

            bar.addWidget(btn_capture)
            bar.addWidget(btn_refresh)
            layout.addLayout(bar)

            self.alert_table = QTableWidget(0, 5)
            self.alert_table.setHorizontalHeaderLabels(["事件ID", "级别", "类型", "来源", "详情"])
            self.alert_table.setEditTriggers(QTableWidget.NoEditTriggers)
            prepare_table(self.alert_table)
            layout.addWidget(self.alert_table)

        def refresh_all(self) -> None:
            try:
                summary = self.controller.fetch_federation_summary()
                self.lbl_fed_summary.setText(
                    f"联邦节点: {summary['healthy_nodes']}/{summary['total_nodes']} 在线 | "
                    f"跨站离线相机: {summary['total_offline_cameras']} | 越限告警: {summary['total_ir_alerts']}"
                )
                alerts = self.controller.list_recent_alerts(30)
                self.alert_table.setRowCount(len(alerts))
                for r, ev in enumerate(reversed(alerts)):
                    for c, val in enumerate((str(ev["event_id"]), ev["severity"], ev["event_type"], ev["source"], ev["message"])):
                        self.alert_table.setItem(r, c, QTableWidgetItem(val))
            except Exception as exc:
                QMessageBox.warning(self, "刷新失败", str(exc))

        def _trigger_capture(self) -> None:
            if not self.controller.is_admin_authenticated:
                if AdminLoginDialog(self.controller, self).exec() != QDialog.Accepted:
                    return
            res = self.controller.run_ir_capture(1, driver="simulated", simulate_mode="normal")
            QMessageBox.information(self, "抓图结果", json.dumps(res.get("capture", res), ensure_ascii=False, indent=2))

    class SchedulerAndReportControls(QWidget):
        """Shared P413 controls for the patrol and on-call tabs."""

        def __init__(self, controller: OpsWorkbenchController, parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self.controller = controller
            layout = FlowLayout(self)
            layout.setContentsMargins(0, 0, 0, 0)
            self.status = QLabel("调度器状态：待刷新")
            self.profile = QComboBox()
            self.profile.setObjectName("schedulerProfileMode")
            self.profile.addItem("选择运行模式", "")
            for key, label in SCHEDULER_MODES.items():
                self.profile.addItem(label, key)
            btn_refresh = QPushButton("刷新调度状态")
            btn_apply = QPushButton("预检并切换模式")
            btn_weekly = QPushButton("导出周报 MD")
            btn_monthly = QPushButton("导出月报 MD")
            btn_refresh.clicked.connect(self.refresh_status)
            btn_apply.clicked.connect(self._preview_and_apply)
            btn_weekly.clicked.connect(lambda: self._export("weekly"))
            btn_monthly.clicked.connect(lambda: self._export("monthly"))
            for widget in (self.status, btn_refresh, self.profile, btn_apply, btn_weekly, btn_monthly):
                layout.addWidget(widget)

        def refresh_status(self) -> None:
            try:
                state = self.controller.get_system_schedulers_overview()
                count = scheduler_status_count(state.get("schedulers"))
                if state.get("ok") is not True or state.get("total_schedulers") != 5 or state.get("running_count") != count:
                    raise ValueError("状态不一致")
                self.status.setText(f"调度器：{count}/5 运行中")
            except Exception:
                self.status.setText("调度器状态不可用")

        def _preview_and_apply(self) -> None:
            profile = self.profile.currentData()
            if profile not in SCHEDULER_MODES:
                QMessageBox.information(self, "选择模式", "请先选择运行模式。")
                return
            if not self.controller.is_admin_authenticated:
                if AdminLoginDialog(self.controller, self).exec() != QDialog.Accepted:
                    return
            if self.controller.logged_in_role not in ("operator", "admin"):
                QMessageBox.warning(self, "权限不足", "切换模式需要运维员或管理员权限。")
                return
            try:
                preview_data = self.controller.apply_scheduler_profile(profile, dry_run=True)
                preview = scheduler_profile_preview(preview_data, profile)
            except Exception:
                QMessageBox.warning(self, "预检失败", "无法获取完整预检结果，未提交切换。")
                return
            if QMessageBox.question(self, "确认调度器模式切换", preview,
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            try:
                result = self.controller.apply_scheduler_profile(profile, dry_run=False)
                count = scheduler_status_count(result.get("schedulers"))
                if (result.get("http_status") != 200 or result.get("ok") is not True
                        or result.get("profile") != profile or result.get("dry_run") is not False
                        or result.get("running_count") != count):
                    raise ValueError("回执无效")
                applied = result.get("schedulers")
                # The confirmed preview is the target; do not silently confirm a changed mode.
                for key, target in preview_data["applied"].items():
                    if (applied[key]["running"] is not target["running"]
                            or applied[key]["interval_sec"] != target["interval_sec"]):
                        raise ValueError("部分调度器未达到预检目标")
                QMessageBox.information(self, "已切换", f"{SCHEDULER_MODES[profile]}：{count}/5 运行中")
            except Exception:
                QMessageBox.warning(self, "请核实调度状态", "切换请求结果未确认，可能已部分生效。请刷新状态，不要直接重复提交。")
            finally:
                self.refresh_status()

        def _export(self, period: str) -> None:
            label = "周报" if period == "weekly" else "月报"
            path, _ = QFileDialog.getSaveFileName(self, f"导出{label} Markdown", f"ops_{period}.md", "Markdown (*.md)")
            if not path:
                return
            try:
                self.controller.export_periodic_ops_markdown(period, path)
                QMessageBox.information(self, "导出完成", f"{label}已保存（含当前状态快照，请妥善保管）。")
            except Exception:
                QMessageBox.warning(self, "导出失败", "未能保存报告，请检查连接及文件权限。")

    class PatrolAndTicketsWidget(QWidget):
        """Tab 6: 定时巡检日报生成 + Alertmanager 告警工单闭环确认/解决"""

        def __init__(self, controller: OpsWorkbenchController, parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self.controller = controller
            self._last_run_id: Optional[int] = None
            self._camera_scope = None
            self._ticket_data = None
            self._patrol_pending = None
            self._patrol_timer = QTimer(self)
            self._patrol_timer.setInterval(100)
            self._patrol_timer.timeout.connect(self._poll_patrol)
            self._init_ui()

        def _init_ui(self) -> None:
            layout = QVBoxLayout(self)
            bar = FlowLayout()
            self.lbl_patrol = QLabel("巡检日报: 尚未触发")
            self.btn_run = QPushButton("执行模拟巡检")
            btn_run = self.btn_run
            btn_exp_html = QPushButton("导出选中 HTML 日报")
            btn_ack = QPushButton("确认选中工单")
            btn_resolve = QPushButton("解决选中工单")
            btn_sched = QPushButton("启停周期巡检")
            btn_audit_csv = QPushButton("导出审计 CSV")
            btn_cleanup = QPushButton("快照清理预检")
            btn_refresh = QPushButton("刷新工单")

            btn_run.clicked.connect(self._run_patrol)
            btn_exp_html.clicked.connect(self._export_html)
            btn_ack.clicked.connect(lambda: self._transition_selected("ack"))
            btn_resolve.clicked.connect(lambda: self._transition_selected("resolve"))
            btn_sched.clicked.connect(self._toggle_scheduler)
            btn_audit_csv.clicked.connect(self._export_audit_csv)
            btn_cleanup.clicked.connect(self._preview_cleanup)
            btn_refresh.clicked.connect(self.refresh_all)

            bar.addWidget(self.lbl_patrol)

            for w in (btn_run, btn_sched, btn_exp_html, btn_ack, btn_resolve, btn_cleanup, btn_audit_csv, btn_refresh):
                bar.addWidget(w)
            layout.addLayout(bar)
            runs_bar = FlowLayout()
            self.run_combo = QComboBox()
            self.run_combo.setMinimumContentsLength(15)
            self.run_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            runs_bar.addWidget(QLabel("最近巡检"))
            runs_bar.addWidget(self.run_combo)
            layout.addLayout(runs_bar)
            self.scheduler_controls = SchedulerAndReportControls(self.controller, self)
            layout.addWidget(self.scheduler_controls)

            filters = FlowLayout()
            self.ticket_status = QComboBox()
            self.ticket_status.addItems(["全部状态","firing","acked","silenced","resolved"])
            self.ticket_keyword = QLineEdit()
            self.ticket_keyword.setPlaceholderText("告警 / 屏柜 / 点位 / 摘要")
            self.ticket_keyword.setMaxLength(128)
            self.ticket_scope_label = QLabel("全部点位")
            self.ticket_scope_label.setTextFormat(Qt.PlainText)
            self.ticket_scope_label.setWordWrap(True)
            clear_scope = QPushButton("清除点位筛选")
            query = QPushButton("查询工单")
            self.export_tickets_button = QPushButton("导出当前工单 CSV")
            self.export_tickets_button.setEnabled(False)
            clear_scope.clicked.connect(self._clear_scope)
            query.clicked.connect(self.refresh_tickets)
            self.ticket_keyword.returnPressed.connect(self.refresh_tickets)
            self.ticket_status.currentIndexChanged.connect(self.refresh_tickets)
            self.export_tickets_button.clicked.connect(self._export_tickets)
            for widget in (self.ticket_status,self.ticket_keyword,query,clear_scope,self.export_tickets_button):
                filters.addWidget(widget)
            layout.addLayout(filters)
            layout.addWidget(self.ticket_scope_label)
            self.ticket_table = QTableWidget(0, 6)
            self.ticket_table.setHorizontalHeaderLabels(["工单ID", "状态", "级别", "告警名称", "屏柜/点位", "摘要与确认备注"])
            self.ticket_table.setSelectionBehavior(QTableWidget.SelectRows)
            self.ticket_table.setSelectionMode(QTableWidget.SingleSelection)
            self.ticket_table.setEditTriggers(QTableWidget.NoEditTriggers)
            prepare_table(self.ticket_table)
            layout.addWidget(self.ticket_table)

        def _ensure_admin(self) -> bool:
            if self.controller.is_admin_authenticated:
                return True
            return AdminLoginDialog(self.controller, self).exec() == QDialog.Accepted

        def refresh_all(self) -> None:
            self.scheduler_controls.refresh_status()
            try:
                previous = self.run_combo.currentData()
                runs = self.controller.list_patrol_runs(20).get("items", [])
                self.run_combo.clear()
                for run in runs:
                    self.run_combo.addItem(f"#{run['id']} · {run['status']} · {run['finished_at']}", int(run["id"]))
                index = self.run_combo.findData(previous)
                if index >= 0:
                    self.run_combo.setCurrentIndex(index)
                self._last_run_id = int(runs[0]["id"]) if runs else None
                self.lbl_patrol.setText(f"最近巡检 #{self._last_run_id}: {runs[0]['status']}" if runs else "暂无巡检记录")
            except Exception as exc:
                self.run_combo.clear()
                self._last_run_id = None
                QMessageBox.warning(self,"巡检记录加载失败",str(exc))
            self.refresh_tickets()

        def open_camera_tickets(self, camera_id: int) -> None:
            self._camera_scope = camera_id
            self.ticket_keyword.clear()
            self.ticket_status.blockSignals(True)
            self.ticket_status.setCurrentIndex(0)
            self.ticket_status.blockSignals(False)
            self.refresh_tickets()

        def _clear_scope(self) -> None:
            self._camera_scope = None
            self.refresh_tickets()

        def refresh_tickets(self) -> None:
            self._ticket_data = None
            self.ticket_table.setRowCount(0)
            self.export_tickets_button.setEnabled(False)
            self.ticket_scope_label.setText("查询中…")
            status = self.ticket_status.currentText() if self.ticket_status.currentIndex() else None
            try:
                data = self.controller.fetch_ticket_workbench(camera_id=self._camera_scope,status=status,q=self.ticket_keyword.text().strip())
                items, counts, scope = data["items"],data["counts"],data["scope"]
                label = f"{scope['cabinet']} / {scope['camera_name']}" if scope else "全部点位"
                self.ticket_scope_label.setText(f"{label} · 待确认 {counts['firing']} / 已确认 {counts['acked']} / 静默 {counts['silenced']} / 已解决 {counts['resolved']} · 当前 {len(items)}/{data['total']} 条")
                self.ticket_table.setRowCount(len(items))
                for r, item in enumerate(items):
                    vals = (item["id"],item["status"],item["severity"],item["alertname"],f"{item['cabinet']}/{item['camera_name']}",f"{item['summary']} | {item['ack_note']}")
                    for c,v in enumerate(vals):
                        self.ticket_table.setItem(r,c,QTableWidgetItem(str(v or "")))
                self._ticket_data = data
                self.export_tickets_button.setEnabled(bool(items))
            except Exception as exc:
                self.ticket_scope_label.setText("工单查询失败，请重试。")
                QMessageBox.warning(self,"工单查询失败",str(exc))

        def _export_tickets(self) -> None:
            if not self._ticket_data or not self._ticket_data["items"]:
                return
            out,_ = QFileDialog.getSaveFileName(self,"导出当前工单","工单查询.csv","CSV (*.csv)")
            if out:
                try:
                    export_ticket_csv(out if out.lower().endswith(".csv") else out+".csv",self._ticket_data)
                except Exception as exc:
                    QMessageBox.warning(self,"导出失败",str(exc))

        def _run_patrol(self) -> None:
            if self._patrol_pending is not None or not self._ensure_admin():
                return
            if QMessageBox.question(self,"确认模拟巡检","本次使用模拟驱动，会生成巡检日报，但不代表真实设备抓图。继续？",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
                return
            pending = queue.Queue(maxsize=1)
            self._patrol_pending = pending
            self.btn_run.setEnabled(False)
            self.lbl_patrol.setText("模拟巡检执行中…")
            controller = self.controller
            def run():
                try:
                    pending.put((controller.trigger_patrol_run(driver="simulated"),None))
                except Exception:
                    pending.put((None,"请求未确认成功，请刷新巡检记录，不要立即重复触发。"))
            try:
                threading.Thread(target=run,name="office-patrol",daemon=True).start()
            except RuntimeError:
                pending.put((None,"无法启动巡检。"))
            self._patrol_timer.start()

        def _poll_patrol(self) -> None:
            if self._patrol_pending is None:
                return
            try:
                data,error = self._patrol_pending.get_nowait()
            except queue.Empty:
                return
            self._patrol_pending = None
            self._patrol_timer.stop()
            self.btn_run.setEnabled(True)
            self.refresh_all()
            if error or not data or data.get("ok") is not True:
                QMessageBox.warning(self,"巡检未确认成功",error or str((data or {}).get("code","请刷新巡检记录")))
            else:
                index = self.run_combo.findData(int(data["run"]["id"]))
                if index>=0:
                    self.run_combo.setCurrentIndex(index)

        def _export_html(self) -> None:
            run_id = self.run_combo.currentData()
            if run_id is None:
                QMessageBox.information(self,"提示","请先选择巡检记录。")
                return
            out,_ = QFileDialog.getSaveFileName(self,"导出 HTML 巡检日报",f"patrol_report_{run_id}.html","HTML (*.html)")
            if out:
                try:
                    self.controller.export_patrol_report(run_id,out,fmt="html")
                except Exception as exc:
                    QMessageBox.warning(self,"导出失败",str(exc))

        def _toggle_scheduler(self) -> None:
            if not self._ensure_admin():
                return
            try:
                cur = self.controller.get_patrol_scheduler().get("scheduler", {})
                if type(cur.get("running")) is not bool:
                    raise ValueError("无法确认调度器当前状态")
                next_state = not cur["running"]
                action = "启动" if next_state else "停止"
                if QMessageBox.question(self,"确认周期巡检",f"{action}周期巡检？当前驱动 {cur.get('default_driver','未知')}；保留原有间隔和配置。",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
                    return
                res = self.controller.configure_patrol_scheduler(enabled=next_state)
                if not res.get("ok"):
                    raise RuntimeError(str(res.get("code","调度器状态未确认")))
                self.scheduler_controls.refresh_status()
            except Exception as exc:
                QMessageBox.warning(self,"调度器操作未确认",str(exc))

        def _export_audit_csv(self) -> None:
            if not self._ensure_admin():
                return
            out, _ = QFileDialog.getSaveFileName(self, "导出持久化安全审计日志", "ops_audit_logs.csv", "CSV (*.csv)")
            if out:
                try:
                    self.controller.export_audit_logs_csv(out)
                    QMessageBox.information(self, "导出完成", f"审计日志已保存至: {out}")
                except Exception as exc:
                    QMessageBox.warning(self, "导出失败", str(exc))

        def _preview_cleanup(self) -> None:
            if not self._ensure_admin():
                return
            res = self.controller.run_retention_cleanup(dry_run=True)
            QMessageBox.information(
                self,
                "留存清理预检 (dry_run)",
                f"待清理快照: {res.get('deleted_snapshots_count', 0)} 张 ({res.get('freed_mb', 0)} MB)\n"
                f"待裁减巡检历史: {res.get('pruned_patrol_runs_count', 0)} 条",
            )

        def _transition_selected(self, action: str) -> None:
            row = self.ticket_table.currentRow()
            if not self._ticket_data or not self.ticket_table.selectedItems() or not 0 <= row < len(self._ticket_data["items"]):
                return
            item = self._ticket_data["items"][row]
            allowed = ("firing",) if action == "ack" else ("firing","acked","silenced")
            if item["status"] not in allowed:
                QMessageBox.information(self,"提示","工单当前状态不允许此操作。")
                return
            if not self._ensure_admin():
                return
            label = "确认" if action == "ack" else "解决"
            note,ok = QInputDialog.getText(self,"确认工单操作",f"{label}工单 #{item['id']}？请输入处置备注（最多 500 字）")
            if not ok:
                return
            if len(note)>500:
                QMessageBox.warning(self,"备注过长","最多 500 字。")
                return
            try:
                res = self.controller.ack_alert_ticket(item["id"],action=action,note=note,expected_token=item["version_token"])
                if not res.get("ok"):
                    QMessageBox.warning(self,"工单未更新",str(res.get("code","请重新查询")))
            except Exception:
                QMessageBox.warning(self,"工单结果未确认","请重新查询工单状态后再操作。")
            self.refresh_tickets()

    class NotificationAndBackupWidget(QWidget):
        """Tab 7: 企业微信/钉钉/飞书外发通道、告警总线自动联动、自动热备与屏柜报表导出"""

        def __init__(self, controller: OpsWorkbenchController, parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self.controller = controller
            self._init_ui()

        def _init_ui(self) -> None:
            layout = QVBoxLayout(self)

            bar1 = FlowLayout()
            self.lbl_status = QLabel("自动桥接 & 自动热备: 加载中...")
            btn_toggle_bridge = QPushButton("启停告警自动外发")
            btn_retry = QPushButton("重放失败队列")
            btn_run_bak = QPushButton("立即自动热备一次")
            btn_exp_cab = QPushButton("导出屏柜汇总报表(CSV)")
            btn_exp_cam = QPushButton("导出全量台账")
            btn_refresh = QPushButton("刷新")

            btn_toggle_bridge.clicked.connect(self._toggle_bridge)
            btn_retry.clicked.connect(self._retry_outbox)
            btn_run_bak.clicked.connect(self._run_auto_backup)
            btn_exp_cab.clicked.connect(self._export_cabinet_csv)
            btn_exp_cam.clicked.connect(self._export_cameras_csv)
            btn_refresh.clicked.connect(self.refresh_all)

            bar1.addWidget(self.lbl_status)

            for w in (btn_toggle_bridge, btn_retry, btn_run_bak, btn_exp_cab, btn_exp_cam, btn_refresh):
                bar1.addWidget(w)
            layout.addLayout(bar1)

            self.ch_table = QTableWidget(0, 6)
            self.ch_table.setHorizontalHeaderLabels(["通道ID", "名称", "类型", "限流(/min)", "最低级别", "状态"])
            self.ch_table.setEditTriggers(QTableWidget.NoEditTriggers)
            prepare_table(self.ch_table)
            layout.addWidget(self.ch_table)

        def _ensure_admin(self) -> bool:
            if self.controller.is_admin_authenticated:
                return True
            return AdminLoginDialog(self.controller, self).exec() == QDialog.Accepted

        def refresh_all(self) -> None:
            try:
                br = self.controller.get_notification_bridge().get("bridge", {})
                bk = self.controller.get_backup_scheduler().get("scheduler", {})
                chs = self.controller.list_notification_channels()
                self.lbl_status.setText(
                    f"自动外发桥接: {'开' if br.get('enabled') else '关'}(已推{br.get('dispatched_events', 0)}) | "
                    f"自动热备: {'运行中' if bk.get('running') else '待机'}(留存{bk.get('retained_count', 0)}/{bk.get('keep_last', 7)}份)"
                )
                self.ch_table.setRowCount(len(chs))
                for r, ch in enumerate(chs):
                    vals = [
                        str(ch["id"]),
                        ch["name"],
                        ch["channel_type"],
                        str(ch["rate_limit_per_min"]),
                        ch["min_severity"],
                        "启用" if ch["enabled"] else "停用",
                    ]
                    for c, v in enumerate(vals):
                        self.ch_table.setItem(r, c, QTableWidgetItem(v))
            except Exception as exc:
                QMessageBox.warning(self, "刷新失败", str(exc))

        def _toggle_bridge(self) -> None:
            if not self._ensure_admin():
                return
            cur = self.controller.get_notification_bridge().get("bridge", {})
            self.controller.configure_notification_bridge(enabled=not bool(cur.get("enabled", True)))
            self.refresh_all()

        def _retry_outbox(self) -> None:
            if not self._ensure_admin():
                return
            res = self.controller.trigger_notification_test({"retry_pending": True})
            QMessageBox.information(self, "重放结果", json.dumps(res, ensure_ascii=False))

        def _run_auto_backup(self) -> None:
            if not self._ensure_admin():
                return
            res = self.controller.configure_backup_scheduler({"run_now": True})
            if res.get("ok"):
                QMessageBox.information(self, "热备完成", f"已落盘: {res.get('run_now_result', {}).get('filename', '')}")
                self.refresh_all()

        def _export_cabinet_csv(self) -> None:
            out, _ = QFileDialog.getSaveFileName(self, "导出屏柜联合汇总报表", "cabinet_summary_report.csv", "CSV (*.csv)")
            if out:
                raw = self.controller.fetch_cabinet_summary_report(fmt="csv")
                with open(out, "wb") as f:
                    f.write(raw)
                QMessageBox.information(self, "导出成功", f"已保存至: {out}")

        def _export_cameras_csv(self) -> None:
            out, selected = QFileDialog.getSaveFileName(
                self, "导出全量摄像头台账", "camera_ledger_export.xlsx", LEDGER_FILE_FILTER)
            if out:
                try:
                    out = save_path_with_suffix(out, selected)
                    self.controller.export_cameras_csv(out)
                    QMessageBox.information(self, "导出成功", f"台账已保存。\n{out}")
                except Exception as exc:
                    QMessageBox.warning(self, "导出失败", str(exc))

    class ShiftHandoverWidget(QWidget):
        """Tab 8: 值班员交接班日志、未闭环事项自动继承与联邦周期同步"""

        def __init__(self, controller: OpsWorkbenchController, parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self.controller = controller
            self._init_ui()

        def _init_ui(self) -> None:
            layout = QVBoxLayout(self)
            bar = FlowLayout()
            self.lbl_info = QLabel("交接班与联邦同步: 加载中...")
            btn_create = QPushButton("创建交接班(继承未闭环)")
            btn_ack = QPushButton("接班确认选中")
            btn_sync = QPushButton("立即联邦同步一次")
            btn_chunk = QPushButton("导出分卷备份 ZIP")
            btn_refresh = QPushButton("刷新")

            btn_create.clicked.connect(self._create_handover)
            btn_ack.clicked.connect(self._ack_selected)
            btn_sync.clicked.connect(self._sync_now)
            btn_chunk.clicked.connect(self._export_chunked)
            btn_refresh.clicked.connect(self.refresh_all)

            bar.addWidget(self.lbl_info)

            for w in (btn_create, btn_ack, btn_sync, btn_chunk, btn_refresh):
                bar.addWidget(w)
            layout.addLayout(bar)

            self.table = QTableWidget(0, 6)
            self.table.setHorizontalHeaderLabels(["ID", "班次", "交班人", "接班人", "状态", "继承(工单/检修/告警)"])
            self.table.setSelectionBehavior(QTableWidget.SelectRows)
            self.table.setEditTriggers(QTableWidget.NoEditTriggers)
            prepare_table(self.table)
            layout.addWidget(self.table)

        def _ensure_auth(self) -> bool:
            if self.controller.is_admin_authenticated:
                return True
            return AdminLoginDialog(self.controller, self).exec() == QDialog.Accepted

        def refresh_all(self) -> None:
            try:
                rows = self.controller.list_shift_handovers()
                sync_st = self.controller.get_federation_sync_status().get("scheduler", {})
                self.lbl_info.setText(
                    f"联邦同步: {'运行中' if sync_st.get('running') else '待机'}(累计{sync_st.get('total_syncs', 0)}次) | 交接班记录: {len(rows)} 条"
                )
                self.table.setRowCount(len(rows))
                for r, h in enumerate(rows):
                    carried = f"{h.get('carried_tickets_count', 0)}/{h.get('carried_windows_count', 0)}/{h.get('carried_alerts_count', 0)}"
                    vals = [str(h["id"]), h["shift_name"], h["outgoing_actor"], h["incoming_actor"], h["status"], carried]
                    for c, v in enumerate(vals):
                        self.table.setItem(r, c, QTableWidgetItem(v))
            except Exception as exc:
                QMessageBox.warning(self, "刷新失败", str(exc))

        def _create_handover(self) -> None:
            if not self._ensure_auth():
                return
            res = self.controller.create_shift_handover(shift_name="交接班", incoming_actor="operator", summary_note="桌面端创建")
            if res.get("http_status") == 201:
                self.refresh_all()

        def _ack_selected(self) -> None:
            row = self.table.currentRow()
            if row < 0 or not self._ensure_auth():
                return
            hid = int(self.table.item(row, 0).text())
            if self.controller.acknowledge_shift_handover(hid, note="桌面端接班确认").get("http_status") == 200:
                self.refresh_all()

        def _sync_now(self) -> None:
            if not self._ensure_auth():
                return
            res = self.controller.configure_federation_sync({"run_now": True})
            if res.get("ok"):
                QMessageBox.information(self, "同步完成", "已完成一轮联邦节点巡检快照落库。")
                self.refresh_all()

        def _export_chunked(self) -> None:
            if not self._ensure_auth():
                return
            out, _ = QFileDialog.getSaveFileName(self, "导出分卷备份归档", "ops_chunked_backup.zip", "ZIP (*.zip)")
            if out:
                res = self.controller.export_chunked_backup(out, chunk_size_kb=64)
                if res.get("ok"):
                    QMessageBox.information(self, "分卷导出完成", f"分片数: {res.get('parts')}\nSHA-256: {res.get('source_sha256')}")

    class ComplianceAndRulesWidget(QWidget):
        """Tab 9: 扩展字段校验规则配置、合规体检与一键预检/回填"""

        def __init__(self, controller: OpsWorkbenchController, parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self.controller = controller
            self._init_ui()

        def _init_ui(self) -> None:
            layout = QVBoxLayout(self)
            bar = FlowLayout()
            self.lbl_summary = QLabel("合规总览: 加载中...")
            btn_add = QPushButton("新增/更新规则")
            btn_del = QPushButton("删除选中规则")
            btn_dry = QPushButton("预检回填(dry_run)")
            btn_apply = QPushButton("一键补默认值")
            btn_refresh = QPushButton("刷新")

            btn_add.clicked.connect(self._add_sample_rule)
            btn_del.clicked.connect(self._delete_selected)
            btn_dry.clicked.connect(lambda: self._remediate(True))
            btn_apply.clicked.connect(lambda: self._remediate(False))
            btn_refresh.clicked.connect(self.refresh_all)

            bar.addWidget(self.lbl_summary)

            for w in (btn_add, btn_del, btn_dry, btn_apply, btn_refresh):
                bar.addWidget(w)
            layout.addLayout(bar)

            self.table = QTableWidget(0, 6)
            self.table.setHorizontalHeaderLabels(["ID", "字段名", "类型", "正则/枚举值", "级别", "启用"])
            self.table.setSelectionBehavior(QTableWidget.SelectRows)
            self.table.setEditTriggers(QTableWidget.NoEditTriggers)
            prepare_table(self.table)
            layout.addWidget(self.table)

        def _ensure_auth(self) -> bool:
            if self.controller.is_admin_authenticated:
                return True
            return AdminLoginDialog(self.controller, self).exec() == QDialog.Accepted

        def refresh_all(self) -> None:
            try:
                cs = self.controller.get_compliance_summary()
                rules = self.controller.list_field_rules()
                self.lbl_summary.setText(
                    f"台账质量分: {cs.get('quality_score', '-')} | 字段违规: {cs.get('field_rule_violations', 0)} | 规则数: {len(rules)}"
                )
                self.table.setRowCount(len(rules))
                for r, rule in enumerate(rules):
                    vals = [
                        str(rule["id"]),
                        rule["field_name"],
                        rule["rule_type"],
                        rule["pattern_or_values"],
                        rule["severity"],
                        "是" if rule["enabled"] else "否",
                    ]
                    for c, v in enumerate(vals):
                        self.table.setItem(r, c, QTableWidgetItem(v))
            except Exception as exc:
                QMessageBox.warning(self, "刷新失败", str(exc))

        def _add_sample_rule(self) -> None:
            if not self._ensure_auth():
                return
            self.controller.upsert_field_rule({"field_name": "供电方式", "rule_type": "enum", "pattern_or_values": "PoE,AC220"})
            self.refresh_all()

        def _delete_selected(self) -> None:
            row = self.table.currentRow()
            if row < 0 or not self._ensure_auth():
                return
            rid = int(self.table.item(row, 0).text())
            if self.controller.delete_field_rule(rid).get("http_status") == 200:
                self.refresh_all()

        def _remediate(self, dry_run: bool) -> None:
            if not self._ensure_auth():
                return
            res = self.controller.apply_field_rule_defaults(dry_run=dry_run)
            QMessageBox.information(
                self,
                "预检结果" if dry_run else "批量回填完成",
                f"涉及点位: {res.get('patched_cameras_count', 0)} | 人工复核正则项: {res.get('skipped_regex_count', 0)}",
            )
            self.refresh_all()

    class OncallAndFirmwareWidget(QWidget):
        """Tab 10: 值班排班路由、固件与配置基线审计及一键转计划检修窗口"""

        def __init__(self, controller: OpsWorkbenchController, parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self.controller = controller
            self._init_ui()

        def _init_ui(self) -> None:
            layout = QVBoxLayout(self)
            bar = FlowLayout()
            self.lbl_summary = QLabel("当班与固件合规: 加载中...")
            btn_preview = QPushButton("预览当班路由")
            btn_tickets = QPushButton("固件漂移一键建单")
            btn_sched = QPushButton("转计划检修窗口")
            btn_plan = QPushButton("导出整改计划 MD")
            btn_refresh = QPushButton("刷新")

            btn_preview.clicked.connect(self._preview_route)
            btn_tickets.clicked.connect(self._create_drift_tickets)
            btn_sched.clicked.connect(self._schedule_maintenance)
            btn_plan.clicked.connect(self._export_upgrade_plan)
            btn_refresh.clicked.connect(self.refresh_all)

            bar.addWidget(self.lbl_summary)

            for w in (btn_preview, btn_tickets, btn_sched, btn_plan, btn_refresh):
                bar.addWidget(w)
            layout.addLayout(bar)
            self.scheduler_controls = SchedulerAndReportControls(self.controller, self)
            layout.addWidget(self.scheduler_controls)

            self.table = QTableWidget(0, 6)
            self.table.setHorizontalHeaderLabels(["ID", "班次名称", "值班人", "绑定外发通道", "起止时段", "启用"])
            self.table.setSelectionBehavior(QTableWidget.SelectRows)
            self.table.setEditTriggers(QTableWidget.NoEditTriggers)
            prepare_table(self.table)
            layout.addWidget(self.table)

        def _ensure_auth(self) -> bool:
            if self.controller.is_admin_authenticated:
                return True
            return AdminLoginDialog(self.controller, self).exec() == QDialog.Accepted

        def refresh_all(self) -> None:
            self.scheduler_controls.refresh_status()
            try:
                summary = self.controller.get_oncall_summary()
                roster = self.controller.list_oncall_shifts()
                shifts = roster.get("items", [])
                self.lbl_summary.setText(
                    f"当班: {summary.get('oncall_actor', '-')} | 固件合规率: {summary.get('firmware_compliance_rate_pct', 100)}% | 待整改批次: {summary.get('firmware_upgrade_batches', 0)}"
                )
                self.table.setRowCount(len(shifts))
                for r, s in enumerate(shifts):
                    vals = [
                        str(s["id"]),
                        s["shift_name"],
                        s["oncall_actor"],
                        s.get("channel_name", ""),
                        f"{s['start_hour']:02d}:00-{s['end_hour']:02d}:00",
                        "是" if s["enabled"] else "否",
                    ]
                    for c, v in enumerate(vals):
                        self.table.setItem(r, c, QTableWidgetItem(v))
            except Exception as exc:
                QMessageBox.warning(self, "刷新失败", str(exc))

        def _preview_route(self) -> None:
            try:
                rp = self.controller.get_oncall_route_preview()
                QMessageBox.information(
                    self,
                    "当班外发路由预览",
                    f"当班人: {rp.get('oncall_actor')} | 命中通道数: {rp.get('matched_count')} | 降级兜底: {rp.get('fallback_used')}",
                )
            except Exception as exc:
                QMessageBox.warning(self, "预览失败", str(exc))

        def _create_drift_tickets(self) -> None:
            if not self._ensure_auth():
                return
            res = self.controller.create_firmware_drift_tickets(dry_run=False)
            QMessageBox.information(self, "固件漂移建单完成", f"新增/更新工单: {res.get('created_or_updated', 0)} 条")
            self.refresh_all()

        def _schedule_maintenance(self) -> None:
            if not self._ensure_auth():
                return
            res = self.controller.schedule_firmware_maintenance(auto_silence=True, dry_run=False)
            QMessageBox.information(
                self,
                "计划检修窗口已生成",
                f"新建窗口: {res.get('created_count', 0)} 个 | 跳过已有活跃窗口: {res.get('skipped_count', 0)} 个",
            )
            self.refresh_all()

        def _export_upgrade_plan(self) -> None:
            out, _ = QFileDialog.getSaveFileName(self, "导出固件升级整改计划", "camera_firmware_upgrade_plan.md", "Markdown (*.md)")
            if out:
                md = self.controller.get_firmware_upgrade_plan(fmt="markdown")
                with open(out, "w", encoding="utf-8") as f:
                    f.write(md)
                QMessageBox.information(self, "导出完成", f"整改计划已保存至 {out}")

except ImportError:
    AdminLoginDialog = None
    CameraCaptureDialog = None
    open_real_capture_dialog = None
    SchedulerAndReportControls = None
    Top5InfraredHotspotCard = None
    CameraLedgerWidget = None
    OpsKnowledgeBaseWidget = None
    FederationAndAlertsWidget = None
    PatrolAndTicketsWidget = None
    NotificationAndBackupWidget = None
    ShiftHandoverWidget = None
    ComplianceAndRulesWidget = None
    OncallAndFirmwareWidget = None
