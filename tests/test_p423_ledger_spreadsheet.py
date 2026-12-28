"""Spreadsheet round trips, validation, and import confirmation contracts."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from desktop.ledger_spreadsheet import load_ledger_file, save_ledger_export
from desktop.ops_dashboard_widgets import OpsWorkbenchController
from ledger_import_service import generate_csv_template, preview_csv_import
from reporting_export_service import export_cameras_ledger_csv
from tests import test_p422_camera_batch

try:
    from openpyxl import Workbook, load_workbook
    from openpyxl.xml import DEFUSEDXML
except ImportError:
    DEFUSEDXML = False


class CsvValidationTest(unittest.TestCase):
    def test_reports_invalid_encoding_and_bad_quote(self):
        for raw, code in [(b"\xff", "INVALID_ENCODING"),
                          (generate_csv_template(include_sample_row=False) + b'"unfinished', "INVALID_CSV")]:
            with self.subTest(code=code):
                report = preview_csv_import(raw)
                self.assertFalse(report.valid)
                self.assertEqual(report.issues[0].code, code)

    def test_duplicate_headers_trimmed_lookup_and_inconsistent_width(self):
        source = (
            " 汇集屏柜 , 通道号,摄像头名称,IP地址,在线状态,扩展,备注\n"
            "屏柜,001,相机,192.0.2.1,online,自定义,\n"
            "\n"
            "屏柜,002,相机,192.0.2.2,online,自定义,,溢出\n"
        )
        report = preview_csv_import(source.encode())
        self.assertEqual(report.normalized_rows[0].channel_no, "001")
        self.assertEqual(report.issues[0].row_number, 4)
        self.assertEqual(report.issues[0].code, "COLUMN_COUNT_MISMATCH")
        report = preview_csv_import(source.replace("扩展", " 通道号 ").encode())
        self.assertIn("DUPLICATE_HEADERS", {issue.code for issue in report.issues})
        report = preview_csv_import(source.replace("扩展", "").encode())
        self.assertIn("EMPTY_COLUMN_NAME", {issue.code for issue in report.issues})


@unittest.skipUnless(DEFUSEDXML, "desktop Excel dependencies required")
class SpreadsheetTest(unittest.TestCase):
    def test_roundtrip_preserves_text_and_custom_fields(self):
        csv_bytes = export_cameras_ledger_csv([{
            "cabinet": "屏柜", "channel_no": "001", "camera_name": "=1+1",
            "ip_address": "192.0.2.1", "status": "online", "remark": "首行\n次行",
            "custom_attrs": {" 供电方式 ": "#N/A", "通道号": "overwritten"},
        }])
        with TemporaryDirectory() as temporary:
            target = Path(temporary) / "台账.xlsx"
            save_ledger_export(str(target), csv_bytes)
            workbook = load_workbook(target, read_only=True)
            try:
                row = list(workbook.worksheets[0].iter_rows())[1]
                self.assertEqual(row[2].data_type, "s")
                self.assertEqual(row[5].data_type, "s")
            finally:
                workbook.close()
            report = preview_csv_import(load_ledger_file(str(target)))
        self.assertTrue(report.valid)
        self.assertEqual(report.headers[-1], "备注")
        self.assertEqual(report.normalized_rows[0].channel_no, "001")
        self.assertEqual(report.normalized_rows[0].camera_name, "=1+1")
        self.assertEqual(report.normalized_rows[0].custom_attrs, {"供电方式": "#N/A"})
        self.assertEqual(report.normalized_rows[0].remark, "首行\n次行")

    def test_rejects_formulas_errors_and_unreadable_workbooks(self):
        with TemporaryDirectory() as temporary:
            target = Path(temporary) / "test.xlsx"
            for value in ("=SUM(1,2)", "#REF!", True):
                with self.subTest(value=value):
                    workbook = Workbook()
                    workbook.active["B3"] = value
                    workbook.save(target)
                    workbook.close()
                    with self.assertRaisesRegex(ValueError, "第 3 行、第 2 列"):
                        load_ledger_file(str(target))
            target.write_bytes(b"not a workbook")
            with self.assertRaisesRegex(ValueError, "无法读取"):
                load_ledger_file(str(target))

    def test_first_worksheet_retains_row_numbers_after_multiline_cell(self):
        with TemporaryDirectory() as temporary:
            target = Path(temporary) / "test.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.append(["汇集屏柜", "通道号", "摄像头名称", "IP地址", "在线状态", "备注"])
            sheet.append(["屏柜", "001", "甲", "192.0.2.1", "online", "首行\n次行"])
            sheet.append([])
            sheet.append(["屏柜", "002", "乙", "bad", "online"])
            workbook.create_sheet("忽略")
            workbook.save(target)
            workbook.close()
            report = preview_csv_import(load_ledger_file(str(target)))
        self.assertEqual(report.total_rows, 2)
        self.assertEqual([(issue.row_number, issue.code) for issue in report.issues], [(4, "INVALID_IP")])


@unittest.skipUnless(DEFUSEDXML, "desktop Excel dependencies required")
class SpreadsheetHttpTest(unittest.TestCase):
    # Reuse the authenticated temporary workbench, without inheriting its tests.
    setUp = test_p422_camera_batch.CameraBatchTest.setUp
    tearDown = test_p422_camera_batch.CameraBatchTest.tearDown

    def test_excel_import_follows_existing_api_and_revalidates_on_commit(self):
        with TemporaryDirectory() as temporary:
            target = Path(temporary) / "template.xlsx"
            self.ctrl.download_ledger_template(str(target), custom_fields=["安装高度"])
            raw = load_ledger_file(str(target))
            anonymous = OpsWorkbenchController(self.url)
            self.assertIn(anonymous.submit_ledger_import(raw)["http_status"], (401, 403, 405))
            before = self.repo.query_cameras()
            self.assertEqual(self.ctrl.submit_ledger_import(raw)["http_status"], 200)
            self.assertEqual(self.repo.query_cameras(), before)
            imported = self.ctrl.submit_ledger_import(raw, commit=True)
            self.assertEqual(imported["inserted"], 1)
            self.assertTrue(imported["committed"])
            stale = self.ctrl.submit_ledger_import(raw, commit=True)
            self.assertEqual(stale["http_status"], 422)
            self.assertFalse(stale["committed"])
            self.assertEqual(stale["issues"][0]["code"], "CONFLICT_EXISTING")
            self.assertEqual(len(self.repo.query_cameras()), len(before) + 1)
            malformed = self.ctrl.submit_ledger_import(b"\xff", commit=True)
            self.assertEqual(malformed["http_status"], 422)
            self.assertEqual(malformed["issues"][0]["code"], "INVALID_ENCODING")
