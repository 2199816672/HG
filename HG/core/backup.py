"""备份与一键还原：任何写入之前必须先成功创建备份。"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from dataclasses import asdict

from .models import BackupEntry

DEFAULT_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "HG", "backups")
INDEX = "index.json"


def ensure_dir(d: str) -> str:
    os.makedirs(d, exist_ok=True)
    return d


def _load_index(d: str) -> list[dict]:
    p = os.path.join(d, INDEX)
    if not os.path.isfile(p):
        return []
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_index(d: str, items: list[dict]):
    with open(os.path.join(d, INDEX), "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)


def list_backups(d: str = "") -> list[BackupEntry]:
    d = ensure_dir(d or DEFAULT_DIR)
    out = []
    for item in _load_index(d):
        try:
            out.append(BackupEntry(
                id=item["id"], created=item["created"], root=item["root"],
                files=[tuple(x) for x in item.get("files", [])],
                reason=item.get("reason", ""), size=item.get("size", 0)))
        except Exception:
            continue
    return sorted(out, key=lambda e: e.created, reverse=True)


def create_backup(files: list[str], root: str, reason: str = "", d: str = "") -> BackupEntry | None:
    """把每个文件复制进独立备份目录，并登记索引。失败返回 None。"""
    d = ensure_dir(d or DEFAULT_DIR)
    bid = time.strftime("%Y%m%d-%H%M%S") + "-" + os.urandom(3).hex()
    folder = os.path.join(d, bid)
    os.makedirs(folder, exist_ok=True)
    pairs: list[tuple[str, str]] = []
    total = 0
    try:
        for src in files:
            src = os.path.abspath(src)
            if not os.path.isfile(src):
                continue
            digest = hashlib.sha1(src.encode("utf-8")).hexdigest()[:16]
            name = digest + "_" + os.path.basename(src)
            dst = os.path.join(folder, name)
            shutil.copy2(src, dst)
            pairs.append((src, dst))
            total += os.path.getsize(dst)
        entry = BackupEntry(
            # 毫秒后缀：同一秒内连续备份也要能正确排出先后，否则「最新快照」可能选错
            id=bid, created=time.strftime("%Y-%m-%d %H:%M:%S")
                    + f".{int(time.time() * 1000) % 1000:03d}",
            root=root, files=pairs, reason=reason, size=total)
        idx = _load_index(d)
        idx.append(asdict(entry))
        _save_index(d, idx[-200:])
        return entry
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        return None


def restore(entry: BackupEntry, d: str = "") -> tuple[int, list[str]]:
    """把备份内容覆盖回原路径，返回 (成功数, 错误列表)。"""
    d = d or DEFAULT_DIR
    ok, errors = 0, []
    for src, bak in entry.files:
        try:
            if not os.path.isfile(bak):
                errors.append(f"备份文件缺失：{bak}")
                continue
            os.makedirs(os.path.dirname(src), exist_ok=True)
            shutil.copy2(bak, src)
            ok += 1
        except Exception as e:
            errors.append(f"{src}: {e}")
    return ok, errors


def delete_backup(entry: BackupEntry, d: str = ""):
    d = ensure_dir(d or DEFAULT_DIR)
    shutil.rmtree(os.path.join(d, entry.id), ignore_errors=True)
    _save_index(d, [x for x in _load_index(d) if x.get("id") != entry.id])


def readable_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 ** 2:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 ** 2:.1f} MB"
