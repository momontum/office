"""P292: 台账与红外测温 Excel/CSV 批量导出及按汇集屏柜联合统计报表引擎"""
from __future__ import annotations

import csv
import io
import time
from typing import Any, Dict, List, Optional

from ledger_import_service import HEADER_TO_FIELD, build_ordered_headers


def export_cameras_ledger_csv(cameras: List[Dict[str, Any]]) -> bytes:
    """导出全量未删除摄像头台账 CSV：自动收集全部自定义扩展列，并强制以“备注”列收尾（兼容 Windows Excel 与回导）。"""
    custom_cols: List[str] = []
    seen = set()
    for cam in cameras:
        extra = cam.get("custom_attrs") or {}
        if isinstance(extra, dict):
            for k in extra.keys():
                clean = str(k).strip()
                if clean and clean not in HEADER_TO_FIELD and clean not in seen:
                    custom_cols.append(clean)
                    seen.add(clean)

    headers = build_ordered_headers(custom_cols)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(headers)

    for cam in cameras:
        extra = cam.get("custom_attrs") or {}
        row_map = {
            "汇集屏柜": cam.get("cabinet", ""),
            "通道号": cam.get("channel_no", ""),
            "摄像头名称": cam.get("camera_name", ""),
            "IP地址": cam.get("ip_address", ""),
            "在线状态": cam.get("status", "online"),
            "备注": cam.get("remark", ""),
        }
        if isinstance(extra, dict):
            for key, value in extra.items():
                column = str(key).strip()
                if column and column not in row_map:
                    row_map[column] = str(value)
        writer.writerow([row_map.get(h, "") for h in headers])

    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def export_ir_hotspots_csv(hotspots: List[Dict[str, Any]]) -> bytes:
    """导出红外测温采样热点与越限状态 CSV（UTF-8 BOM 兼容 Windows Excel）。"""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(["汇集屏柜", "摄像头名称", "最高温(°C)", "阈值(°C)", "超限差值(°C)", "告警状态", "采样时间(UTC)"])
    for hs in hotspots:
        temp = float(hs.get("max_temp_c", 0.0))
        thresh = float(hs.get("threshold_c", 75.0))
        delta = round(temp - thresh, 2)
        state = "越限告警" if hs.get("is_alert") == 1 or temp >= thresh else "正常"
        writer.writerow([
            hs.get("cabinet", ""),
            hs.get("camera_name", ""),
            f"{temp:.2f}",
            f"{thresh:.2f}",
            f"{delta:+.2f}",
            state,
            hs.get("sampled_at", ""),
        ])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def build_cabinet_summary_report(
    *,
    cameras: List[Dict[str, Any]],
    hotspots: List[Dict[str, Any]],
    tickets: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """按汇集屏柜联合聚合摄像头在线率、最高红外温度、越限点位数及未闭环告警工单数。"""
    buckets: Dict[str, Dict[str, Any]] = {}

    def _get(cab: str) -> Dict[str, Any]:
        key = cab.strip() or "未分配屏柜"
        if key not in buckets:
            buckets[key] = {
                "cabinet": key,
                "total_cameras": 0,
                "online_cameras": 0,
                "offline_cameras": 0,
                "online_rate_pct": 100.0,
                "max_temp_c": None,
                "ir_alert_points": 0,
                "open_tickets": 0,
                "health_status": "healthy",
            }
        return buckets[key]

    for cam in cameras:
        b = _get(str(cam.get("cabinet", "")))
        b["total_cameras"] += 1
        if cam.get("status") == "online":
            b["online_cameras"] += 1
        else:
            b["offline_cameras"] += 1

    # 按相机去重统计最新最高温，避免历史多次采样重复计入越限点位数
    seen_alert_cams: Dict[str, set[str]] = {}
    for hs in hotspots:
        cab = str(hs.get("cabinet", ""))
        b = _get(cab)
        temp = float(hs.get("max_temp_c", 0.0))
        if b["max_temp_c"] is None or temp > b["max_temp_c"]:
            b["max_temp_c"] = round(temp, 2)
        if hs.get("is_alert") == 1 or temp >= float(hs.get("threshold_c", 75.0)):
            seen_alert_cams.setdefault(b["cabinet"], set()).add(str(hs.get("camera_name", "")))

    for cab_key, cam_set in seen_alert_cams.items():
        buckets[cab_key]["ir_alert_points"] = len(cam_set)

    for tk in tickets:
        if tk.get("status") not in ("firing", "acked"):
            continue
        tk_cab = str(tk.get("cabinet", "")).strip()
        if not tk_cab:
            continue
        matched = False
        for k, b in buckets.items():
            if tk_cab == k or tk_cab in k or k in tk_cab:
                b["open_tickets"] += 1
                matched = True
                break
        if not matched:
            _get(tk_cab)["open_tickets"] += 1

    rows: List[Dict[str, Any]] = []
    for k in sorted(buckets.keys()):
        b = buckets[k]
        tot = b["total_cameras"]
        b["online_rate_pct"] = round((b["online_cameras"] / tot) * 100.0, 1) if tot > 0 else 0.0
        if b["ir_alert_points"] > 0 or b["open_tickets"] > 0:
            b["health_status"] = "critical"
        elif b["offline_cameras"] > 0:
            b["health_status"] = "warning"
        else:
            b["health_status"] = "healthy"
        rows.append(b)

    total_cams = sum(r["total_cameras"] for r in rows)
    total_online = sum(r["online_cameras"] for r in rows)
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cabinet_count": len(rows),
        "totals": {
            "total_cameras": total_cams,
            "online_cameras": total_online,
            "offline_cameras": total_cams - total_online,
            "overall_online_rate_pct": round((total_online / total_cams) * 100.0, 1) if total_cams else 100.0,
            "total_ir_alert_points": sum(r["ir_alert_points"] for r in rows),
            "total_open_tickets": sum(r["open_tickets"] for r in rows),
        },
        "cabinets": rows,
    }


