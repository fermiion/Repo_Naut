"""Dependency-free PEP 517 wheel builder for the pure Python package."""
import base64
import hashlib
import runpy
import zipfile
from pathlib import Path


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    return _build(wheel_directory, editable=False)


def build_editable(wheel_directory, config_settings=None, metadata_directory=None):
    return _build(wheel_directory, editable=True)


def _build(wheel_directory, *, editable):
    version = runpy.run_path("src/reponaut/__init__.py")["__version__"]
    stem = f"reponaut-{version}"
    name = stem + "-py3-none-any.whl"
    info = stem + ".dist-info/"
    records = []
    with zipfile.ZipFile(Path(wheel_directory) / name, "w", zipfile.ZIP_DEFLATED) as wheel:
        def add(path, data):
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
            records.append(f"{path},sha256={digest},{len(data)}")
            wheel.writestr(path, data)

        if editable:
            add("reponaut.pth", (str(Path("src").resolve()) + "\n").encode())
        else:
            for source in sorted(Path("src/reponaut").rglob("*.py")):
                add(source.relative_to("src").as_posix(), source.read_bytes())
        add(info + "METADATA", f"Metadata-Version: 2.1\nName: reponaut\nVersion: {version}\nRequires-Python: >=3.12\n".encode())
        add(info + "WHEEL", b"Wheel-Version: 1.0\nGenerator: reponaut\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        add(info + "entry_points.txt", b"[console_scripts]\nreponaut = reponaut.cli:main\n")
        wheel.writestr(info + "RECORD", "\n".join(records + [info + "RECORD,,"]) + "\n")
    return name
