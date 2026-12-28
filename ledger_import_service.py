"""P211: 摄像头台账模板导出、自定义字段治理（备注置尾）与批量导入预校验/事务提交引擎"""
from __future__ import annotations

import csv
import io
import ipaddress
import json
import sqlite3
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


CORE_HEADERS: Tuple[str, ...] = (
    "汇集屏柜",
    "通道号",
    "摄像头名称",
    "IP地址",
    "在线状态",
)
TAIL_HEADER = "备注"

HEADER_TO_FIELD = {
    "汇集屏柜": "cabinet",
    "通道号": "channel_no",
    "摄像头名称": "camera_name",
    "IP地址": "ip_address",
    "在线状态": "status",
    "备注": "remark",
}


def build_ordered_headers(custom_fields: Optional[Sequence[str]] = None) -> List[str]:
    """生成标准表头：核心字段 + 自定义扩展字段（去重）+ 固定以“备注”收尾。"""
    headers = list(CORE_HEADERS)
    seen = set(headers) | {TAIL_HEADER}
    if custom_fields:
        for col in custom_fields:
            clean = str(col).strip()
            if clean and clean not in seen:
                headers.append(clean)
                seen.add(clean)
    headers.append(TAIL_HEADER)
    return headers


def generate_csv_template(
    custom_fields: Optional[Sequence[str]] = None,
    include_sample_row: bool = True,
) -> bytes:
    """生成带 UTF-8 BOM 的 CSV 模板字节流，Windows Excel 双击打开不乱码。"""
    headers = build_ordered_headers(custom_fields)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(headers)
    if include_sample_row:
        sample_map = {
            "汇集屏柜": "A1-汇集屏柜",
            "通道号": "CH-09",
            "摄像头名称": "示例_主变3号红外枪机",
            "IP地址": "192.168.10.39",
            "在线状态": "online",
            "备注": "示例行，可覆盖或删除",
        }
        writer.writerow([sample_map.get(h, "") for h in headers])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


@dataclass
class RowIssue:
    row_number: int
    field: str
    code: str
    message: str


@dataclass
class ParsedCameraRow:
    row_number: int
    cabinet: str
    channel_no: str
    camera_name: str
    ip_address: str
    status: str
    remark: str
    custom_attrs: Dict[str, str] = field(default_factory=dict)


@dataclass
class ImportPreviewReport:
    valid: bool
    total_rows: int
    valid_rows: int
    error_rows: int
    headers: List[str]
    custom_fields: List[str]
    issues: List[RowIssue] = field(default_factory=list)
    normalized_rows: List[ParsedCameraRow] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "valid": self.valid,
            "total_rows": self.total_rows,
            "valid_rows": self.valid_rows,
            "error_rows": self.error_rows,
            "headers": self.headers,
            "custom_fields": self.custom_fields,
            "issues": [asdict(i) for i in self.issues],
            "preview_sample": [asdict(r) for r in self.normalized_rows[:20]],
        }


def preview_csv_import(
    csv_bytes: bytes,
    existing_cabinet_channels: Optional[Sequence[Tuple[str, str]]] = None,
) -> ImportPreviewReport:
    """解析并校验 CSV 台账文件，检查必填项、IP 合法性、通道冲突及表尾“备注”规范。"""
    try:
        text = csv_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        issue = RowIssue(0, "file", "INVALID_ENCODING", "请将 CSV 保存为 UTF-8 编码")
        return ImportPreviewReport(False, 0, 0, 0, [], [], [issue], [])

    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        raw_headers = [header.strip() for header in next(reader, [])]
        return _preview_csv_rows(reader, raw_headers, existing_cabinet_channels)
    except csv.Error:
        issue = RowIssue(max(1, reader.line_num), "row", "INVALID_CSV", "CSV 引号格式无效或单元格过长")
        return ImportPreviewReport(False, 0, 0, 0, [], [], [issue], [])


