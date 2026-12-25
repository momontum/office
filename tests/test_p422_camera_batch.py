"""Transactional batch edit/undo, authorization, concurrency, and legacy compatibility."""
import secrets
import sqlite3
import unittest

from desktop.main_app import start_embedded_server
from desktop.ops_dashboard_widgets import OpsWorkbenchController
from ledger_history_service import apply_camera_batch


class CameraBatchTest(unittest.TestCase):
    def setUp(self):
        self.server, self.repo, self.worker = start_embedded_server(port=0, db_path=":memory:", seed_demo=True)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.ctrl = OpsWorkbenchController(self.url)
        password = secrets.token_urlsafe(24)
        self.server.auth.initialize_admin(password)
        self.assertTrue(self.ctrl.admin_login("admin", password))

    def tearDown(self):
        self.server.shutdown()
        self.worker.join(5)
        self.server.server_close()
        self.repo.close()

    def commit(self, ids, changes):
        preview = self.ctrl.camera_batch_preview(ids, changes)
        self.assertEqual(preview["http_status"], 200)
        result = self.ctrl.camera_batch_commit(ids, changes, preview["preview_token"])
        self.assertEqual(result["http_status"], 200)
        return preview, result

    def test_preview_commit_undo_and_legacy(self):
        originals = self.repo.query_cameras()
        changes = {"status": "offline", "remark": "批量检修"}
        p = self.ctrl.camera_batch_preview([2, 1], changes)
        self.assertEqual(p["changed"], 2)
        self.assertEqual(self.repo.query_cameras(), originals)
        self.assertEqual(self.repo.list_ledger_revisions(), [])
        commit = self.ctrl.camera_batch_commit([1, 2], changes, p["preview_token"])
        self.assertEqual(commit["changed"], 2)
        self.assertEqual(self.repo.get_camera(1)["remark"], "批量检修")
        self.assertEqual(self.repo.get_camera(1)["custom_attrs"], originals[0]["custom_attrs"])
        self.assertEqual(self.repo.get_camera(3), originals[2])
        revs = self.repo.list_ledger_revisions()
        self.assertEqual(len(revs), 2)
        self.assertTrue(all(r["op"] == "batch_update:" + commit["batch_id"] and r["actor"] == "admin" for r in revs))
        self.assertEqual(self.ctrl._call_json(f"/api/v1/cameras/revisions/{revs[0]['id']}/rollback", method="POST")[0], 422)
        self.assertEqual(self.ctrl.camera_batch_undo(commit["batch_id"])["changed"], 2)
        self.assertEqual(self.repo.query_cameras(), originals)
        self.assertEqual(self.ctrl.camera_batch_undo(commit["batch_id"])["http_status"], 409)
        self.assertEqual(len(self.repo.list_ledger_revisions()), 4)
        created = self.ctrl.create_camera({"cabinet": "NEW", "channel_no": "N1", "camera_name": "new", "ip_address": "10.1.2.3"})
        self.assertEqual(created["http_status"], 201)

    def test_stale_preview_and_later_edit_protect_entire_batch(self):
        changes = {"remark": "first"}
        preview = self.ctrl.camera_batch_preview([1, 2], changes)
        self.ctrl.update_camera(2, {"remark": "operator changed"})
        r = self.ctrl.camera_batch_commit([1, 2], changes, preview["preview_token"])
        self.assertEqual(r["code"], "BATCH_PREVIEW_STALE")
        before = self.repo.get_camera(1)
        _, committed = self.commit([1, 2], changes)
        self.ctrl.update_camera(2, {"remark": "newer"})
        self.assertEqual(self.ctrl.camera_batch_undo(committed["batch_id"])["code"], "BATCH_UNDO_CONFLICT")
        self.assertEqual(self.repo.get_camera(1)["remark"], "first")
        self.assertNotEqual(before["remark"], "first")
        self.assertEqual(self.repo.get_camera(2)["remark"], "newer")

    def test_validation_permissions_and_noop(self):
        unauth = OpsWorkbenchController(self.url)
        self.assertIn(unauth.camera_batch_preview([1], {"remark": "x"})["http_status"], (401, 403, 405))
        secret = secrets.token_urlsafe(24)
        self.server.auth.set_user_password("operator", secret, role="operator")
        self.assertTrue(unauth.admin_login("operator", secret))
        self.assertEqual(unauth.camera_batch_preview([1], {"remark": "x"})["http_status"], 403)
        for ids, changes in [([], {"remark":"x"}), ([1, 1], {"remark":"x"}), ([True], {"remark":"x"}),
                             ([2**63], {"remark":"x"}), (list(range(1,52)), {"remark":"x"}),
                             ([1], {"ip_address":"127.0.0.1"}), ([1], {"status":"bad"}),
                             ([1], {"remark":None}), ([1], {"remark":"x"*501}), ([1], {})]:
            self.assertEqual(self.ctrl.camera_batch_preview(ids, changes)["http_status"], 422)
        p = self.ctrl.camera_batch_preview([1], {"status": self.repo.get_camera(1)["status"]})
        self.assertEqual(p["changed"], 0)
        self.assertEqual(self.ctrl.camera_batch_commit([1], {"status": self.repo.get_camera(1)["status"]}, p["preview_token"])["http_status"], 422)
        self.assertEqual(self.ctrl.camera_batch_preview([99999], {"remark":"x"})["http_status"], 409)
        self.assertEqual(self.repo.list_ledger_revisions(), [])

    def test_undo_actor_deleted_and_nonrevision_change(self):
        _, batch = self.commit([1, 2], {"remark":"batch"})
        secret = secrets.token_urlsafe(24)
        self.server.auth.set_user_password("other", secret, role="admin")
        other = OpsWorkbenchController(self.url)
        self.assertTrue(other.admin_login("other", secret))
        self.assertEqual(other.camera_batch_undo(batch["batch_id"])["code"], "BATCH_NOT_FOUND")
        with self.repo._lock:
            self.repo._conn.execute("UPDATE camera_ledger SET camera_name='different' WHERE id=2")
            self.repo._conn.commit()
        self.assertEqual(self.ctrl.camera_batch_undo(batch["batch_id"])["code"], "BATCH_UNDO_CONFLICT")
        self.ctrl.delete_camera(2)
        self.assertEqual(self.ctrl.camera_batch_undo(batch["batch_id"])["http_status"], 409)
        self.assertEqual(self.repo.get_camera(1)["remark"], "batch")

    def test_transaction_failure_rolls_back_changes_and_revisions(self):
        p = self.ctrl.camera_batch_preview([1, 2], {"remark":"atomic"})
        originals = self.repo.query_cameras()
        with self.repo._lock:
            self.repo._conn.execute("CREATE TRIGGER fail_second BEFORE UPDATE ON camera_ledger WHEN OLD.id=2 BEGIN SELECT RAISE(ABORT,'test'); END")
            self.repo._conn.commit()
            with self.assertRaises(sqlite3.IntegrityError):
                apply_camera_batch(self.repo._conn, {"batch_action":"commit","camera_ids":[1,2],
                    "changes":{"remark":"atomic"},"preview_token":p["preview_token"]}, actor="admin")
        self.assertEqual(self.repo.query_cameras(), originals)
        self.assertEqual(self.repo.list_ledger_revisions(), [])


if __name__ == "__main__":
    unittest.main()
