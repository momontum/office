"""P231: 跨平台子进程真实启动自检（验证 desktop/main_app.py --headless 独立进程启停与探针）"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from typing import Any, Dict

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)
from app_version import APP_VERSION


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def verify_subprocess_launch(repo_root: str, timeout_sec: float = 12.0) -> Dict[str, Any]:
    port = _pick_free_port()
    base_url = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = repo_root + (os.pathsep + existing_pp if existing_pp else "")

    with tempfile.TemporaryDirectory(prefix="ops_proc_verify_") as tmpdir:
        db_path = os.path.join(tmpdir, "proc_verify.sqlite3")
        isolated_cfg = os.path.join(tmpdir, "isolated_cfg.json")
        cmd = [
            sys.executable,
            os.path.join(repo_root, "desktop", "main_app.py"),
            "--config",
            isolated_cfg,
            "--headless",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--db",
            db_path,
        ]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        try:
            deadline = time.time() + timeout_sec
            ready_data = None
            while time.time() < deadline:
                if proc.poll() is not None:
                    out, err = proc.communicate(timeout=2)
                    return {
                        "passed": False,
                        "error": f"PROCESS_EXITED:{proc.returncode}",
                        "stderr": err.decode("utf-8", errors="replace")[:400],
                    }
                try:
                    with urllib.request.urlopen(f"{base_url}/api/v1/readyz", timeout=1.5) as r:
                        if r.status == 200:
                            ready_data = json.loads(r.read().decode("utf-8"))
                            break
                except Exception:
                    time.sleep(0.15)

            if not ready_data or not ready_data.get("ok"):
                return {"passed": False, "error": "READYZ_TIMEOUT"}

            with urllib.request.urlopen(f"{base_url}/api/v1/version", timeout=3) as r:
                ver_data = json.loads(r.read().decode("utf-8"))

            if ver_data.get("version") != APP_VERSION or ready_data.get("checks", {}).get("camera_records") != 0:
                return {"passed": False, "error": "VERSION_OR_CLEAN_DATABASE_MISMATCH"}
            return {
                "passed": True,
                "port": port,
                "version": ver_data.get("version"),
                "sqlite_check": ready_data.get("checks", {}).get("sqlite_check"),
                "db_created": os.path.exists(db_path),
            }
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2)
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    stream.close()


if __name__ == "__main__":
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    res = verify_subprocess_launch(root)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    sys.exit(0 if res.get("passed") else 1)
