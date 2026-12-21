import secrets

import pytest

from admin_auth import AdminAuthManager
from desktop.main_app import main
from mcp_http_server import OpsRepository


def test_local_setup_is_one_time_and_persistent(tmp_path, monkeypatch):
    db = str(tmp_path / "first.sqlite3")
    pwd = secrets.token_urlsafe(24)
    monkeypatch.setattr("getpass.getpass", lambda _: pwd)
    assert main(["--init-admin", "--db", db]) == 0
    with pytest.raises(SystemExit) as exc:
        main(["--init-admin", "--db", db])
    assert exc.value.code != 0
    repo = OpsRepository(db)
    try:
        auth = AdminAuthManager(db_conn=repo._conn, db_lock=repo._lock)
        assert [u["username"] for u in auth.list_users()] == ["admin"]
        assert auth.verify_password("admin", pwd)
    finally:
        repo.close()


def test_multiple_initializers_cannot_overwrite_password():
    repo = OpsRepository()
    try:
        first = AdminAuthManager(db_conn=repo._conn, db_lock=repo._lock)
        stale = AdminAuthManager(db_conn=repo._conn, db_lock=repo._lock)
        assert first.list_users() == []
        with pytest.raises(ValueError):
            first.initialize_admin("short")
        pwd = secrets.token_urlsafe(24)
        first.initialize_admin(pwd)
        with pytest.raises(ValueError):
            stale.initialize_admin(secrets.token_urlsafe(24))
        reloaded = AdminAuthManager(db_conn=repo._conn, db_lock=repo._lock)
        assert reloaded.verify_password("admin", pwd)
    finally:
        repo.close()