def render_cabinet_summary_csv(report: Dict[str, Any]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(["汇集屏柜", "总点数", "在线数", "离线数", "在线率(%)", "最高红外温(°C)", "越限点位数", "未闭环工单", "状态"])
    for r in report.get("cabinets", []):
        max_t = f"{r['max_temp_c']:.2f}" if r["max_temp_c"] is not None else "-"
        writer.writerow([
            r["cabinet"],
            r["total_cameras"],
            r["online_cameras"],
            r["offline_cameras"],
            f"{r['online_rate_pct']:.1f}",
            max_t,
            r["ir_alert_points"],
            r["open_tickets"],
            r["health_status"],
        ])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def render_cabinet_summary_markdown(report: Dict[str, Any]) -> str:
    t = report["totals"]
    lines = [
        "# 按汇集屏柜台账与红外测温联合统计报表",
        "",
        f"- 统计时间（UTC）：`{report['generated_at']}` | 屏柜总数：**{report['cabinet_count']}**",
        f"- 全局在线率：**{t['online_cameras']}/{t['total_cameras']} ({t['overall_online_rate_pct']}%)** | 越限点位：**{t['total_ir_alert_points']}** | 未闭环工单：**{t['total_open_tickets']}**",
        "",
        "| 汇集屏柜 | 在线 / 总数 | 在线率 | 最高温 (°C) | 越限点位 | 未闭环工单 | 状态 |",
        "| :--- | :---: | ---: | ---: | ---: | ---: | :---: |",
    ]
    for r in report.get("cabinets", []):
        max_t = f"{r['max_temp_c']:.1f}" if r["max_temp_c"] is not None else "-"
        lines.append(
            f"| {r['cabinet']} | {r['online_cameras']}/{r['total_cameras']} | {r['online_rate_pct']:.1f}% | {max_t} | {r['ir_alert_points']} | {r['open_tickets']} | `{r['health_status']}` |"
        )
    return "\n".join(lines) + "\n"