def _preview_csv_rows(
    reader: Iterable[List[str]],
    raw_headers: List[str],
    existing_cabinet_channels: Optional[Sequence[Tuple[str, str]]],
) -> ImportPreviewReport:
    issues: List[RowIssue] = []
    if not raw_headers:
        issues.append(RowIssue(0, "header", "EMPTY_HEADER", "模板缺少表头行"))
        return ImportPreviewReport(False, 0, 0, 0, [], [], issues, [])

    if not all(raw_headers):
        issues.append(RowIssue(1, "header", "EMPTY_COLUMN_NAME", "表头包含空白列名"))
    if len(set(raw_headers)) != len(raw_headers):
        issues.append(RowIssue(1, "header", "DUPLICATE_HEADERS", "表头包含重复列名"))

    missing_core = [h for h in CORE_HEADERS if h not in raw_headers]
    if missing_core:
        issues.append(RowIssue(1, "header", "MISSING_CORE_HEADERS", f"缺少核心列: {', '.join(missing_core)}"))

    if TAIL_HEADER not in raw_headers:
        issues.append(RowIssue(1, "header", "MISSING_REMARK_HEADER", "缺少“备注”列"))
    elif raw_headers[-1] != TAIL_HEADER:
        issues.append(RowIssue(1, "header", "REMARK_NOT_LAST", f"“备注”必须位于最后一列，当前最后一列为: {raw_headers[-1]}"))

    custom_fields = [h for h in raw_headers if h not in HEADER_TO_FIELD]
    existing_set = {(c.strip(), ch.strip()) for c, ch in (existing_cabinet_channels or ())}
    batch_seen: Dict[Tuple[str, str], int] = {}

    normalized: List[ParsedCameraRow] = []
    total_rows = 0
    error_row_nums = set()

    for idx, values in enumerate(reader, start=2):
        if not any(value.strip() for value in values):
            continue
        total_rows += 1
        if len(values) != len(raw_headers):
            issues.append(RowIssue(idx, "row", "COLUMN_COUNT_MISMATCH",
                                   f"第 {idx} 行有 {len(values)} 列，表头有 {len(raw_headers)} 列"))
            error_row_nums.add(idx)
            continue
        raw_row = dict(zip(raw_headers, values))
        row_ok = True

        cabinet = (raw_row.get("汇集屏柜") or "").strip()
        channel_no = (raw_row.get("通道号") or "").strip()
        camera_name = (raw_row.get("摄像头名称") or "").strip()
        ip_address = (raw_row.get("IP地址") or "").strip()
        status = (raw_row.get("在线状态") or "online").strip().lower()
        remark = (raw_row.get("备注") or "").strip()

        for fname, val in (
            ("汇集屏柜", cabinet),
            ("通道号", channel_no),
            ("摄像头名称", camera_name),
            ("IP地址", ip_address),
        ):
            if not val:
                issues.append(RowIssue(idx, fname, "REQUIRED_EMPTY", f"第 {idx} 行缺少必填字段「{fname}」"))
                row_ok = False

        if ip_address:
            try:
                ipaddress.ip_address(ip_address)
            except ValueError:
                issues.append(RowIssue(idx, "IP地址", "INVALID_IP", f"第 {idx} 行 IP 地址非法: {ip_address}"))
                row_ok = False

        if status not in ("online", "offline"):
            issues.append(RowIssue(idx, "在线状态", "INVALID_STATUS", f"第 {idx} 行在线状态仅允许 online/offline，当前为: {status}"))
            row_ok = False

        key = (cabinet, channel_no)
        if cabinet and channel_no:
            if key in batch_seen:
                issues.append(
                    RowIssue(idx, "通道号", "DUPLICATE_IN_BATCH", f"第 {idx} 行与第 {batch_seen[key]} 行存在重复屏柜通道: {cabinet}/{channel_no}")
                )
                row_ok = False
            else:
                batch_seen[key] = idx
            if key in existing_set:
                issues.append(
                    RowIssue(idx, "通道号", "CONFLICT_EXISTING", f"第 {idx} 行与台账既有记录冲突: {cabinet}/{channel_no}")
                )
                row_ok = False

        custom_attrs = {cf: (raw_row.get(cf) or "").strip() for cf in custom_fields}

        if row_ok:
            normalized.append(
                ParsedCameraRow(
                    row_number=idx,
                    cabinet=cabinet,
                    channel_no=channel_no,
                    camera_name=camera_name,
                    ip_address=ip_address,
                    status=status,
                    remark=remark,
                    custom_attrs=custom_attrs,
                )
            )
        else:
            error_row_nums.add(idx)

    has_header_err = any(i.row_number <= 1 for i in issues)
    valid = (not has_header_err) and (len(error_row_nums) == 0) and (total_rows > 0)
    if total_rows == 0 and not has_header_err:
        issues.append(RowIssue(0, "rows", "EMPTY_DATA", "未检测到有效数据行"))

    return ImportPreviewReport(
        valid=valid,
        total_rows=total_rows,
        valid_rows=len(normalized),
        error_rows=len(error_row_nums),
        headers=raw_headers,
        custom_fields=custom_fields,
        issues=issues,
        normalized_rows=normalized,
    )


def commit_import_transaction(
    conn: sqlite3.Connection,
    rows: Sequence[ParsedCameraRow],
    *,
    mode: str = "insert_only",  # insert_only | upsert
) -> Dict[str, Any]:
    """原子事务写入 camera_ledger（含自定义扩展属性 JSON 列），任一行异常整体回滚。"""
    inserted = 0
    updated = 0
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE;")
    try:
        for r in rows:
            extra_json = json.dumps(r.custom_attrs, ensure_ascii=False)
            existing = cur.execute(
                "SELECT id FROM camera_ledger WHERE cabinet = ? AND channel_no = ?",
                (r.cabinet, r.channel_no),
            ).fetchone()
            if existing:
                if mode == "upsert":
                    cur.execute(
                        "UPDATE camera_ledger SET camera_name=?, ip_address=?, status=?, remark=?, custom_attrs_json=? WHERE id=?",
                        (r.camera_name, r.ip_address, r.status, r.remark, extra_json, existing[0]),
                    )
                    updated += 1
                else:
                    raise ValueError(f"DUPLICATE_CAMERA:{r.cabinet}/{r.channel_no}")
            else:
                cur.execute(
                    "INSERT INTO camera_ledger(cabinet, channel_no, camera_name, ip_address, status, remark, custom_attrs_json) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (r.cabinet, r.channel_no, r.camera_name, r.ip_address, r.status, r.remark, extra_json),
                )
                inserted += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"committed": True, "inserted": inserted, "updated": updated, "total": inserted + updated}
