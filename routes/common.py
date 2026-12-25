"""Shared version values and anchored route patterns."""
import re

MCP_PROTOCOL_VERSION = "2025-03-26"
from app_version import APP_VERSION as SERVER_VERSION
_RE_CAMERA_ID = re.compile(r"^/api/v1/cameras/(\d+)$")
_RE_KB_ID = re.compile(r"^/api/v1/kb/articles/(\d+)$")
_RE_IR_HISTORY = re.compile(r"^/api/v1/ir/cameras/(\d+)/history$")
_RE_IR_THRESHOLD_ID = re.compile(r"^/api/v1/ir/thresholds/(\d+)$")
_RE_FED_NODE_ID = re.compile(r"^/api/v1/federation/nodes/(\d+)$")
_RE_PATROL_REPORT = re.compile(r"^/api/v1/patrol/runs/(\d+)/report$")
_RE_TICKET_ACK = re.compile(r"^/api/v1/alerts/tickets/(\d+)/ack$")
_RE_SILENCE_ID = re.compile(r"^/api/v1/alerts/silences/(\d+)$")
_RE_RUNBOOK_ID = re.compile(r"^/api/v1/runbooks/executions/(\d+)$")
_RE_REV_ROLLBACK = re.compile(r"^/api/v1/cameras/revisions/(\d+)/rollback$")
_RE_SYNC_PREVIEW_APPLY = re.compile(r"^/api/v1/sync/preview-sessions/(\d+)/apply$")
_RE_FIELD_RULE_ID = re.compile(r"^/api/v1/cameras/field-rules/(\d+)$")
_RE_CAMERA_TIMELINE = re.compile(r"^/api/v1/cameras/(\d+)/timeline$")
_RE_ONCALL_SHIFT_ID = re.compile(r"^/api/v1/oncall/shifts/(\d+)$")
_RE_ARCHIVE_ID = re.compile(r"^/api/v1/reports/archives/(\d+)$")
_RE_TAG_PROBE = re.compile(r"^/api/v1/cameras/tags/([^/]+)/probe$")
_RE_TAG_CSV = re.compile(r"^/api/v1/cameras/tags/([^/]+)/export/csv$")
_RE_RB_TRIGGER_ID = re.compile(r"^/api/v1/runbooks/auto-triggers/(\d+)$")
_RE_NTF_CHANNEL_ID = re.compile(r"^/api/v1/notifications/channels/(\d+)$")
_RE_MNT_COMPLETE = re.compile(r"^/api/v1/maintenance/windows/(\d+)/complete$")
_RE_SHF_ACK = re.compile(r"^/api/v1/handovers/(\d+)/ack$")
