"""字段解释层：把「技术字段」翻译成「玩家看得懂、敢下手」的东西。

HG 的核心体验问题不是解析不出字段，而是解析出三千个 `Image[4]@path` 之后
用户不知道该改哪个。这一层负责四件事：

1. 生成可读名（中文键直接用，英文键查词典，数组索引给上下文）
2. 生成含义 / 改动影响 / 建议，明确标注「含义未确认」而不是瞎猜
3. 给字段分层（推荐 / 普通 / 不建议改 / 只读），让界面能默认降噪
4. 给文件定角色（存档 / 设置 / 资源清单 / 日志），供报告页生成引导

诚实原则：推断不出语义时直说，不为了「看起来智能」编造含义。
"""
from __future__ import annotations

import os
import re
from collections import defaultdict

from .models import CapabilityReport, Field, ParsedFile

# 键名 → (中文名, 含义)
GLOSSARY: dict[str, tuple[str, str]] = {
    "gold": ("金币", "游戏内的金币 / 主要货币，通常决定能买什么。"),
    "money": ("金钱", "游戏内货币。"),
    "coin": ("金币数", "金币或硬币类货币数量。"),
    "coins": ("金币数", "金币或硬币类货币数量。"),
    "cash": ("现金", "游戏内货币。"),
    "credit": ("点数", "可用于消费的点数 / 信用值。"),
    "credits": ("点数", "可用于消费的点数 / 信用值。"),
    "gem": ("宝石", "付费 / 稀有货币，改它可能影响商店与解锁。"),
    "gems": ("宝石", "付费 / 稀有货币，改它可能影响商店与解锁。"),
    "sun": ("阳光", "植物大战僵尸类游戏的种植资源。"),
    "sunlight": ("阳光", "种植 / 建造资源。"),
    "hp": ("生命值", "角色或单位的生命值。"),
    "maxhp": ("生命上限", "生命值上限。"),
    "health": ("生命值", "角色或单位的生命值。"),
    "life": ("生命 / 命数", "剩余生命或命数。"),
    "lives": ("命数", "剩余命数。"),
    "stamina": ("体力", "行动消耗的体力。"),
    "energy": ("能量", "技能 / 行动消耗的能量。"),
    "mp": ("魔法值", "魔法 / 技能资源。"),
    "mana": ("魔法值", "魔法 / 技能资源。"),
    "exp": ("经验值", "当前经验，通常决定升级。"),
    "xp": ("经验值", "当前经验，通常决定升级。"),
    "experience": ("经验值", "当前经验，通常决定升级。"),
    "level": ("等级", "角色 / 关卡等级。"),
    "lv": ("等级", "角色 / 关卡等级。"),
    "lvl": ("等级", "角色 / 关卡等级。"),
    "stage": ("关卡 / 阶段", "当前进度阶段。"),
    "wave": ("波次", "当前敌人波次。"),
    "atk": ("攻击力", "造成的伤害基数。"),
    "attack": ("攻击力", "造成的伤害基数。"),
    "damage": ("伤害", "伤害数值。"),
    "defense": ("防御力", "减伤数值。"),
    "def": ("防御力", "减伤数值。"),
    "speed": ("速度", "移动 / 攻击速度。"),
    "cooldown": ("冷却时间", "技能或卡牌冷却。"),
    "droprate": ("掉落率", "物品掉落概率，通常 0~1 或 0~100。"),
    "luck": ("幸运值", "影响随机结果的属性。"),
    "count": ("数量", "某类物品 / 资源的数量。"),
    "amount": ("数量", "数量值。"),
    "quantity": ("数量", "数量值。"),
    "stack": ("堆叠数", "物品堆叠数量。"),
    "difficulty": ("难度", "游戏难度选项。"),
    "volume": ("音量", "音量设置。"),
    "fullscreen": ("全屏", "是否全屏显示。"),
    "unlocked": ("已解锁", "解锁标记，通常 true / false。"),
    "completed": ("已完成", "完成标记。"),
    "cleared": ("已通关", "通关标记。"),
    "timesplayed": ("游玩次数", "启动 / 游玩次数统计。"),
    "金币": ("金币", "游戏内的金币 / 主要货币。"),
    "金钱": ("金钱", "游戏内货币。"),
    "银币": ("银币", "游戏内货币。"),
    "钻石": ("钻石", "稀有货币。"),
    "点券": ("点券", "可用于消费的点数。"),
    "阳光": ("阳光", "种植 / 建造资源。"),
    "生命": ("生命值", "角色或单位的生命值。"),
    "血量": ("血量", "角色或单位的生命值。"),
    "体力": ("体力", "行动消耗的体力。"),
    "经验": ("经验值", "当前经验，通常决定升级。"),
    "等级": ("等级", "角色 / 关卡等级。"),
    "层数": ("层数", "当前层数 / 进度。"),
    "进度": ("进度", "游戏进度。"),
    "攻击": ("攻击力", "造成的伤害基数。"),
    "防御": ("防御力", "减伤数值。"),
    "速度": ("速度", "移动 / 攻击速度。"),
    "暴击": ("暴击", "暴击率或暴击伤害。"),
    "数量": ("数量", "物品 / 资源数量。"),
    "库存": ("库存", "背包中的存量。"),
    "物品": ("物品", "物品相关字段。"),
    "掉落": ("掉落", "掉落相关配置。"),
    "概率": ("概率", "概率值，常见范围 0~1 或 0~100。"),
    "爆率": ("爆率", "掉落概率。"),
    "难度": ("难度", "游戏难度选项。"),
    "音量": ("音量", "音量设置。"),
    "解锁": ("解锁", "解锁标记或解锁列表。"),
    "通关": ("通关", "通关标记。"),
    "存档": ("存档", "存档相关字段。"),
    "尸首数": ("尸首数", "该版本自定义的计数值（字面为「尸首数」），可能是击杀或可用资源，具体以游戏内显示为准。"),
    "花费尸首数": ("花费尸首数", "与「尸首数」配对的消耗 / 差值字段，可能为累计消耗。"),
}

