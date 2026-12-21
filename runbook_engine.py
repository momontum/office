"""P266: 运维排障 Runbook 自动化工作流引擎（告警/点位触发 -> 自动诊断与抓图复核 -> 处置单草稿落库）"""
from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Dict, List, Optional

from ir_camera_adapter import CameraCaptureManager, CaptureRequest


def _render_runbook_markdown(exec_record: Dict[str, Any]) -> str:
    steps = exec_record.get("steps", [])
    kbs = exec_record.get("matched_kb", [])
    lines = [
        f"# 运维自动化排障处置单 (Runbook #{exec_record.get('id', '-')})",
        "",
        f"- 触发类型：`{exec_record['trigger_type']}` | 目标：`{exec_record['target_ref']}`",
        f"- 执行时间（UTC）：`{exec_record['created_at']}` | 结论：**`{exec_record['verdict']}`**",
        f"- 耗时：`{exec_record['elapsed_ms']} ms` | 执行人：`{exec_record['actor']}`",
        "",
        "## 一、自动化诊断流水线步骤",
        "",
    ]
    for idx, st in enumerate(steps, start=1):
        lines.append(f"{idx}. **[{st['status'].upper()}] {st['name']}**：{st['summary']}")

    lines.extend(["", "## 二、匹配运维知识库处置步骤", ""])
    if kbs:
        for kb in kbs:
            lines.append(f"- **#{kb['id']} {kb['symptom']}**：{kb['solution']}")
    else:
        lines.append("- 未命中直接知识库条目，建议现场核查汇集屏柜交换机与供电状态。")

    lines.extend([
        "",
        "## 三、值班员复核清单（草稿）",
        "",
        "- [ ] 核对汇集屏柜通道号与物理端口一致性",
        "- [ ] 确认现场测温点发射率与环境温度补偿",
        "- [ ] 处置完毕后在工单台执行 `RESOLVE` 并补充闭环备注",
    ])
    return "\n".join(lines) + "\n"


def save_runbook_execution(conn: sqlite3.Connection, rec: Dict[str, Any]) -> Dict[str, Any]:
    draft_md = _render_runbook_markdown(rec)
    cur = conn.execute(
        "INSERT INTO runbook_executions(trigger_type, target_ref, actor, verdict, elapsed_ms, "
        "steps_json, matched_kb_json, draft_md, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            rec["trigger_type"],
            rec["target_ref"],
            rec["actor"],
            rec["verdict"],
            rec["elapsed_ms"],
            json.dumps(rec["steps"], ensure_ascii=False),
            json.dumps(rec["matched_kb"], ensure_ascii=False),
            draft_md,
            rec["created_at"],
        ),
    )
    conn.commit()
    exec_id = int(cur.lastrowid)
    rec["id"] = exec_id
    draft_md = _render_runbook_markdown(rec)
    conn.execute("UPDATE runbook_executions SET draft_md=? WHERE id=?", (draft_md, exec_id))
    conn.commit()
    rec["draft_md"] = draft_md
    return rec


