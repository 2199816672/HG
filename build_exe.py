#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 HG 打包成免安装的 Windows 程序目录（onedir）。

用法：
    python build_exe.py
    python build_exe.py --distpath dist/staging_xxx

输出：<distpath>/HG/HG.exe
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP_NAME = "HG"
ICON = ROOT / "HG" / "resources" / "icon.ico"

HIDDEN_IMPORTS = [
    "HG", "HG.main", "HG.updater", "HG.version",
    "HG.core.config", "HG.core.models", "HG.core.safety", "HG.core.probe",
    "HG.core.scanner", "HG.core.semantics", "HG.core.recipes", "HG.core.writers",
    "HG.core.backup", "HG.core.memory", "HG.core.speed", "HG.core.pointer",
    "HG.core.debugger", "HG.core.rpg_engine", "HG.core.rpgmaker",
    "HG.core.lzstring", "HG.core.ruby_marshal", "HG.core.popcap_pak",
    "HG.core.parsers.text_formats", "HG.core.parsers.tabular",
    "HG.core.parsers.unity_fmt",
    "HG.ui.main_window", "HG.ui.process_picker", "HG.ui.pointer_dialog",
    "HG.ui.update_dialog", "HG.ui.update_workers",
    "HG.ui.pages.home", "HG.ui.pages.scan", "HG.ui.pages.editor",
    "HG.ui.pages.rpg", "HG.ui.pages.memory", "HG.ui.pages.backups",
    "HG.ui.pages.settings",
    "PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets",
    "pefile", "yaml", "PIL.Image", "construct",
]


def pyinstaller_command() -> list[str]:
    if importlib_available("PyInstaller"):
        return [sys.executable, "-m", "PyInstaller"]
    exe = shutil.which("pyinstaller") or shutil.which("PyInstaller")
    if exe:
        return [exe]
    raise RuntimeError("未找到 PyInstaller，请先执行 pip install pyinstaller")


def importlib_available(name: str) -> bool:
    import importlib.util
    return importlib.util.find_spec(name) is not None


def main() -> int:
    parser = argparse.ArgumentParser(description="打包 HG 免安装程序目录")
    parser.add_argument("--distpath", default=None)
    parser.add_argument("--workpath", default=None)
    args = parser.parse_args()

    if not ICON.is_file():
        print(f"缺少图标：{ICON}", file=sys.stderr)
        return 1

    cmd = pyinstaller_command() + [
        "--noconfirm", "--clean", "--windowed",
        "--name", APP_NAME,
        "--icon", str(ICON),
        "--add-data", f"HG{__import__('os').pathsep}HG",
    ]
    for module in HIDDEN_IMPORTS:
        cmd += ["--hidden-import", module]
    if args.distpath:
        cmd += ["--distpath", str(Path(args.distpath).resolve())]
    if args.workpath:
        cmd += ["--workpath", str(Path(args.workpath).resolve())]
    cmd.append(str(ROOT / "run.py"))

    print("正在用 PyInstaller 打包 HG，请稍候……", flush=True)
    result = subprocess.run(cmd, cwd=ROOT)
    if result.returncode != 0:
        print("打包失败。", file=sys.stderr)
        return result.returncode

    dist_root = Path(args.distpath).resolve() if args.distpath else ROOT / "dist"
    exe = dist_root / APP_NAME / f"{APP_NAME}.exe"
    if not exe.is_file():
        print(f"打包结束但没有找到 {exe}", file=sys.stderr)
        return 1

    guide = ROOT / "packaging" / "使用说明.txt"
    if guide.is_file():
        shutil.copy2(guide, exe.parent / "使用说明.txt")
    print(f"打包完成：{exe}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