# 文件角色：文件名特征 → (角色, 优先级, 是否噪音)
NOISE_FILE_PATTERNS = (
    "crash", "readme", "玩前必读", "说明", "changelog", "license", "credits",
    ".log", "resources.xml", "resource.xml", "manifest", "partner.xml",
    "launcher", "eula", "version.txt",
)
SAVE_FILE_PATTERNS = (
    "save", "user", "profile", "player", "progress", "存档", "record",
    "persistent", "slot", "rouge", "rogue",
)
CONFIG_FILE_PATTERNS = ("config", "setting", "option", "options", "pref", "配置", "设置")

RESOURCE_EXTS = (".png", ".jpg", ".jpeg", ".dds", ".ogg", ".mp3", ".wav",
                ".mo3", ".au", ".gif", ".ico", ".xml.compiled", ".reanim",
                ".tga", ".bmp", ".webp", ".flac", ".bin")

_ARRAY_IDX = re.compile(r"\[(\d+)\]")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", str(s).lower())


def file_role(path: str, report: CapabilityReport | None = None) -> tuple[str, int, bool, str]:
    """返回 (角色名, 优先级, 是否噪音, 来源标记)。"""
    name = os.path.basename(path).lower()
    low = path.lower().replace("\\", "/")
    origin = "game"
    if report:
        for s in report.save_locations:
            if os.path.normcase(os.path.abspath(path)).startswith(
                    os.path.normcase(os.path.abspath(s))):
                origin = "save"
                break
    home = os.environ.get("USERPROFILE", "").lower().replace("\\", "/")
    if home and low.startswith(home) and any(
            k in low for k in ("/appdata/", "/documents/", "/saved games/", "/localLow/".lower())):
        origin = "save"
    if any(k in name for k in NOISE_FILE_PATTERNS):
        return "日志 / 资源清单", 0, True, origin
    if origin == "save":
        return "游戏存档 / 进度", 100, False, origin
    if any(k in name for k in SAVE_FILE_PATTERNS):
        return "疑似存档文件", 90, False, "save"
    if any(k in name for k in CONFIG_FILE_PATTERNS):
        return "设置 / 配置文件", 65, False, origin
    if "/properties/" in low or "/config/" in low or "/data/" in low:
        return "游戏数据文件", 50, False, origin
    return "游戏目录内文件", 35, False, origin


def _value_looks_like_resource(v) -> bool:
    if not isinstance(v, str):
        return False
    s = v.strip().lower()
    if not s:
        return False
    if s.endswith(RESOURCE_EXTS):
        return True
    if ("/" in s or "\\" in s) and not s.startswith("http"):
        return True
    if s.startswith(("image_", "sound_", "resource_", "reanim_", "font_")):
        return True
    if s in ("images", "properties", "sounds", "fonts", "particles", "reanim"):
        return True
    return False


