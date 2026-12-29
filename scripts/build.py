"""Build from the repository root, inside a Python environment with requirements installed."""
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication
from camera_office.theme import logo

app = QApplication([])
icon = ROOT / "build" / "camera.ico"
icon.parent.mkdir(exist_ok=True)
assert logo().pixmap(96, 96).save(str(icon), "ICO")

subprocess.run([
    sys.executable, "-m", "PyInstaller", "--onefile", "--windowed", "--noconfirm",
    "--name", "OfficeCamera", "--icon", str(icon), "--log-level", "WARN",
    "--collect-submodules", "av", "--collect-binaries", "av",
    "--exclude-module", "numpy", "--exclude-module", "pandas",
    "--exclude-module", "matplotlib", "--exclude-module", "scipy",
    "--exclude-module", "IPython", "--exclude-module", "tkinter",
    "--exclude-module", "pytest", "--exclude-module", "PIL",
    "--exclude-module", "lxml", "--exclude-module", "PyQt5",
    "--exclude-module", "PyQt6", "--exclude-module", "PySide2",
    "main.py",
], cwd=ROOT, check=True)
