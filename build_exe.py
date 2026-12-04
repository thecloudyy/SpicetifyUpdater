"""Build SpicetifyUpdater as a standalone Windows executable using PyInstaller."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def build() -> int:
    # Clean previous build artifacts
    for folder in (ROOT / "build", ROOT / "dist"):
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name",
        "SpicetifyUpdater",
        "--icon",
        str(ROOT / "assets" / "icon.ico"),
        "--add-data",
        f"{ROOT / 'assets'};assets",
        "--collect-data",
        "customtkinter",
        str(ROOT / "main.py"),
    ]
    print("Running:", " ".join(cmd))
    result = subprocess.run(cmd, cwd=str(ROOT))
    if result.returncode == 0:
        exe_path = ROOT / "dist" / "SpicetifyUpdater.exe"
        if exe_path.is_file():
            size_mb = exe_path.stat().st_size / (1024 * 1024)
            print(f"\nBuild succeeded: {exe_path} ({size_mb:.1f} MB)")
    return result.returncode


if __name__ == "__main__":
    sys.exit(build())
