"""P336: 台账质量问题自动修复建议与 UTF-8 BOM 修复清单 CSV 导出"""
from __future__ import annotations

import csv
import io
import sqlite3
import time
from typing import Any, Dict, List

from ledger_quality_audit import run_ledger_quality_audit


def build_quality_remediation_plan(conn: sqlite3.Connection) -> Dict[str, Any]:
    """基于跨表质量审计结果生成可执行的修复建议与补录草稿。"""
    audit = run_ledger_quality_audit(conn)
    actions: List[Dict[str, Any]] = []

    for issue in audit.get("issues", []):
        code = issue.get("code")
        if code == "INVALID_IP":
            actions.append({
                "priority": "P1",
                "code": code,
                "target": f"camera#{issue.get('camera_id')}",
                "suggestion": "核对机房网段分配表并调用 PUT /api/v1/cameras/{id} 修正为合法 IPv4/IPv6 地址",
                "draft_patch": {"ip_address": "192.168.10.100"},
            })
        elif code == "DUPLICATE_IP":
            cids = issue.get("camera_ids", [])
            actions.append({
                "priority": "P2",
                "code": code,
                "target": f"ip:{issue.get('ip_address')}",
                "suggestion": f"排查共用 IP 的点位 {cids} 是否为 NAT 映射或 DHCP 冲突，必要时调整通道/IP",
                "draft_patch": {"camera_ids": cids},
            })
        elif code == "CHANNEL_CONFLICT":
            actions.append({
                "priority": "P1",
                "code": code,
                "target": f"{issue.get('cabinet')}/{issue.get('channel_no')}",
                "suggestion": "合并或软删除重复通道记录，确保同一汇集屏柜内通道号唯一",
                "draft_patch": {"camera_ids": issue.get("camera_ids", [])},
            })
        elif code == "ORPHAN_THERMOMETRY_SOURCE":
            cname = issue.get("camera_name", "")
            cab = issue.get("cabinet", "待分配屏柜")
            actions.append({
                "priority": "P3",
                "code": code,
                "target": cname,
                "suggestion": "将孤立测温源补录至 camera_ledger 或核对红外相机命名是否与台账一致",
                "draft_patch": {
                    "cabinet": cab,
                    "channel_no": "CH-AUTO",
                    "camera_name": cname,
                    "ip_address": "192.168.10.200",
                    "status": "online",
                },
            })

    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "quality_score": audit["quality_score"],
        "issues_count": audit["issues_count"],
        "actions_count": len(actions),
        "actions": actions,
    }


def export_remediation_plan_csv(plan: Dict[str, Any]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(["优先级", "问题编码", "目标对象", "修复建议"])
    for a in plan.get("actions", []):
        writer.writerow([a.get("priority", ""), a.get("code", ""), a.get("target", ""), a.get("suggestion", "")])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")
