"""语义规则库：把字段名映射成玩家能理解的类别。

这是「护肝」体验的关键：让人一眼看出哪个是金币、哪个是经验、哪个改了会崩。
规则是启发式的，永远允许为具体游戏补充 recipe 文件（JSON，放在 recipes/ 目录）。
"""
from __future__ import annotations

import json
import os
import re

from .models import Field

CATEGORIES: dict[str, dict] = {
    "currency": {"label": "货币 / 资源", "keywords": [
        "gold", "coin", "money", "cash", "credit", "currency", "gil", "zenny",
        "gem", "crystal", "diamond", "soul", "point", "wallet", "balance",
        "金币", "金钱", "银币", "钻石", "点券", "资金", "素材"], "weight": 1.0},
    "health": {"label": "生命 / 体力", "keywords": [
        "hp", "maxhp", "health", "hitpoint", "life", "stamina", "energy",
        "vigor", "endurance", "生命", "血量", "体力", "耐力"], "weight": 0.95},
    "mana": {"label": "魔法 / 能量", "keywords": [
        "mp", "mana", "sp", "magic", "spirit", "magicpoint", "魔法", "蓝量"], "weight": 0.9},
    "exp": {"label": "经验 / 熟练度", "keywords": [
        "exp", "xp", "experience", "proficiency", "mastery", "经验", "熟练度"], "weight": 1.0},
    "level": {"label": "等级 / 进度", "keywords": [
        "level", "lv", "lvl", "rank", "tier", "grade", "stage", "floor",
        "等级", "阶级", "层数", "进度"], "weight": 0.9},
    "stat": {"label": "属性 / 战斗", "keywords": [
        "atk", "attack", "damage", "def", "defense", "str", "dex", "int",
        "speed", "crit", "power", "attackpower", "攻击", "防御", "速度", "暴击", "力量"], "weight": 0.85},
    "item": {"label": "物品 / 数量", "keywords": [
        "item", "inventory", "count", "amount", "quantity", "num", "stack",
        "stock", "slot", "material", "数量", "库存", "物品", "材料"], "weight": 0.95},
    "drop": {"label": "掉落 / 概率", "keywords": [
        "drop", "droprate", "rate", "chance", "probability", "luck", "rarity",
        "掉落", "概率", "爆率", "稀有度"], "weight": 0.9},
    "time": {"label": "时间 / 冷却", "keywords": [
        "time", "timer", "cooldown", "duration", "delay", "interval",
        "时间", "冷却", "计时"], "weight": 0.7},
    "unlock": {"label": "解锁 / 标记", "keywords": [
        "unlock", "unlocked", "flag", "cleared", "completed", "achieved",
        "seen", "discovered", "解锁", "通关", "已获得"], "weight": 0.8},
    "setting": {"label": "设置 / 选项", "keywords": [
        "volume", "brightness", "resolution", "language", "difficulty",
        "fullscreen", "音量", "亮度", "难度", "语言"], "weight": 0.6},
}

# 高危字段：改了极易损坏存档，UI 上要打警示
DANGER_PATTERNS = [
    "checksum", "hash", "signature", "version", "magic", "uuid", "guid",
    "seed", "timestamp", "crc", "token", "saveid", "checksum_", "digest",
]

CATEGORY_ORDER = list(CATEGORIES)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", text.lower())


# 这些键名只是结构元数据，不该被当成「玩家可改的东西」
STOP_KEYS = {
    "id", "path", "name", "key", "type", "init", "default", "version",
    "prefix", "idprefix", "value", "index", "count2", "string", "boolean",
    "integer", "float", "resource", "resources", "setdefaults", "image",
    "sound", "font", "particle", "flag", "build", "num2", "threadid",
}

# 宽泛关键词：只有「完全等于键名」才算命中，避免 sp 命中 Times Played、
# str 命中 String、num 命中 Build Num 这类误报
SHORT_KEYWORDS = {"sp", "mp", "hp", "lv", "xp", "exp", "def", "atk", "int",
                  "str", "dex", "num", "rate", "tier", "rank", "grade",
                  "floor", "seen", "time", "gold", "coin", "cash", "gem",
                  "life", "wave", "slot", "stock", "luck", "speed"}


def classify(field: Field) -> tuple[str, float]:
    """返回 (类别 key, 置信度)。只以键名为主，路径仅作低置信度参考。"""
    lab = _norm(field.label)
    last = _norm(field.path.split(".")[-1].split("[")[0].split("@")[-1])
    key_name = lab if lab and not lab.isdigit() else last
    if not key_name or key_name in STOP_KEYS:
        return "", 0.0
    path_norm = _norm(field.path)
    best, score = "", 0.0
    for key, cfg in CATEGORIES.items():
        for kw in cfg["keywords"]:
            n = _norm(kw)
            if not n:
                continue
            if n == key_name:
                s = cfg["weight"] * 0.97
            elif n in SHORT_KEYWORDS:
                continue                       # 短词不允许模糊匹配
            elif len(n) >= 4 and n in key_name:
                s = cfg["weight"] * 0.85
            elif len(n) >= 6 and n in path_norm:
                s = cfg["weight"] * 0.6
            else:
                continue
            if s > score:
                best, score = key, min(1.0, s)
    if best and field.is_number:
        score = min(1.0, score + 0.05)
    return best, score


def is_dangerous(field: Field) -> bool:
    hay = _norm(f"{field.label} {field.path}")
    return any(_norm(p) in hay for p in DANGER_PATTERNS)


def label_of(key: str) -> str:
    return CATEGORIES.get(key, {}).get("label", "其他字段")


def annotate(fields: list[Field], recipes_dir: str = "") -> None:
    """就地补充 semantic / confidence / note。"""
    custom = {}
    if recipes_dir and os.path.isdir(recipes_dir):
        for fn in os.listdir(recipes_dir):
            if fn.lower().endswith(".json"):
                try:
                    with open(os.path.join(recipes_dir, fn), "r", encoding="utf-8") as f:
                        custom.update(json.load(f))
                except Exception:
                    continue
    for f in fields:
        key, score = classify(f)
        override = custom.get(f.path) or custom.get(f.label)
        if isinstance(override, str) and override in CATEGORIES:
            key, score = override, 1.0
        elif isinstance(override, dict):
            key = override.get("category", key)
            score = float(override.get("confidence", 1.0))
            if override.get("readonly"):
                f.writable = False
        f.semantic = key
        f.confidence = score
        if is_dangerous(f):
            f.writable = False
            f.note = "疑似校验/版本字段，修改可能使存档失效"
        elif key and score >= 0.85 and f.is_number:
            f.note = label_of(key) + " · 常见护肝目标"
