"""Package only the Linux runtime files. Exclude every site's secrets and device data."""
from pathlib import Path
import tarfile

root = Path(__file__).resolve().parents[1]
output = root / "dist" / "OfficeCamera-Gateway-Linux.tar.gz"
output.parent.mkdir(exist_ok=True)
files = ["office_gateway.py", "camera_office/__init__.py", "camera_office/camera.py",
         "camera_office/ledger.py", "camera_office/relay.py", "gateway/requirements.txt",
         "gateway/office-camera.service", "gateway/README.md"]
with tarfile.open(output, "w:gz") as archive:
    for name in files:
        path = root / name
        info = archive.gettarinfo(path, arcname="office-gateway/" + name.removeprefix("gateway/"))
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        info.mode = 0o644
        with path.open("rb") as file:
            archive.addfile(info, file)
print(output.name)
