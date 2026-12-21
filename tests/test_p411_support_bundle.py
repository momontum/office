import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import sqlite3
import threading
from zipfile import ZipFile

import pytest

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from governance_catalog import GOVERNANCE_ENDPOINTS
from mcp_http_server import OpsRepository
from support_bundle import verify_support_bundle_zip
from support_snapshot import SNAPSHOT_FILES
from tests.accounts import create_test_server, fixture_secret


def test_periods_count_events_on_their_own_utc_dates():
    repo = OpsRepository()
    try:
        with repo._conn as conn:
            conn.execute(
                "INSERT INTO alert_tickets(fingerprint, alertname, created_at, updated_at, resolved_at, status) "
                "VALUES ('a','t','2026-12-01T00:00:00Z','2026-12-21T00:00:00Z','2026-12-21T00:00:00Z','resolved')"
            )
            conn.executemany(
                "INSERT INTO patrol_runs(trigger, status, finished_at) VALUES ('manual','ok',?)",
                [(ts,) for ts in ("2026-11-30T23:59:59Z", "2026-12-20T23:59:59Z",
                                  "2026-12-21T00:00:00Z", "2026-12-21T16:00:00Z")],
            )
        now = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)
        periods, _ = repo.support_activity(now)
        assert periods["weekly"]["patrol_runs"] == 1
        assert periods["monthly"]["patrol_runs"] == 2
        assert periods["weekly"]["tickets_created"] == 0
        assert periods["monthly"]["tickets_created"] == 1
        assert periods["weekly"]["tickets_resolved"] == 1
        with pytest.raises(ValueError):
            repo.support_activity(now.replace(tzinfo=None))
    finally:
        repo.close()


@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    folder = tmp_path_factory.mktemp("bundle")
    repo = OpsRepository()
    repo.seed_demo_data()
    with repo._conn as conn:
        conn.execute("UPDATE camera_ledger SET cabinet=' =2+2', remark='private-marker' WHERE id=1")
        conn.execute("UPDATE kb_articles SET solution='RTSP private-marker'")
    server = create_test_server(("127.0.0.1", 0), repo=repo)
    server.auth.record_audit("admin", "sample", "private-marker", "ok", "private-marker")
    server.backup_scheduler.last_backup_at = "2026-12-01T06:30:00Z"
    host, port = server.server_address
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        controller = OpsWorkbenchController(f"http://{host}:{port}")
        target = folder / "diagnostics.zip"
        assert controller.admin_login("operator", fixture_secret("operator"))
        assert controller.export_support_bundle(str(target))["http_status"] == 403
        assert not target.exists()
        assert controller.admin_login("admin", fixture_secret("admin"))
        result = controller.export_support_bundle(str(target))
        assert result["ok"]
        data = target.read_bytes()
        assert hashlib.sha256(data).hexdigest() == result["sha256"]
        assert repo._conn.execute("SELECT count(*) FROM rbac_users").fetchone()[0] == 3
        assert repo._conn.execute("SELECT count(*) FROM ops_report_archives").fetchone()[0] == 0
        return data
    finally:
        server.shutdown()
        thread.join(timeout=3)
        server.server_close()
        repo.close()


def test_snapshot_contents_and_redaction(exported, tmp_path):
    result = verify_support_bundle_zip(exported)
    assert result["format"] == "ops-support-bundle-v2" and result["valid"]
    with ZipFile(io.BytesIO(exported)) as z:
        manifest = json.loads(z.read("manifest.json"))
        assert set(manifest["files"]) == set(z.namelist()) - {"manifest.json"}
        assert len(manifest["files"]) == 13 and SNAPSHOT_FILES <= manifest["files"].keys()
        assert not any(b"private-marker" in z.read(n) for n in z.namelist())
        reports = [json.loads(z.read(f"diagnostics/{p}.json")) for p in ("weekly", "monthly")]
        assert [r["period"] for r in reports] == ["weekly", "monthly"]
        assert reports[0]["end"] == reports[1]["end"]
        states = json.loads(z.read("diagnostics/schedulers.json"))["schedulers"]
        assert len(states) == 5
        assert states["backup"]["last_run"] == "2026-12-01T06:30:00Z"
        assert all(set(v) == {"running", "last_run"} for v in states.values())
        stats = json.loads(z.read("diagnostics/endpoints.json"))
        assert stats["total"] == len(GOVERNANCE_ENDPOINTS) == 200
        assert sum(stats["by_domain"].values()) == sum(stats["by_method"].values()) == 200
        assert stats["read_only"] + stats["mutations"] == 200
        rows = list(csv.reader(io.StringIO(z.read("diagnostics/cabinet_sla.csv").decode("utf-8-sig"))))
        assert "MTTR(分钟)" in rows[0] and any(r[0] == "' =2+2" for r in rows)
        with ZipFile(io.BytesIO(z.read("sanitized_backup.zip"))) as nested:
            db = tmp_path / "sample.sqlite3"
            db.write_bytes(nested.read("ops_sanitized.sqlite3"))
            assert b"private-marker" not in db.read_bytes()
            conn = sqlite3.connect(db)
            try:
                assert conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == [("camera_ledger",)]
                assert all("*" in ip for ip, in conn.execute("SELECT ip_address FROM camera_ledger"))
            finally:
                conn.close()


def _archive(files):
    buf = io.BytesIO()
    with ZipFile(buf, "w") as z:
        for name, raw in files.items():
            z.writestr(name, raw)
    return buf.getvalue()


def test_manifest_rejects_corrupt_missing_extra_and_unlisted_payloads(exported):
    with ZipFile(io.BytesIO(exported)) as z:
        files = {name: z.read(name) for name in z.namelist()}
    name = "diagnostics/monthly.json"
    assert not verify_support_bundle_zip(b"invalid")["valid"]
    assert not verify_support_bundle_zip(_archive({**files, "extra": b""}))["valid"]
    assert not verify_support_bundle_zip(_archive({**files, name: b"changed"}))["valid"]
    del files[name]
    assert not verify_support_bundle_zip(_archive(files))["valid"]
    manifest = json.loads(files["manifest.json"])
    del manifest["files"][name]
    files["manifest.json"] = json.dumps(manifest)
    assert not verify_support_bundle_zip(_archive(files))["valid"]


def test_legacy_v1_inventory_is_still_accepted(exported):
    with ZipFile(io.BytesIO(exported)) as z:
        files = {name: z.read(name) for name in z.namelist() if name not in SNAPSHOT_FILES}
    manifest = json.loads(files["manifest.json"])
    manifest["format"] = "ops-support-bundle-v1"
    manifest["files"] = {k: v for k, v in manifest["files"].items() if k in files}
    files["manifest.json"] = json.dumps(manifest)
    result = verify_support_bundle_zip(_archive(files))
    assert result["valid"] and result["file_count"] == 8


def test_client_rejects_mismatch_before_overwriting_existing_file(monkeypatch, tmp_path):
    dest = tmp_path / "keep.zip"
    dest.write_bytes(b"original")
    controller = OpsWorkbenchController("http://127.0.0.1")
    monkeypatch.setattr(controller, "_call", lambda *a, **kw: (200, {}, b"new"))
    assert not controller.export_support_bundle(str(dest))["ok"]
    assert dest.read_bytes() == b"original"
