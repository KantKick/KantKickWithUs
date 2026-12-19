"""Build the local stub tools for loader-rs recordings and refresh the fixture DLLs.

Run before record, diff and gate:
    python rust/loader-rs/fixtures/make_fixtures.py
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
CRATE = HERE.parent
REPO = CRATE.parent.parent
BIN = HERE / "bin"
DLLS = HERE / "dlls"


def main() -> int:
    BIN.mkdir(parents=True, exist_ok=True)
    DLLS.mkdir(parents=True, exist_ok=True)
    exe = BIN / "stub.exe"
    subprocess.run(
        ["rustc", "--edition=2021", "-O", str(HERE / "stub.rs"), "-o", str(exe)],
        check=True,
    )
    for name in ("vswhere", "cl", "link"):
        shutil.copyfile(exe, BIN / f"{name}.exe")
    exe.unlink()
    bat = HERE / "vcvarsall.bat"
    bat.write_bytes(b"@echo off\r\nexit /b 0\r\n")
    for arch in ("x86", "x64"):
        source = REPO / "vendor" / "loader" / arch / "coldloader.dll"
        if not source.is_file():
            raise SystemExit(f"missing vendored loader: {source}")
        shutil.copyfile(source, DLLS / f"coldloader-{arch}.dll")
    print("loader-rs fixtures ready")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
