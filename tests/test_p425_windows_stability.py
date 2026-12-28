"""Cover partial startup failures and transactional migration retries."""
from contextlib import closing, redirect_stderr
import io
from pathlib import Path
import socket
import sqlite3
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from desktop.app_config import CONFIG_NAME
from desktop.main_app import main, start_embedded_server
from mcp_http_server import OpsRepository
from schema_migrator import MIGRATIONS, apply_migrations


class WindowsStabilityTest(unittest.TestCase):
    def test_occupied_port_closes_database_without_starting_alert_bridge(self):
        repo = OpsRepository(":memory:")
        self.addCleanup(repo.close)
        with closing(socket.socket()) as listener, patch("desktop.main_app.OpsRepository", return_value=repo):
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            port = listener.getsockname()[1]
            stderr = io.StringIO()
            with redirect_stderr(stderr), patch("mcp_http_server.AlertOutboundBridge") as bridge:
                result = main(["--headless", "--db", ":memory:", "--port", str(port)])
            self.assertEqual(result, 2)
            self.assertIn(f"端口 {port} 已被占用", stderr.getvalue())
            bridge.assert_not_called()
            with self.assertRaises(sqlite3.ProgrammingError):
                repo._conn.execute("SELECT 1")

    def test_invalid_tls_releases_the_socket_and_never_falls_back_to_http(self):
        with TemporaryDirectory() as temporary:
            port_socket = socket.socket()
            with closing(port_socket):
                port_socket.bind(("127.0.0.1", 0))
                port = port_socket.getsockname()[1]
            absent = str(Path(temporary) / "missing.pem")
            with self.assertRaises(FileNotFoundError):
                start_embedded_server(port=port, db_path=":memory:", tls_cert_path=absent, tls_key_path=absent)
            with self.assertRaisesRegex(ValueError, "TLS_CERT_AND_KEY_REQUIRED"):
                start_embedded_server(port=port, db_path=":memory:", tls_cert_path=absent)
            server, repo, worker = start_embedded_server(port=port, db_path=":memory:", seed_demo=False)
            try:
                self.assertEqual(server.server_port, port)
            finally:
                server.shutdown()
                worker.join(5)
                server.server_close()
                repo.close()
            self.assertFalse(worker.is_alive())

    def test_invalid_config_is_diagnosed_without_replacing_it(self):
        with TemporaryDirectory() as temporary:
            config = Path(temporary) / CONFIG_NAME
            config.write_bytes(b"[]")
            stderr = io.StringIO()
            with redirect_stderr(stderr), patch("desktop.main_app.start_embedded_server") as start:
                self.assertEqual(main(["--headless", "--config", str(config)]), 2)
            self.assertIn("配置文件的顶层必须是 JSON 对象", stderr.getvalue())
            self.assertEqual(config.read_bytes(), b"[]")
            start.assert_not_called()

    def test_wildcard_listener_uses_loopback_for_the_desktop(self):
        with patch("desktop.main_app.launch_desktop_gui", return_value=0) as launch:
            self.assertEqual(main(["--db", ":memory:", "--host", "0.0.0.0", "--port", "0"]), 0)
        self.assertRegex(launch.call_args.args[0], r"^http://127\.0\.0\.1:\d+$")
        self.assertFalse(any(t.name == "ops-governance-http" for t in threading.enumerate()))

    def test_failed_migration_rolls_back_schema_and_data_and_can_retry(self):
        def migrate(conn, fail=False):
            conn.execute("CREATE TABLE fixture_new(value TEXT)")
            conn.execute("UPDATE fixture_old SET value='new'")
            if fail:
                raise sqlite3.OperationalError("interrupted")

        base = MIGRATIONS[-1][0]
        candidate = (base + 1, "fixture_step", migrate)
        failed = (base + 1, "fixture_step", lambda conn: migrate(conn, fail=True))
        with closing(sqlite3.connect(":memory:")) as conn:
            apply_migrations(conn)
            with conn:
                conn.execute("CREATE TABLE fixture_old(value TEXT)")
                conn.execute("INSERT INTO fixture_old VALUES ('old')")
            with patch("schema_migrator.MIGRATIONS", (*MIGRATIONS, failed)):
                with self.assertRaisesRegex(sqlite3.OperationalError, "interrupted"):
                    apply_migrations(conn)
            self.assertFalse(conn.in_transaction)
            self.assertEqual(conn.execute("SELECT value FROM fixture_old").fetchone(), ("old",))
            self.assertIsNone(conn.execute("SELECT name FROM sqlite_master WHERE name='fixture_new'").fetchone())
            self.assertEqual(conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone(), (base,))
            with patch("schema_migrator.MIGRATIONS", (*MIGRATIONS, candidate)):
                self.assertEqual(apply_migrations(conn)["newly_applied"], [base + 1])
            self.assertEqual(conn.execute("SELECT value FROM fixture_old").fetchone(), ("new",))
