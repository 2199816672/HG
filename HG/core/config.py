"""HG 用户设置与最近项目（本地 JSON，不上传任何数据）。"""
from __future__ import annotations

import json
import os

CONFIG_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "HG")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")

DEFAULTS = {
    "dark": False,
    "disclaimer_accepted": False,
    "backup_dir": os.path.join(CONFIG_DIR, "backups"),
    "scan_save_locations": True,
    "max_candidates": 240,
    "auto_check_update": True,
    "show_all_processes": False,   # 进程选择默认隐藏系统/常见非游戏程序
    "recent": [],
    "recipes_dir": os.path.join(CONFIG_DIR, "recipes"),
}


def load() -> dict:
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        return {**DEFAULTS, **d}
    except Exception:
        return dict(DEFAULTS)


def save(cfg: dict) -> None:
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def add_recent(cfg: dict, path: str) -> dict:
    r = [p for p in cfg.get("recent", []) if p.lower() != path.lower()]
    r.insert(0, path)
    cfg["recent"] = r[:8]
    return cfg
