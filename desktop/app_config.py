"""P234: Windows 桌面工作台配置持久化（原子写入 + 字段校验）"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional, Tuple
from typing import List
from desktop.window_placement import valid_bounds


CONFIG_NAME = "ops_workbench_config.json"
DATABASE_NAME = "ops_ledger.sqlite3"


def resolve_config_location(*, frozen: bool, executable: str, cwd: str,
                            local_appdata: Optional[str] = None,
                            explicit_config: Optional[str] = None,
                            explicit_db: Optional[str] = None) -> Tuple[Path, Path]:
    """Return config path and default root for relative database paths.

    Explicit command-line paths take priority. A frozen executable uses a stable
    folder and never silently selects between different existing databases.
    """
    cwd_path = Path(cwd).resolve()
    if explicit_config:
        config = (cwd_path / explicit_config).resolve()
        return config, cwd_path  # preserve legacy explicit-config relative DB semantics
    if not frozen:
        return cwd_path / CONFIG_NAME, cwd_path
    if explicit_db and explicit_db != ":memory:":
        root = (cwd_path / explicit_db).resolve().parent
        return root / CONFIG_NAME, root
    exe_dir = Path(executable).resolve().parent
    app_root = Path(local_appdata).resolve() / "MomontumOpsWorkbench" if local_appdata else Path.home() / "MomontumOpsWorkbench"
    portable = (exe_dir / "portable.flag").is_file()
    preferred = exe_dir / "data" if portable else app_root
    # Existing v5.7 installs used the working directory for state. Recognize
    # existing state beside the executable or in the launch directory.
    candidate_roots = (preferred, exe_dir) if portable else (preferred, exe_dir, cwd_path)
    candidates = list(dict.fromkeys(p.resolve() for p in candidate_roots))
    occupied = [p for p in candidates if (p / CONFIG_NAME).is_file() or (p / DATABASE_NAME).is_file()]
    if len(occupied) > 1:
        raise ValueError("发现多个 Office 数据目录。请使用 --config 与 --db 明确指定，避免打开错误数据库。")
    root = occupied[0] if occupied else preferred
    return root / CONFIG_NAME, root


def resolve_database_location(config: "WorkbenchConfig", root: Path, cwd: str,
                              explicit_db: Optional[str] = None) -> str:
    selected = explicit_db if explicit_db is not None else config.db_path
    if selected == ":memory:":
        return selected
    base = Path(cwd).resolve() if explicit_db is not None else root
    return str((base / selected).resolve())


@dataclass
class WorkbenchConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    db_path: str = "ops_ledger.sqlite3"
    minimize_to_tray_on_close: bool = True
    autostart_enabled: bool = False
    custom_ledger_fields: List[str] = field(default_factory=lambda: ["安装高度", "供电方式"])
    grafana_datasource_uid: str = "prometheus-ops"
    locale: str = "zh-CN"
    theme: str = "light"
    window_bounds: Optional[List[int]] = None
    window_maximized: bool = False

    def validate(self) -> None:
        if not (1 <= int(self.port) <= 65535):
            raise ValueError(f"INVALID_PORT:{self.port}")
        if not isinstance(self.host, str) or (
            self.host not in ("127.0.0.1", "0.0.0.0", "localhost")
            and not self.host.startswith(("10.", "192.168.", "172."))
        ):
            raise ValueError(f"UNSAFE_BIND_HOST:{self.host}")
        # 过滤重复及“备注”（备注始终固定置尾）
        cleaned: List[str] = []
        for col in self.custom_ledger_fields:
            c = str(col).strip()
            if c and c != "备注" and c not in cleaned:
                cleaned.append(c)
        self.custom_ledger_fields = cleaned
        if self.locale not in ("zh-CN", "en-US"):
            raise ValueError(f"INVALID_LOCALE:{self.locale}")
        # A stale/malformed UI preference must not prevent access to production data.
        if self.window_bounds is not None and not valid_bounds(self.window_bounds):
            self.window_bounds = None
        if type(self.window_maximized) is not bool:
            self.window_maximized = False
        if self.theme not in ("light", "dark"):
            raise ValueError(f"INVALID_THEME:{self.theme}")


class ConfigStore:
    def __init__(self, config_path: str) -> None:
        self.config_path = config_path

    def load(self) -> WorkbenchConfig:
        if not os.path.exists(self.config_path):
            return WorkbenchConfig()
        with open(self.config_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            raise ValueError("配置文件的顶层必须是 JSON 对象")
        valid_keys = set(WorkbenchConfig.__dataclass_fields__.keys())
        filtered = {k: v for k, v in raw.items() if k in valid_keys}
        cfg = WorkbenchConfig(**filtered)
        cfg.validate()
        return cfg

    def save(self, cfg: WorkbenchConfig) -> str:
        cfg.validate()
        parent = os.path.dirname(os.path.abspath(self.config_path))
        os.makedirs(parent, exist_ok=True)
        # 原子写入：先写同目录临时文件再 os.replace，避免断电损坏配置
        fd, tmp_path = tempfile.mkstemp(prefix=".ops_cfg_", suffix=".tmp", dir=parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(asdict(cfg), f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, self.config_path)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        return self.config_path