def list_runbook_executions(conn: sqlite3.Connection, limit: int = 20) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 100))
    rows = conn.execute(
        "SELECT id, trigger_type, target_ref, actor, verdict, elapsed_ms, created_at "
        "FROM runbook_executions ORDER BY id DESC LIMIT ?",
        (safe_limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_runbook_execution(conn: sqlite3.Connection, exec_id: int) -> Optional[Dict[str, Any]]:
    row = conn.execute("SELECT * FROM runbook_executions WHERE id = ?", (exec_id,)).fetchone()
    if not row:
        return None
    item = dict(row)
    item["steps"] = json.loads(item.pop("steps_json", "[]") or "[]")
    item["matched_kb"] = json.loads(item.pop("matched_kb_json", "[]") or "[]")
    return item


class RunbookWorkflowEngine:
    """将台账定位、抓图诊断、抓图复核与知识库排障串联为一步自动化处置工作流。"""

    def __init__(self, *, repo: Any, capture_manager: CameraCaptureManager, alert_hub: Any = None) -> None:
        self.repo = repo
        self.capture_manager = capture_manager
        self.alert_hub = alert_hub

    def execute(
        self,
        *,
        actor: str = "admin",
        camera_id: Optional[int] = None,
        ticket_id: Optional[int] = None,
        run_capture_verify: bool = True,
        driver: str = "simulated",
        simulate_mode: str = "normal",
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        steps: List[Dict[str, Any]] = []
        target_cam: Optional[Dict[str, Any]] = None
        target_ticket: Optional[Dict[str, Any]] = None
        kb_keywords: List[str] = ["抓图", "离线"]

        # Step 1: 解析触发上下文（工单或摄像头 ID）
        if ticket_id is not None:
            tickets = self.repo.list_alert_tickets(limit=200)
            target_ticket = next((t for t in tickets if int(t["id"]) == int(ticket_id)), None)
            if not target_ticket:
                raise LookupError(f"TICKET_NOT_FOUND:{ticket_id}")
            trigger_type = "alert_ticket"
            target_ref = f"ticket#{ticket_id}:{target_ticket['alertname']}"
            kb_keywords.append(str(target_ticket.get("alertname", "")))
            steps.append({
                "name": "工单上下文加载",
                "status": "ok",
                "summary": f"已加载工单 #{ticket_id} [{target_ticket['status']}] {target_ticket['cabinet']}/{target_ticket['camera_name']}",
            })
            # 反查关联摄像头台账
            cams = self.repo.query_cameras()
            target_cam = next(
                (c for c in cams if c["camera_name"] == target_ticket.get("camera_name") or (target_ticket.get("cabinet") and target_ticket["cabinet"] in c["cabinet"])),
                None,
            )
        else:
            cid = int(camera_id or 1)
            target_cam = self.repo.get_camera(cid)
            if not target_cam:
                raise LookupError(f"CAMERA_NOT_FOUND:{cid}")
            trigger_type = "camera_diagnostic"
            target_ref = f"camera#{cid}:{target_cam['cabinet']}/{target_cam['channel_no']}"
            steps.append({
                "name": "台账点位定位",
                "status": "ok",
                "summary": f"定位 {target_cam['cabinet']} [{target_cam['channel_no']}] {target_cam['camera_name']} ({target_cam['ip_address']}, {target_cam['status']})",
            })

        # Step 2: 红外抓图故障诊断 (IR-09)
        diag = self.repo.diagnose_ir_capture(active_probe=False)
        related_findings = [
            f for f in diag.get("findings", [])
            if (not target_cam) or f.get("camera_name") == target_cam["camera_name"] or f.get("cabinet") == target_cam["cabinet"]
        ]
        steps.append({
            "name": "静态抓图与通道冲突诊断",
            "status": "warn" if related_findings else "ok",
            "summary": f"全局检出 {diag['findings_count']} 项，关联当前目标 {len(related_findings)} 项",
            "findings": related_findings,
        })

        # Step 3: 可选抓图测温复核
        capture_failed = False
        overtemp_detected = False
        if run_capture_verify and target_cam:
            cap_res = self.capture_manager.capture(
                CaptureRequest(
                    camera_id=target_cam["id"],
                    camera_name=target_cam["camera_name"],
                    cabinet=target_cam["cabinet"],
                    channel_no=target_cam["channel_no"],
                    ip_address=target_cam["ip_address"],
                    driver=driver,
                    simulate_mode=simulate_mode,
                )
            )
            if cap_res.ok:
                overtemp_detected = bool(cap_res.max_temp_c is not None and cap_res.max_temp_c >= 75.0)
                steps.append({
                    "name": "现场抓图测温复核",
                    "status": "warn" if overtemp_detected else "ok",
                    "summary": f"复核抓图成功 ({cap_res.snapshot_bytes} bytes)，最高温 {cap_res.max_temp_c}°C",
                })
            else:
                capture_failed = True
                steps.append({
                    "name": "现场抓图测温复核",
                    "status": "failed",
                    "summary": f"复核抓图失败 [{cap_res.error_code}]: {cap_res.error_detail}",
                })
        else:
            steps.append({"name": "现场抓图测温复核", "status": "skipped", "summary": "按参数跳过或未关联具体摄像头"})

        # Step 4: 匹配运维知识库
        matched_map: Dict[int, Dict[str, Any]] = {}
        for kw in kb_keywords:
            if not kw:
                continue
            for art in self.repo.search_kb(kw):
                matched_map[int(art["id"])] = art
        matched_kb = list(matched_map.values())
        steps.append({
            "name": "运维知识库排障匹配",
            "status": "ok",
            "summary": f"匹配到 {len(matched_kb)} 条历史排障方案",
        })

        verdict = "escalate_field_check" if (capture_failed or overtemp_detected or related_findings) else "verified_normal"
        record = {
            "trigger_type": trigger_type,
            "target_ref": target_ref,
            "actor": actor,
            "verdict": verdict,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
            "steps": steps,
            "matched_kb": matched_kb,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        saved = self.repo.save_runbook_execution(record)
        if self.alert_hub:
            self.alert_hub.publish(
                event_type="system_info",
                severity="warning" if verdict != "verified_normal" else "info",
                source=f"Runbook#{saved['id']}",
                message=f"自动化排障完成 ({target_ref}) -> {verdict}",
                payload={"execution_id": saved["id"], "verdict": verdict, "target_ref": target_ref},
            )
        return saved
