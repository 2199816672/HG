#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发版改版本号的唯一入口：同步 HG/version.py、README.md、installer.iss。"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SEMVER = re.compile(r"\d+\.\d+\.\d+")
TARGETS = {
    "HG/version.py": (r'(?m)^APP_VERSION\s*=\s*"([^"]+)"',
                      r'(?m)^(APP_VERSION\s*=\s*")[^"]*(")', r'\g<1>{ver}\g<2>'),
    "README.md": (r"(?m)^# HG v([^\s\r\n]+)", r"(?m)^(# HG v)[^\s\r\n]+", r"\g<1>{ver}"),
    "installer.iss": (r'(?m)^[ \t]*#define MyAppVersion "([^"]+)"',
                      r'(?m)^([ \t]*#define MyAppVersion ")[^"]*(")', r'\g<1>{ver}\g<2>'),
}


def _read(path: Path):
    raw = path.read_bytes()
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    return bom, raw[len(bom):].decode("utf-8")


def read_versions(root=ROOT) -> dict:
    result = {}
    for name, (find, _sub, _repl) in TARGETS.items():
        path = Path(root) / name
        if not path.is_file():
            result[name] = None
            continue
        _, text = _read(path)
        match = re.search(find, text)
        result[name] = match.group(1) if match else None
    return result


def check(root=ROOT) -> list[str]:
    versions = read_versions(root)
    base = versions.get("HG/version.py")
    problems = []
    if not base or not SEMVER.fullmatch(base):
        problems.append(f"HG/version.py：APP_VERSION 不合法：{base!r}")
    for name, value in versions.items():
        if value is None:
            problems.append(f"{name}：找不到版本号标记")
        elif base and value != base:
            problems.append(f"{name}: v{value} 与 APP_VERSION v{base} 不一致")
    return problems


def apply_version(version: str, root=ROOT) -> list[str]:
    if not SEMVER.fullmatch(version):
        raise ValueError("版本号必须是 x.y.z")
    changed = []
    for name, (_find, sub, repl) in TARGETS.items():
        path = Path(root) / name
        if not path.is_file():
            raise FileNotFoundError(path)
        bom, text = _read(path)
        new, count = re.subn(sub, repl.format(ver=version), text, count=1)
        if count != 1:
            raise RuntimeError(f"{name}：找不到可替换的版本号标记")
        if new != text:
            path.write_bytes(bom + new.encode("utf-8"))
            changed.append(name)
    problems = check(root)
    if problems:
        raise RuntimeError("; ".join(problems))
    return changed


def main() -> int:
    parser = argparse.ArgumentParser(description="同步 HG 版本号")
    parser.add_argument("version", nargs="?", help="新版本号，如 1.0.1")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        problems = check()
        for p in problems:
            print("[FAIL] " + p)
        if problems:
            return 1
        print(f"[OK] 版本一致：v{read_versions()['HG/version.py']}")
        return 0
    if args.version is None:
        for name, value in read_versions().items():
            print(f"{name}: {value}")
        problems = check()
        for p in problems:
            print("[FAIL] " + p)
        return 1 if problems else 0
    try:
        changed = apply_version(args.version)
    except (ValueError, RuntimeError, FileNotFoundError) as exc:
        print(f"[FAIL] {exc}")
        return 1
    print("已更新：" + (", ".join(changed) if changed else "无需改动"))
    print(f"下一步：python build_installer.py --portable；发布 tag 用 v{args.version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
