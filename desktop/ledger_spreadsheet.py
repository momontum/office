"""XLSX conversion at the desktop boundary so the HTTP API keeps its CSV contract."""
from __future__ import annotations

import csv
import io
from pathlib import Path
from zipfile import ZipFile

from security_headers import SecurityPolicy

IMPORT_LIMIT = SecurityPolicy().max_body_bytes
WORKBOOK_LIMIT = 8 * 1024 * 1024
WORKBOOK_EXPANDED_LIMIT = 32 * 1024 * 1024
MAX_ROWS = 10_001  # Includes the header.
MAX_COLUMNS = 128
XLSX_FILTER = "Excel 工作簿 (*.xlsx)"
CSV_FILTER = "CSV (*.csv)"
LEDGER_FILE_FILTER = f"{XLSX_FILTER};;{CSV_FILTER}"


def save_path_with_suffix(path: str, selected_filter: str) -> str:
    if Path(path).suffix:
        return path
    return path + (".csv" if selected_filter == CSV_FILTER else ".xlsx")


def load_ledger_file(path: str) -> bytes:
    """Return a single immutable CSV payload for preview and confirmation."""
    suffix = Path(path).suffix.lower()
    if suffix not in (".csv", ".xlsx"):
        raise ValueError("请选择 .xlsx 或 UTF-8 .csv 文件。")
    limit = IMPORT_LIMIT if suffix == ".csv" else WORKBOOK_LIMIT
    with open(path, "rb") as source:
        raw = source.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f"文件超过 {limit // (1024 * 1024)} MiB 上限。")
    if suffix == ".xlsx":
        return _xlsx_to_csv(raw)
    return raw


def _xlsx_to_csv(raw: bytes) -> bytes:
    try:
        from openpyxl import load_workbook
        from openpyxl.xml import DEFUSEDXML
    except ImportError as exc:
        raise ValueError("当前安装缺少 Excel 读取组件，请使用 CSV 或更新 Office。") from exc
    if not DEFUSEDXML:
        raise ValueError("当前安装缺少安全的 Excel XML 读取组件，请使用 CSV 或更新 Office。")

    try:
        with ZipFile(io.BytesIO(raw)) as archive:
            members = archive.infolist()
            if (len(members) > 512
                    or sum(member.file_size for member in members) > WORKBOOK_EXPANDED_LIMIT):
                raise ValueError("工作簿解压后超出导入上限。")
        book = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
    except ValueError as exc:
        raise ValueError("无法读取 Excel 工作簿或工作簿超过导入上限。") from exc
    except Exception as exc:
        raise ValueError("无法读取 Excel 工作簿，请重新另存为 .xlsx。") from exc

    try:
        if not book.worksheets:
            raise ValueError("Excel 工作簿没有可导入的工作表。")
        sheet = book.worksheets[0]
        sheet.reset_dimensions()
        output = io.BytesIO()
        csv_line = io.StringIO(newline="")
        writer = csv.writer(csv_line)
        for row_number, row in enumerate(sheet.iter_rows(), start=1):
            if row_number > MAX_ROWS:
                raise ValueError(f"Excel 最多支持 {MAX_ROWS - 1:,} 条数据行，请分批导入。")
            values = []
            for column, cell in enumerate(row, start=1):
                value = cell.value
                if cell.data_type in ("f", "e") or (value is not None and type(value) not in (str, int, float)):
                    raise ValueError(f"Excel 第 {row_number} 行、第 {column} 列含公式、错误或不支持的类型，请改为文本。")
                values.append(value)
            while values and values[-1] is None:
                values.pop()
            if len(values) > MAX_COLUMNS:
                raise ValueError(f"Excel 第 {row_number} 行超过 {MAX_COLUMNS} 列。")
            if row_number == 1:
                width = len(values)
            elif len(values) < width:
                values.extend([None] * (width - len(values)))
            writer.writerow(values)
            output.write(csv_line.getvalue().encode("utf-8"))
            if output.tell() > IMPORT_LIMIT:
                raise ValueError("转换后的数据超过 1 MiB，请分批导入。")
            csv_line.seek(0)
            csv_line.truncate()
        return output.getvalue()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("无法读取 Excel 工作表，请检查文件或重新另存为 .xlsx。") from exc
    finally:
        book.close()


def save_ledger_export(path: str, csv_bytes: bytes) -> None:
    destination = Path(path)
    if destination.suffix.lower() == ".csv":
        destination.write_bytes(csv_bytes)
        return
    if destination.suffix.lower() != ".xlsx":
        raise ValueError("保存文件必须使用 .xlsx 或 .csv 扩展名。")
    try:
        from openpyxl import Workbook
        from openpyxl.cell import WriteOnlyCell
    except ImportError as exc:
        raise ValueError("当前安装缺少 Excel 导出组件，请改存 CSV 或更新 Office。") from exc

    book = Workbook(write_only=True)
    sheet = book.create_sheet("摄像头台账")
    sheet.freeze_panes = "A2"
    rows = csv.reader(io.StringIO(csv_bytes.decode("utf-8-sig"), newline=""))
    for row in rows:
        cells = []
        for value in row:
            cell = WriteOnlyCell(sheet, value=value)
            # Prevent formulas and preserve values such as channels with leading zeroes.
            cell.data_type = "s"
            cells.append(cell)
        sheet.append(cells)
    result = io.BytesIO()
    book.save(result)
    destination.write_bytes(result.getvalue())
