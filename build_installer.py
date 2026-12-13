#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""构建 HG 的一键安装程序与免安装 zip。

用法：
    python build_installer.py                 # PyInstaller + Inno Setup
    python build_installer.py --skip-exe      # 复用最近一次打包的程序目录
    python build_installer.py --portable      # 额外生成 zip
    python build_installer.py --keep-old      # 不清理 dist 里的旧版本产物

版本号唯一来源是 HG/version.py。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP_DIR_NAME = "HG"
OUT_DIR = ROOT / "dist" / "installer"
ISS = ROOT / "installer.iss"
ISL = ROOT / "packaging" / "ChineseSimplified.isl"
SETUP_PREFIX = "HG-Setup-v"
RUNTIME_DATA = ("HG_Backups", "backups", "recipes", "cache")


def read_version() -> str:
    text = (ROOT / "HG" / "version.py").read_text(encoding="utf-8")
    match = re.search(r'^APP_VERSION\s*=\s*["\']([^"\']+)["\']', text, re.M)
    if not match:
        raise RuntimeError("无法从 HG/version.py 读取 APP_VERSION")
    return match.group(1)


def ensure_utf8_bom() -> None:
    for path in (ISS, ISL):
        data = path.read_bytes()
        if not data.startswith(b"\xef\xbb\xbf"):
            path.write_bytes(b"\xef\xbb\xbf" + data)
            print(f"已为 {path.name} 补上 UTF-8 BOM", flush=True)


def find_iscc() -> str:
    env = os.environ.get("ISCC")
    if env and Path(env).is_file():
        return env
    found = shutil.which("ISCC") or shutil.which("iscc")
    if found:
        return found
    candidates = []
    for var in ("LOCALAPPDATA", "ProgramFiles(x86)", "ProgramFiles"):
        base = os.environ.get(var)
        if base:
            candidates.append(Path(base) / "Programs" / "Inno Setup 6" / "ISCC.exe")
            candidates.append(Path(base) / "Inno Setup 6" / "ISCC.exe")
    candidates += [
        Path("C:/Program Files (x86)/Inno Setup 6/ISCC.exe"),
        Path("C:/Program Files/Inno Setup 6/ISCC.exe"),
    ]
    for path in candidates:
        if path.is_file():
            return str(path)
    raise RuntimeError(
        "未找到 Inno Setup 编译器 ISCC.exe。请先安装 Inno Setup 6，"
        "或设置环境变量 ISCC 指向 ISCC.exe。")


def latest_staging_app() -> Path:
    candidates = [
        p for p in ROOT.glob("dist/staging_*/HG")
        if (p / "HG.exe").is_file()
    ]
    candidates += [p for p in (ROOT / "dist" / APP_DIR_NAME,)
                   if (p / "HG.exe").is_file()]
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        raise RuntimeError("找不到可复用的 HG 程序目录，请先完整构建一次")
    return candidates[0]


def build_exe() -> Path:
    stage = ROOT / "dist" / f"staging_{time.strftime('%Y%m%d_%H%M%S')}"
    stage.mkdir(parents=True, exist_ok=True)
    print(f"暂存目录: {stage}", flush=True)
    subprocess.run(
        [sys.executable, str(ROOT / "build_exe.py"),
         "--distpath", str(stage), "--workpath", str(stage / "work")],
        cwd=ROOT, check=True)
    app_dir = stage / APP_DIR_NAME
    if not (app_dir / "HG.exe").is_file():
        raise RuntimeError(f"打包结束但没有找到 {app_dir / 'HG.exe'}")
    return app_dir


