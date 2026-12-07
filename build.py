#!/usr/bin/env python3
"""
Builds. Throws humane errors if something goes wrong. Mostly for myself since Github Actions does not like me.
Also, I really miss my girlfriend and I'd like to say that I love her no matter what. Hopefully she'll read this one day and laugh.
See you honey! <3
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def main() -> int:
    repo_dir = Path(__file__).resolve().parent
    res_dir = repo_dir / "res"
    icon_file = res_dir / "icon.ico"
    entry_script = repo_dir / "mtkclient_installer.py"

    if not entry_script.is_file():
        print(f"ERROR: Entry script not found: {entry_script}", file=sys.stderr)
        return 1
    if not res_dir.is_dir() or not icon_file.is_file():
        print(f"ERROR: Resource directory or icon missing under: {res_dir}", file=sys.stderr)
        return 1

    # Clean previous build artifacts
    for folder in (repo_dir / "build", repo_dir / "dist"):
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)
    for spec_file in repo_dir.glob("*.spec"):
        try:
            spec_file.unlink()
        except OSError:
            pass

    add_data_arg = f"{res_dir}{os.pathsep}res"
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onefile",
        "--uac-admin",
        "--hide-console",
        "hide-early",
        "-i",
        str(icon_file),
        "--add-data",
        add_data_arg,
        "--clean",
        "--name",
        "mtkclient_installer",
        str(entry_script),
    ]

    print("Running PyInstaller build...")
    res = subprocess.run(cmd, cwd=str(repo_dir))
    if res.returncode != 0:
        print(f"ERROR: PyInstaller failed with exit code {res.returncode}", file=sys.stderr)
        return res.returncode

    built_exe = repo_dir / "dist" / "mtkclient_installer.exe"
    if not built_exe.is_file():
        print(f"ERROR: Expected output executable not found: {built_exe}", file=sys.stderr)
        return 1

    print(f"Build succeeded: {built_exe}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
