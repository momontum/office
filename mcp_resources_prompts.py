"""P277: MCP Resources & Prompts 协议扩展模块（5 个只读运维资源 URI + 3 个标准化排障 Prompt 模板）"""
from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from ir_observability import render_prometheus_metrics
from support_bundle import evaluate_site_health_check


class McpResourcesAndPrompts:
    """为 StreamableMcpCore 提供标准的 resources/list, resources/read, prompts/list, prompts/get 实现。"""

    def __init__(self, *, repo: Any, server_ref: Any = None) -> None:
        self.repo = repo
        self.server_ref = server_ref

        self._resources: List[Dict[str, str]] = [
            {
                "uri": "ops://ledger/cameras",
                "name": "Camera Ledger Snapshot",
                "description": "当前未删除摄像头台账完整列表（含汇集屏柜、通道号、IP、在线状态与备注）",
                "mimeType": "application/json",
            },
            {
                "uri": "ops://ir/hotspots/top5",
                "name": "Infrared Top-5 Hotspots",
                "description": "当前红外测温最高温 Top-5 热点及越限告警状态",
                "mimeType": "application/json",
            },
            {
                "uri": "ops://metrics/prometheus",
                "name": "Prometheus Metrics Exposition",
                "description": "标准 Prometheus 0.0.4 格式实时监控指标（在线率、温度、工单积压、巡检与存储）",
                "mimeType": "text/plain",
            },
            {
                "uri": "ops://diagnostics/health-check",
                "name": "Site 8-Dimension Health Check",
                "description": "8 维度全站健康体检评分（0-100 / A-D 等级）",
                "mimeType": "application/json",
            },
            {
                "uri": "ops://patrol/latest-report",
                "name": "Latest Patrol Daily Report",
                "description": "最近一次定时巡检生成的 Markdown 巡检日报正文",
                "mimeType": "text/markdown",
            },
        ]

        self._prompts: List[Dict[str, Any]] = [
            {
                "name": "ir_hotspot_triage",
                "description": "基于当前红外测温 Top-5 热点与知识库生成标准化超温排障指导 Prompt",
                "arguments": [
                    {"name": "cabinet", "description": "可选：聚焦指定汇集屏柜", "required": False},
                ],
            },
            {
                "name": "daily_patrol_briefing",
                "description": "汇总最新巡检日报、未闭环告警工单与全站健康分，生成值班交接简报 Prompt",
                "arguments": [],
            },
            {
                "name": "camera_offline_recovery",
                "description": "针对当前离线摄像头清单与知识库方案生成现场恢复操作清单 Prompt",
                "arguments": [
                    {"name": "cabinet", "description": "可选：限定排查的汇集屏柜关键字", "required": False},
                ],
            },
        ]

    def list_resources(self) -> List[Dict[str, str]]:
        return list(self._resources)

    def read_resource(self, uri: str) -> Optional[Dict[str, Any]]:
        if uri == "ops://ledger/cameras":
            data = self.repo.query_cameras()
            return {"contents": [{"uri": uri, "mimeType": "application/json", "text": json.dumps(data, ensure_ascii=False, indent=2)}]}

        if uri == "ops://ir/hotspots/top5":
            data = self.repo.query_top_hotspots(limit=5)
            return {"contents": [{"uri": uri, "mimeType": "application/json", "text": json.dumps(data, ensure_ascii=False, indent=2)}]}

        if uri == "ops://metrics/prometheus":
            recent_runs = self.repo.list_patrol_runs(limit=1)
            uptime = (time.time() - self.server_ref.started_at) if self.server_ref else 0.0
            sessions = self.server_ref.mcp.active_session_count() if self.server_ref else 0
            snap_dir = self.server_ref.snapshot_dir if self.server_ref else None
            txt = render_prometheus_metrics(
                cameras=self.repo.query_cameras(),
                hotspots=self.repo.query_top_hotspots(limit=20),
                active_mcp_sessions=sessions,
                uptime_sec=uptime,
                tickets=self.repo.list_alert_tickets(limit=200),
                active_silences_count=len(self.repo.list_alert_silences(include_expired=False)),
                latest_patrol=recent_runs[0] if recent_runs else None,
                storage_status=self.repo.get_retention_status(snapshot_dir=snap_dir),
            )
            return {"contents": [{"uri": uri, "mimeType": "text/plain", "text": txt}]}

        if uri == "ops://diagnostics/health-check":
            hc = evaluate_site_health_check(self.server_ref) if self.server_ref else {"score": 0, "grade": "D"}
            return {"contents": [{"uri": uri, "mimeType": "application/json", "text": json.dumps(hc, ensure_ascii=False, indent=2)}]}

        if uri == "ops://patrol/latest-report":
            rec = self.repo.get_patrol_run(None)
            md = rec["report_md"] if rec else "# 巡检日报\n\n尚未生成巡检记录，请先触发 `/api/v1/patrol/run`。\n"
            return {"contents": [{"uri": uri, "mimeType": "text/markdown", "text": md}]}

        return None

    def list_prompts(self) -> List[Dict[str, Any]]:
        return list(self._prompts)

    def get_prompt(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        args = arguments or {}
        cabinet = str(args.get("cabinet", "")).strip()

        if name == "ir_hotspot_triage":
            hotspots = self.repo.query_top_hotspots(limit=5)
            if cabinet:
                hotspots = [h for h in hotspots if cabinet in str(h.get("cabinet", ""))]
            kb = self.repo.search_kb("红外")
            prompt_text = (
                "请作为工业红外测温与变电站监控运维专家，结合以下实时采集数据给出分级处置方案：\n"
                f"1. 关注屏柜过滤：{cabinet or '全部汇集屏柜'}\n"
                f"2. 当前红外热点数据：{json.dumps(hotspots, ensure_ascii=False)}\n"
                f"3. 本地运维知识库参考：{json.dumps(kb, ensure_ascii=False)}\n"
                "请按紧急程度输出：根因假设、现场核查顺序、是否需要立即降负荷或复核发射率。"
            )
            return {
                "description": "红外测温超温排障提示词（已注入实时热点与知识库）",
                "messages": [{"role": "user", "content": {"type": "text", "text": prompt_text}}],
            }

        if name == "daily_patrol_briefing":
            hc = evaluate_site_health_check(self.server_ref) if self.server_ref else {}
            tickets = self.repo.list_alert_tickets(status="firing", limit=20)
            latest_patrol = self.repo.get_patrol_run(None)
            patrol_summary = latest_patrol["report_md"][:600] if latest_patrol else "尚无巡检日报"
            prompt_text = (
                "请根据以下运维数据撰写一页值班交接简报（不超过 300 字，突出风险与待办）：\n"
                f"- 全站健康评分：{hc.get('score', '-')} ({hc.get('grade', '-')})\n"
                f"- 未确认告警工单数：{len(tickets)}，详情：{json.dumps(tickets[:5], ensure_ascii=False)}\n"
                f"- 最新巡检日报摘要：\n{patrol_summary}\n"
            )
            return {
                "description": "值班交接简报提示词（已注入健康分、工单与日报）",
                "messages": [{"role": "user", "content": {"type": "text", "text": prompt_text}}],
            }

        if name == "camera_offline_recovery":
            offline = self.repo.query_cameras(cabinet=cabinet or None, status="offline")
            kb = self.repo.search_kb("离线")
            prompt_text = (
                "请针对以下离线摄像头台账生成按汇集屏柜分组的现场恢复排查清单（含通道号与光模块检查项）：\n"
                f"- 离线点位（共 {len(offline)} 台）：{json.dumps(offline, ensure_ascii=False)}\n"
                f"- 知识库排障步骤：{json.dumps(kb, ensure_ascii=False)}\n"
            )
            return {
                "description": "离线摄像头恢复排查清单提示词（已注入台账离线点位）",
                "messages": [{"role": "user", "content": {"type": "text", "text": prompt_text}}],
            }

        return None