def sanitize_app_dir(app_dir: Path) -> None:
    park = app_dir.parent / "_runtime_leftovers"
    moved = []
    for name in RUNTIME_DATA:
        src = app_dir / name
        if not src.exists():
            continue
        stamp = time.strftime("%H%M%S")
        dst = park / f"{stamp}_{name}"
        suffix = 0
        while dst.exists():
            suffix += 1
            dst = park / f"{stamp}_{suffix}_{name}"
        park.mkdir(exist_ok=True)
        src.rename(dst)
        moved.append(name)
    print("打包源干净（无运行时数据）" if not moved else
          f"已移出运行时数据: {', '.join(moved)}", flush=True)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def build_setup(version: str, iscc: str, app_dir: Path) -> Path:
    sanitize_app_dir(app_dir)
    ensure_utf8_bom()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{SETUP_PREFIX}{version}"
    cmd = [iscc, f"/dMyAppVersion={version}", f"/dSourceDir={app_dir}",
           f"/O{OUT_DIR}", f"/F{name}", str(ISS)]
    print("正在编译安装程序……", flush=True)
    result = subprocess.run(cmd, cwd=ROOT)
    if result.returncode != 0:
        raise RuntimeError(f"ISCC 编译失败，退出码 {result.returncode}")
    setup = OUT_DIR / f"{name}.exe"
    if not setup.is_file():
        raise RuntimeError(f"编译结束但没有找到 {setup}")
    digest = sha256_file(setup)
    (setup.with_name(setup.name + ".sha256")).write_text(
        f"sha256:{digest}  {setup.name}\n", encoding="utf-8")
    return setup


def build_portable(version: str, app_dir: Path) -> Path:
    print("正在生成免安装 zip……", flush=True)
    zip_path = OUT_DIR / f"HG-v{version}-win64.zip"
    shutil.make_archive(str(zip_path.with_suffix("")), "zip",
                        root_dir=str(app_dir.parent), base_dir=app_dir.name)
    return zip_path


def write_release_notes(version: str, setup: Path, zip_path: Path | None) -> Path:
    digest = sha256_file(setup)
    lines = [
        f"# HG v{version}",
        "",
        "- 本地单机数据修改工具：能力报告、配置/存档编辑、RPG Maker 编辑、内存扫描、变速、指针链与本地调试。",
        "- 全新版本，首个公开 Release。",
        "",
        "## 下载",
        "",
        "- 一键安装包：`" + setup.name + "`（推荐，覆盖升级保留设置与备份）",
        "- 免安装版：`" + (zip_path.name if zip_path else "未生成") + "`",
        "- 网盘地址：等待用户提供后补充",
        "",
        "## 校验",
        "",
        f"`sha256:{digest}  {setup.name}`",
        "",
        "> 仅供学习与本地个人使用；不碰 DRM、激活验证、联网校验与反作弊。",
    ]
    path = OUT_DIR / f"release_notes_v{version}.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def cleanup_old_builds(version: str) -> None:
    patterns = (
        re.compile(r"^HG-Setup-v(.+)\.exe$"),
        re.compile(r"^HG-Setup-v(.+)\.exe\.sha256$"),
        re.compile(r"^HG-v(.+)-win64\.zip$"),
        re.compile(r"^release_notes_v(.+)\.md$"),
    )
    removed = []
    for entry in OUT_DIR.iterdir():
        match = next((m for p in patterns if (m := p.match(entry.name))), None)
        if match and match.group(1) != version:
            try:
                entry.unlink()
                removed.append(entry.name)
            except OSError:
                pass
    if removed:
        print(f"已清理 {len(removed)} 个旧版本产物", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="构建 HG 安装程序")
    parser.add_argument("--skip-exe", action="store_true")
    parser.add_argument("--portable", action="store_true")
    parser.add_argument("--keep-old", action="store_true")
    args = parser.parse_args()

    version = read_version()
    iscc = find_iscc()
    print(f"版本 v{version} | ISCC: {iscc}", flush=True)
    app_dir = latest_staging_app() if args.skip_exe else build_exe()
    print(f"程序目录: {app_dir}", flush=True)

    setup = build_setup(version, iscc, app_dir)
    zip_path = build_portable(version, app_dir) if args.portable else None
    notes = write_release_notes(version, setup, zip_path)
    print(f"安装包: {setup} ({setup.stat().st_size / 1024 / 1024:.1f} MB)")
    if zip_path:
        print(f"便携包: {zip_path} ({zip_path.stat().st_size / 1024 / 1024:.1f} MB)")
    print(f"发布说明: {notes}")
    print("发布 Release 时请把 .sha256 文件里的那一行贴进发布说明。", flush=True)
    if not args.keep_old:
        cleanup_old_builds(version)
    print("构建完成。", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"构建失败: {exc}", file=sys.stderr)
        raise SystemExit(1)