def _value_looks_like_prose(v) -> bool:
    """长句 / 本地化文本：不是可改的配置数值。"""
    if not isinstance(v, str):
        return False
    s = v.strip()
    return len(s) > 24 and (" " in s or any(c in s for c in "，。！？；、：")) 


def _path_looks_like_manifest(path: str) -> bool:
    p = path.lower()
    return any(k in p for k in ("resourcemanifest", "setdefaults", "@idprefix",
                                "@path", "@a8r8g8b8", "@id", "manifest."))


def _split_context(path: str) -> tuple[str, str, list[int]]:
    """返回 (可读上下文, 最后一段键名, 索引序列)。"""
    idxs = [int(x) for x in _ARRAY_IDX.findall(path)]
    base = _ARRAY_IDX.sub("", path)
    parts = [p for p in base.split(".") if p]
    last = parts[-1] if parts else base
    if _norm(last).isdigit():
        parts = parts[:-1]
    ctx = " › ".join(p.lstrip("@") for p in parts)
    return ctx, last, idxs


def _group_hint(fields: list[Field]) -> dict[str, tuple[str, list]]:
    """按同层数组归组，保守描述「这一组大概是什么」并给出同组值示例。"""
    groups: dict[str, list] = defaultdict(list)
    for f in fields:
        m = re.match(r"^(.*?)\[\d+\]$", f.path)
        if m:
            groups[m.group(1)].append(f.value)
    hints: dict[str, tuple[str, list]] = {}
    for key, vals in groups.items():
        scalars = [v for v in vals if isinstance(v, (str, int, float))]
        if len(scalars) < 2:
            continue
        chinese = sum(1 for v in scalars if isinstance(v, str) and
                      re.search(r"[\u4e00-\u9fff]", v))
        nums = sum(1 for v in scalars if isinstance(v, (int, float)))
        if chinese >= len(scalars) * 0.7:
            h = "这一组是中文名称列表，通常是卡槽植物、已解锁内容、僵尸编制或选项文本"
        elif nums >= len(scalars) * 0.7:
            h = "这一组是无键名数值列表，游戏用位置顺序区分含义"
        elif all(_value_looks_like_resource(v) for v in scalars):
            h = "这一组是资源路径列表"
        else:
            continue
        sample = [str(v)[:18] for v in scalars[:7]]
        hints[key] = (h, sample)
    return hints


