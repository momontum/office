"""P287: 定时自动脱敏热备调度器（后台周期生成 SHA-256 校验热备 ZIP + 滚动保留最近 N 份）"""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Dict, List, Optional


class AutoBackupScheduler:
    """基于 OpsRepository.create_sanitized_backup() 的无人值守定时热备与滚动留存控制器。"""

    def __init__(
        self,
        *,
        repo: Any,
        backup_dir: Optional[str] = None,
        interval_sec: float = 3600.0,
        keep_last: int = 7,
        mask_ips: bool = True,
    ) -> None:
        self.repo = repo
        self.backup_dir = backup_dir
        self.interval_sec = max(1.0, float(interval_sec))
        self.keep_last = max(1, int(keep_last))
        self.mask_ips = bool(mask_ips)
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.running: bool = False
        self.total_backups: int = 0
        self.last_backup_at: Optional[str] = None
        self.last_backup_file: Optional[str] = None
        self.last_backup_sha256: Optional[str] = None

    def _effective_dir(self) -> str:
        if self.backup_dir:
            return self.backup_dir
        if self.repo.db_path and self.repo.db_path != ":memory:":
            return os.path.join(os.path.dirname(os.path.abspath(self.repo.db_path)), "auto_backups")
        return os.path.join(os.getcwd(), "auto_backups")

    def list_backups(self) -> List[Dict[str, Any]]:
        bdir = self._effective_dir()
        if not os.path.isdir(bdir):
            return []
        root_real = os.path.realpath(bdir)
        items: List[Dict[str, Any]] = []
        for fn in sorted(os.listdir(root_real), reverse=True):
            if not fn.startswith("ops_autobak_") or not fn.endswith(".zip"):
                continue
            full = os.path.realpath(os.path.join(root_real, fn))
            if not full.startswith(root_real + os.sep) or not os.path.isfile(full):
                continue
            st = os.stat(full)
            items.append({
                "filename": fn,
                "size_bytes": int(st.st_size),
                "mtime": float(st.st_mtime),
                "modified_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(st.st_mtime)),
            })
        items.sort(key=lambda x: (x["mtime"], x["filename"]), reverse=True)
        return items

    def run_once(self, *, actor: str = "auto_scheduler") -> Dict[str, Any]:
        bdir = self._effective_dir()
        os.makedirs(bdir, exist_ok=True)
        zip_bytes, manifest = self.repo.create_sanitized_backup(mask_ips=self.mask_ips, actor=actor)
        ts_ms = int(time.time() * 1000)
        fname = f"ops_autobak_{time.strftime('%Y%m%d_%H%M%S', time.gmtime())}_{ts_ms % 1000:03d}.zip"
        full_path = os.path.join(bdir, fname)
        with open(full_path, "wb") as f:
            f.write(zip_bytes)

        # 滚动清理超出 keep_last 的旧备份文件
        all_files = self.list_backups()
        pruned: List[str] = []
        if len(all_files) > self.keep_last:
            for victim in all_files[self.keep_last :]:
                vp = os.path.join(bdir, victim["filename"])
                try:
                    os.remove(vp)
                    pruned.append(victim["filename"])
                except FileNotFoundError:
                    pass

        now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with self._lock:
            self.total_backups += 1
            self.last_backup_at = now_iso
            self.last_backup_file = fname
            self.last_backup_sha256 = manifest["bundle_sha256"]

        return {
            "filename": fname,
            "backup_dir": bdir,
            "size_bytes": len(zip_bytes),
            "sha256": manifest["bundle_sha256"],
            "mask_ips": self.mask_ips,
            "pruned_count": len(pruned),
            "pruned_files": pruned,
            "retained_count": len(self.list_backups()),
            "created_at": now_iso,
        }

    def start(self, interval_sec: Optional[float] = None) -> None:
        with self._lock:
            if interval_sec is not None:
                self.interval_sec = max(1.0, float(interval_sec))
            if self.running:
                return
            self._stop_event.clear()
            self.running = True
            self._thread = threading.Thread(target=self._loop, name="ops-auto-backup-scheduler", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self.running = False
            self._stop_event.set()
            t = self._thread
            self._thread = None
        if t and t.is_alive():
            t.join(timeout=2.0)

    def _loop(self) -> None:
        while not self._stop_event.wait(self.interval_sec):
            try:
                self.run_once(actor="auto_scheduler")
            except Exception:
                pass

    def configure(
        self,
        *,
        enabled: Optional[bool] = None,
        interval_sec: Optional[float] = None,
        keep_last: Optional[int] = None,
        mask_ips: Optional[bool] = None,
    ) -> Dict[str, Any]:
        if interval_sec is not None:
            val = float(interval_sec)
            if not (1.0 <= val <= 604800.0):
                raise ValueError("INVALID_BACKUP_INTERVAL_1_TO_604800")
            with self._lock:
                self.interval_sec = val
        if keep_last is not None:
            k = int(keep_last)
            if not (1 <= k <= 100):
                raise ValueError("INVALID_KEEP_LAST_1_TO_100")
            with self._lock:
                self.keep_last = k
        if mask_ips is not None:
            with self._lock:
                self.mask_ips = bool(mask_ips)

        if enabled is True:
            if self.running:
                self.stop()
            self.start(interval_sec=self.interval_sec)
        elif enabled is False:
            self.stop()

        return self.status_dict()

    def status_dict(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "running": self.running,
                "interval_sec": self.interval_sec,
                "keep_last": self.keep_last,
                "mask_ips": self.mask_ips,
                "backup_dir": self._effective_dir(),
                "total_backups": self.total_backups,
                "last_backup_at": self.last_backup_at,
                "last_backup_file": self.last_backup_file,
                "last_backup_sha256": self.last_backup_sha256,
                "retained_count": len(self.list_backups()),
            }
