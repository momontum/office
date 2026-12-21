"""P234: Windows 桌面工作台配置持久化（原子写入 + 字段校验）"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from typing import List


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

    def validate(self) -> None:
        if not (1 <= int(self.port) <= 65535):
            raise ValueError(f"INVALID_PORT:{self.port}")
        if self.host not in ("127.0.0.1", "0.0.0.0", "localhost") and not self.host.startswith(("10.", "192.168.", "172.")):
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