def describe_file(pf: ParsedFile, report: CapabilityReport | None = None) -> dict:
    """给每个字段补上可读名、含义、建议、分层。返回文件级摘要。"""
    role, priority, noise_file, origin = file_role(pf.path, report)
    hints = _group_hint(pf.fields)
    counts: dict[str, int] = defaultdict(int)
    for f in pf.fields:
        f.origin = origin
        ctx, last, idxs = _split_context(f.path)
        f.context = ctx or os.path.basename(pf.path)
        key = _norm(last.lstrip("@"))
        gloss = GLOSSARY.get(key)
        is_res = _value_looks_like_resource(f.value) or _path_looks_like_manifest(f.path)
        is_prose = _value_looks_like_prose(f.value)
        dangerous = (f.note.startswith("疑似校验") or not f.writable)

        # ---- 分层
        if dangerous:
            tier = "readonly"
        elif noise_file or is_res or is_prose:
            tier = "noise"
        elif (f.semantic and f.confidence >= 0.85 and f.is_number) or \
             (gloss and f.is_number):
            tier = "recommended"
        elif origin == "save" and f.is_number:
            tier = "recommended"
        elif origin == "save":
            tier = "normal"
        elif f.is_number and f.semantic:
            tier = "recommended"
        else:
            tier = "normal"
        f.tier = tier

        # ---- 可读名
        if gloss:
            name = gloss[0]
        elif last.startswith("@"):
            attr = {"id": "标识 ID", "path": "资源路径", "name": "名称",
                    "value": "值", "idprefix": "ID 前缀"}.get(last.lstrip("@").lower(),
                                                              last.lstrip("@"))
            name = attr
        elif idxs and _norm(last).isdigit():
            parent = ctx.split(" › ")[-1] if ctx else "数组"
            name = f"{parent} · 第 {idxs[-1] + 1} 项"
        elif idxs:
            name = f"{last.lstrip('@') or '数组'} · 第 {idxs[-1] + 1} 项"
        else:
            name = last.lstrip("@") or f.path
        if idxs and gloss is None and not _norm(last).isdigit() and not name.endswith("项"):
            name = f"{name} · 第 {idxs[-1] + 1} 项"
        f.display_name = name

        # ---- 含义
        if gloss:
            meaning = gloss[1]
        elif is_res:
            meaning = ("资源清单里的路径 / 标识，用来让游戏找到贴图、音频或字体；"
                       "它不是游戏数值，改它不会增加金币、伤害或进度。")
        elif noise_file:
            meaning = "日志或说明文件里的文本，不是游戏数据。"
        elif is_prose:
            meaning = "界面 / 剧情的本地化文本，不是数值配置；改它只会改变显示文字。"
        elif idxs:
            group_key = re.sub(r"\[\d+\]$", "", f.path)
            hint = hints.get(group_key)
            meaning = f"存档「{ctx}」中的第 {idxs[-1] + 1} 项，值为「{f.display_value}」。"
            if hint:
                meaning += f" {hint[0]}。同组其他值：{'、'.join(hint[1])}。"
            else:
                meaning += " 这个数组没有键名，HG 无法确认它代表什么。"
        elif any("\u4e00-\u9fff" <= ch <= "\u9fff" for ch in last):
            meaning = f"存档字段「{last}」。键名是中文，含义以游戏内叫法为准。"
        else:
            meaning = f"数据字段「{last}」，位于 {ctx or os.path.basename(pf.path)}。"
        if f.semantic and f.confidence >= 0.85 and not is_res:
            from .recipes import label_of
            meaning += f" 语义上疑似「{label_of(f.semantic)}」类。"
        f.meaning = meaning

        # ---- 建议 / 影响
        if tier == "readonly":
            advice = "疑似校验 / 版本字段，改动可能让存档读取失败，已锁定为只读。"
        elif tier == "noise":
            advice = "不建议修改：改错只会让资源加载失败，不会带来护肝效果。"
        elif idxs and not gloss:
            advice = ("含义未在数据里标注。建议先备份、只小幅度试改一项，"
                      "启动游戏确认变化后再决定是否继续。")
        elif f.is_number:
            advice = ("数值型字段，改完会直接写回文件。建议先小幅调整（如 ×2），"
                      "进游戏看效果；HG 写入前会自动备份、写入后回读校验。")
        else:
            advice = ("文本 / 开关型字段，通常需要填游戏认可的值"
                      "（如物品名、模式名、true / false）。不确定的话先别改。")
        f.advice = advice
        counts[tier] += 1

    pf.meta["role"] = role
    pf.meta["priority"] = priority
    pf.meta["noise_file"] = noise_file
    pf.meta["origin"] = origin
    pf.meta["tier_counts"] = dict(counts)
    return {"role": role, "priority": priority, "noise": noise_file,
            "origin": origin, "counts": dict(counts)}


def summarize(parsed: list[ParsedFile], report: CapabilityReport | None) -> str:
    """一句话告诉用户「这个游戏里 HG 到底能改什么」。"""
    rec = sum(1 for p in parsed for f in p.fields if f.tier == "recommended")
    saves = [p for p in parsed if p.meta.get("origin") == "save" and p.fields]
    if saves and rec:
        names = "、".join(os.path.basename(p.path) for p in saves[:3])
        return (f"找到 {len(saves)} 个存档文件（{names}），其中约 {rec} 个字段值得优先看；"
                f"金币 / 阳光这类运行时数值如果这里没有，去「内存修改」页按当前数值扫描定位。")
    if rec:
        return (f"发现约 {rec} 个可疑的数值字段，但没有定位到明确的游戏存档，建议先核对来源文件；"
                f"运行时数值请用「内存修改」页。")
    if parsed and any(p.fields for p in parsed):
        return ("只找到资源清单 / 日志类字段，没有可改的游戏数值；"
                "这类游戏的金币、生命通常在内存里，请用「内存修改」页按数值扫描。")
    return ("没有找到可自动处理的数据文件；报告里给出了具体原因与手工路径，"
            "运行时数值可尝试「内存修改」页。")
