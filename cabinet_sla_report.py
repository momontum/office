"""P402: 汇集屏柜维度 SLA 可用率与工单 MTTR 统计报表引擎"""
from __future__ import annotations

import calendar
import csv
import io
import sqlite3
import time
from typing import Any, Dict, List, Optional


def _parse_utc(ts: str) -> Optional[float]:
    if not ts:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S"):
        try:
            return float(calendar.timegm(time.strptime(ts.strip(), fmt)))
        except ValueError:
            continue
    return None


def _sla_grade(avail_pct: float, firing_cnt: int) -> str:
    if avail_pct >= 99.0 and firing_cnt == 0:
        return "A"
    if avail_pct >= 90.0 and firing_cnt <= 1:
        return "B"
    if avail_pct >= 75.0:
        return "C"
    return "D"


def build_cabinet_sla_report(conn: sqlite3.Connection) -> Dict[str, Any]:
    cams = [
        dict(r)
        for r in conn.execute(
            "SELECT id, cabinet, status FROM camera_ledger WHERE deleted_at IS NULL"
        ).fetchall()
    ]
    tickets = [
        dict(r)
        for r in conn.execute(
            "SELECT id, cabinet, status, created_at, resolved_at FROM alert_tickets"
        ).fetchall()
    ]
    hotspots = [
        dict(r)
        for r in conn.execute(
            "SELECT cabinet, max_temp_c, threshold_c FROM ir_hotspots"
        ).fetchall()
    ]

    cab_names = sorted({
        str(x.get("cabinet") or "未分配屏柜")
        for x in (cams + tickets + hotspots)
        if str(x.get("cabinet") or "").strip()
    })

    items: List[Dict[str, Any]] = []
    all_mttr: List[float] = []

    for cab in cab_names:
        c_list = [c for c in cams if str(c.get("cabinet") or "") == cab]
        total_cams = len(c_list)
        online_cams = sum(1 for c in c_list if str(c.get("status")) == "online")
        avail_pct = round((online_cams / total_cams) * 100.0, 2) if total_cams > 0 else 100.0

        t_list = [t for t in tickets if str(t.get("cabinet") or "") == cab]
        firing_cnt = sum(1 for t in t_list if str(t.get("status")) == "firing")
        resolved_cnt = sum(1 for t in t_list if str(t.get("status")) == "resolved")

        mttr_samples: List[float] = []
        for t in t_list:
            if str(t.get("status")) == "resolved" and t.get("resolved_at"):
                t0 = _parse_utc(str(t.get("created_at") or ""))
                t1 = _parse_utc(str(t.get("resolved_at") or ""))
                if t0 is not None and t1 is not None and t1 >= t0:
                    mins = round((t1 - t0) / 60.0, 2)
                    mttr_samples.append(mins)
                    all_mttr.append(mins)

        mttr_min = round(sum(mttr_samples) / len(mttr_samples), 2) if mttr_samples else 0.0
        ir_alerts = sum(
            1 for h in hotspots
            if str(h.get("cabinet") or "") == cab and float(h["max_temp_c"]) >= float(h["threshold_c"])
        )
        grade = _sla_grade(avail_pct, firing_cnt)

        items.append({
            "cabinet": cab,
            "total_cameras": total_cams,
            "online_cameras": online_cams,
            "availability_pct": avail_pct,
            "ir_overtemp_events": ir_alerts,
            "tickets_total": len(t_list),
            "tickets_firing": firing_cnt,
            "tickets_resolved": resolved_cnt,
            "mttr_minutes": mttr_min,
            "sla_grade": grade,
        })

    overall_avail = round(
        (sum(i["online_cameras"] for i in items) / max(1, sum(i["total_cameras"] for i in items))) * 100.0, 2
    ) if items else 100.0
    overall_mttr = round(sum(all_mttr) / len(all_mttr), 2) if all_mttr else 0.0

    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cabinet_count": len(items),
        "overall_availability_pct": overall_avail,
        "overall_mttr_minutes": overall_mttr,
        "items": items,
    }


def render_cabinet_sla_markdown(report: Dict[str, Any]) -> str:
    lines = [
        "# 汇集屏柜 SLA 可用率与工单 MTTR 统计报表",
        "",
        f"- 生成时间（UTC）：`{report['generated_at']}`",
        f"- 全站综合可用率：**{report['overall_availability_pct']}%** | 平均修复时长（MTTR）：**{report['overall_mttr_minutes']} 分钟**",
        "",
        "| 汇集屏柜 | 在线/总数 | 可用率 | 红外越限 | 活跃/已闭环工单 | MTTR(分) | SLA 等级 |",
        "| :--- | :---: | ---: | ---: | :---: | ---: | :---: |",
    ]
    for i in report.get("items", []):
        lines.append(
            f"| {i['cabinet']} | {i['online_cameras']}/{i['total_cameras']} | {i['availability_pct']}% | "
            f"{i['ir_overtemp_events']} | {i['tickets_firing']}/{i['tickets_resolved']} | {i['mttr_minutes']} | **{i['sla_grade']}** |"
        )
    return "\n".join(lines) + "\n"


def render_cabinet_sla_csv(report: Dict[str, Any]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(["汇集屏柜", "在线数", "总点位数", "可用率(%)", "红外越限次数", "活跃工单", "已闭环工单", "MTTR(分钟)", "SLA等级"])
    for i in report.get("items", []):
        # A cabinet label is user input. Spreadsheet programs can evaluate CSV cells.
        cabinet = str(i["cabinet"])
        if cabinet.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
            cabinet = "'" + cabinet
        w.writerow([
            cabinet,
            i["online_cameras"],
            i["total_cameras"],
            i["availability_pct"],
            i["ir_overtemp_events"],
            i["tickets_firing"],
            i["tickets_resolved"],
            i["mttr_minutes"],
            i["sla_grade"],
        ])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")
