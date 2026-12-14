"""RPG Maker 存档 / 数据库的读取与安全编辑。

MV/MZ：Base64(JSON)、LZString、zlib(JSON)，以及部分汉化版把 zlib 字节
按 UTF-8 重新编码后写盘的变体；保留 JsonEx 的 @ / @c / @r 标记。
XP/VX/VX Ace：Ruby Marshal 4.8，保留对象类、实例变量与引用表。
写入前由调用方创建备份；这里只做深拷贝 → 改值 → 原子替换，并回读校验。
"""
from __future__ import annotations

import base64
import copy
import gzip
import json
import os
import zlib
from dataclasses import dataclass, field

from . import ruby_marshal as ruby
from .lzstring import compress_to_base64, decompress_from_base64
from .rpg_engine import RpgEngineInfo, is_rpg_save


@dataclass(frozen=True)
class Seg:
    kind: str                 # key / index / ivar / hash
    value: object


@dataclass
class RpgField:
    key: str
    category: str             # gold / actor / variable / switch / item / weapon / armor
    name: str
    value: object
    locator: tuple[Seg, ...]
    kind: str = "int"         # int / bool / text
    meaning: str = ""
    advice: str = ""
    tier: str = "recommended"


@dataclass
class RpgDatabase:
    actors: dict[int, str] = field(default_factory=dict)
    items: dict[int, str] = field(default_factory=dict)
    weapons: dict[int, str] = field(default_factory=dict)
    armors: dict[int, str] = field(default_factory=dict)
    skills: dict[int, str] = field(default_factory=dict)
    variables: dict[int, str] = field(default_factory=dict)
    switches: dict[int, str] = field(default_factory=dict)
    note: str = ""


@dataclass
class RpgSave:
    path: str
    version: str
    content: object
    fields: list[RpgField]
    encoding: str
    note: str = ""


def _read_bytes(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def _decode_text(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp932", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


# ------------------------------------------------------------------ database
def _json_db(root: str, filename: str) -> list:
    p = os.path.join(root, filename)
    if not os.path.isfile(p):
        return []
    try:
        data = json.loads(_decode_text(_read_bytes(p)))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _json_object(root: str, filename: str) -> dict:
    p = os.path.join(root, filename)
    if not os.path.isfile(p):
        return {}
    try:
        data = json.loads(_decode_text(_read_bytes(p)))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _ruby_object(root: str, filename: str):
    p = os.path.join(root, filename)
    if not os.path.isfile(p):
        return None
    try:
        data = _read_bytes(p)
        if data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
        obj = ruby.loads(data)
        if isinstance(obj, ruby.RubyObject):
            return obj
        if isinstance(obj, list) and obj and isinstance(obj[0], ruby.RubyObject):
            return obj[0]
        return None
    except Exception:
        return None


def _ruby_db(root: str, filename: str) -> list:
    p = os.path.join(root, filename)
    if not os.path.isfile(p):
        return []
    try:
        data = _read_bytes(p)
        if data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
        obj = ruby.loads(data)
        return list(obj) if isinstance(obj, list) else []
    except Exception:
        return []


def _names_from_rows(rows: list, key: str = "name") -> dict[int, str]:
    out: dict[int, str] = {}
    for i, row in enumerate(rows):
        if not row:
            continue
        if isinstance(row, dict):
            name = row.get(key) or row.get("_name") or row.get("@name")
        elif isinstance(row, ruby.RubyObject):
            v = row.get("name")
            name = v.text() if isinstance(v, ruby.RubyString) else v
        elif isinstance(row, ruby.RubyString):
            name = row.text()
        elif isinstance(row, str):
            name = row
        else:
            name = None
        if name:
            out[i] = str(name)
    return out


def load_database(root: str, info: RpgEngineInfo) -> RpgDatabase:
    db = RpgDatabase()
    if info.version in ("MV", "MZ"):
        data_dir = os.path.join(root, info.data_dir or "www/data")
        db.actors = _names_from_rows(_json_db(data_dir, "Actors.json"))
        db.items = _names_from_rows(_json_db(data_dir, "Items.json"))
        db.weapons = _names_from_rows(_json_db(data_dir, "Weapons.json"))
        db.armors = _names_from_rows(_json_db(data_dir, "Armors.json"))
        db.skills = _names_from_rows(_json_db(data_dir, "Skills.json"))
        system = _json_object(data_dir, "System.json")
        db.variables = _names_from_rows(system.get("variables", []))
        db.switches = _names_from_rows(system.get("switches", []))
    else:
        data_dir = os.path.join(root, info.data_dir or "Data")
        ext = info.db_ext
        db.actors = _names_from_rows(_ruby_db(data_dir, "Actors" + ext))
        db.items = _names_from_rows(_ruby_db(data_dir, "Items" + ext))
        db.weapons = _names_from_rows(_ruby_db(data_dir, "Weapons" + ext))
        db.armors = _names_from_rows(_ruby_db(data_dir, "Armors" + ext))
        db.skills = _names_from_rows(_ruby_db(data_dir, "Skills" + ext))
        system = _ruby_object(data_dir, "System" + ext)
        if system:
            for attr, target in (("variables", db.variables), ("switches", db.switches)):
                rows = system.get(attr)
                if isinstance(rows, list):
                    target.update(_names_from_rows(rows))
    if not any((db.actors, db.items, db.variables, db.switches)):
        db.note = "数据库名称未读到：可能是加密归档或精简发布，编辑时只能显示编号"
    return db


def find_saves(root: str, info: RpgEngineInfo, names: list[str] | None = None) -> list[str]:
    candidates: set[str] = set()
    if names:
        for n in names:
            p = os.path.join(root, n.replace("/", os.sep))
            if os.path.isfile(p) and is_rpg_save(p, info):
                candidates.add(os.path.abspath(p))
    for folder in (os.path.join(root, info.save_dir) if info.save_dir else root,
                   os.path.join(root, "save"), os.path.join(root, "Save")):
        if not os.path.isdir(folder):
            continue
        try:
            for fn in os.listdir(folder):
                p = os.path.join(folder, fn)
                if os.path.isfile(p) and is_rpg_save(p, info):
                    candidates.add(os.path.abspath(p))
        except OSError:
            pass
    # Windows 文件系统大小写不敏感：Save / save 是同一目录，按小写路径去重
    unique: dict[str, str] = {}
    for p in candidates:
        unique.setdefault(os.path.normcase(os.path.normpath(p)), p)
    return sorted(unique.values(), key=lambda p: (len(os.path.basename(p)), p))


# ------------------------------------------------------------------ access
def _get(obj, seg: Seg):
    if seg.kind == "index":
        return obj[seg.value] if isinstance(obj, (list, tuple)) and len(obj) > seg.value else None
    if seg.kind == "key":
        return obj.get(seg.value) if isinstance(obj, dict) else None
    if isinstance(obj, ruby.RubyHash):
        return obj.get(seg.value)
    if isinstance(obj, ruby.RubyObject):
        return obj.get(seg.value)
    if isinstance(obj, dict):
        return obj.get(str(seg.value))
    return None


def _set(obj, seg: Seg, value):
    if seg.kind == "index":
        obj[seg.value] = value
    elif seg.kind == "key":
        obj[seg.value] = value
    elif isinstance(obj, ruby.RubyHash):
        obj.set(seg.value, value)
    elif isinstance(obj, ruby.RubyObject):
        obj.set(seg.value, value)
    elif isinstance(obj, dict):
        obj[str(seg.value)] = value


def resolve(obj, locator: tuple[Seg, ...]):
    for seg in locator[:-1]:
        obj = _get(obj, seg)
        if obj is None:
            return None, None
    return obj, locator[-1]


# ------------------------------------------------------------------ save IO
def _decode_zlib_json(raw: bytes) -> tuple[object, str] | None:
    """解压 zlib(JSON)，兼容「压缩字节被按 latin-1 读、再按 UTF-8 写盘」的变体。

    部分打包版 / 汉化版用 JS 把二进制当字符串读写，zlib 头仍是 x\\x01，
    但每个字节被扩成 UTF-8 多字节。先尝试原样解压，再尝试反转这层编码。
    """
    candidates = [(raw, "zlib-json")]
    try:
        candidates.append((raw.decode("utf-8").encode("latin-1"),
                           "zlib-json-utf8-recode"))
    except (UnicodeDecodeError, UnicodeEncodeError):
        pass
    for data, encoding in candidates:
        try:
            out = zlib.decompress(data)
        except zlib.error:
            continue
        text = out.decode("utf-8-sig", "replace")
        try:
            obj = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, (dict, list)):
            return obj, encoding
    return None


def _decode_save(raw: bytes, version: str) -> tuple[object, str]:
    gzipped = raw[:2] == b"\x1f\x8b"
    if gzipped:
        raw = gzip.decompress(raw)
    if version in ("MV", "MZ"):
        text = _decode_text(raw).strip()
        # MV: LZString.compressToBase64；MZ: 直接 Base64(JSON)（少数版本仍用 LZ）
        for encoding, decode in (
            ("base64-json", lambda s: json.loads(base64.b64decode(s, validate=True))),
            ("base64-lzstring-json", lambda s: json.loads(decompress_from_base64(s))),
        ):
            try:
                data = decode(text)
                if isinstance(data, dict):
                    return data, encoding
            except Exception:
                continue
        # MZ 新存档：zlib(JSON)，可能有 UTF-8 重编码
        zlib_result = _decode_zlib_json(raw)
        if zlib_result and isinstance(zlib_result[0], dict):
            return zlib_result
        # 少数未压缩发布
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                return data, "json"
        except Exception:
            pass
        raise ValueError("存档不是可识别的 MV/MZ JSON 结构（可能额外加密）")
    if not raw.startswith(b"\x04\x08"):
        raise ValueError("存档不是 Ruby Marshal 4.8 数据（可能压缩或加密方式不同）")
    return ruby.loads(raw), "marshal-gzip" if gzipped else "marshal"


def _encode_save(content, version: str, encoding: str) -> bytes:
    if version in ("MV", "MZ"):
        text = json.dumps(content, ensure_ascii=False, separators=(",", ":"))
        if encoding == "json":
            return text.encode("utf-8")
        if encoding == "base64-json":
            return base64.b64encode(text.encode("utf-8"))
        if encoding == "base64-lzstring-json":
            return compress_to_base64(text).encode("ascii")
        if encoding in ("zlib-json", "zlib-json-utf8-recode"):
            packed = zlib.compress(text.encode("utf-8"))
            if encoding == "zlib-json-utf8-recode":
                # 原样还原写盘方式：latin-1 读字节 → UTF-8 写文件
                return packed.decode("latin-1").encode("utf-8")
            return packed
        raise ValueError(f"不支持的存档编码 {encoding}")
    payload = ruby.dumps(content)
    return gzip.compress(payload) if encoding == "marshal-gzip" else payload


def load_save(path: str, info: RpgEngineInfo, db: RpgDatabase) -> RpgSave:
    content, encoding = _decode_save(_read_bytes(path), info.version)
    fields: list[RpgField] = []
    if info.version in ("MV", "MZ"):
        fields = _fields_js(content, db)
        note = "MV/MZ JSON 存档，写入保留 JsonEx 引用标记"
    else:
        fields = _fields_ruby(content, db)
        note = "Ruby Marshal 存档，写入保留类与对象引用"
    return RpgSave(os.path.abspath(path), info.version, content, fields, encoding, note)


def _fields_js(c: dict, db: RpgDatabase) -> list[RpgField]:
    out: list[RpgField] = []
    party = c.get("party") or {}
    actors = c.get("actors") or {}
    variables = c.get("variables") or {}
    switches = c.get("switches") or {}

    if isinstance(party, dict) and "_gold" in party:
        used = any(isinstance(v, int) and v > 0 for v in (party.get("_gold"),))
        out.append(RpgField("gold", "gold", "引擎金币", party["_gold"],
                            (Seg("key", "party"), Seg("key", "_gold")),
                            meaning=("游戏使用的持有金钱" if used else
                                     "引擎自带金币字段，当前为 0；很多游戏改用「变量」存真正的钱，"
                                     "请在「变量」分类里搜「金 / 钱 / 所持」"),
                            advice="常用的起步资金；建议先备份，别一次改得过高",
                            tier="recommended"))
    data = actors.get("_data") if isinstance(actors, dict) else None
    if isinstance(data, list):
        for i, actor in enumerate(data):
            if not isinstance(actor, dict):
                continue
            aid = actor.get("_actorId") or i
            # 存档里的 _name 常被汉化/打包写坏（例如只剩一个全角字符），
            # 数据库的 Actors.json 才是可靠名字，优先用它。
            title = db.actors.get(aid) or actor.get("_name") or f"角色 {aid}"
            base = (Seg("key", "actors"), Seg("key", "_data"), Seg("index", i))
            for attr, cn, meaning, advice in (
                ("_level", "等级", "角色等级，影响属性成长与可用技能", "通常 1~99，别超过游戏上限"),
                ("_hp", "当前 HP", "角色当前生命值", "战斗中也有效，别超过最大 HP 太多"),
                ("_mp", "当前 MP", "角色当前魔法值", "改成大数值可以少喝蓝药"),
                ("_tp", "当前 TP", "角色当前额外技能点（TP）", "一般 0~100，取决于游戏设定"),
            ):
                if attr in actor:
                    out.append(RpgField(f"actor:{aid}:{attr}", "actor", f"{title} · {cn}",
                                        actor[attr], base + (Seg("key", attr),),
                                        meaning=meaning, advice=advice,
                                        tier="recommended" if attr == "_level" else "normal"))
            # 经验值按职业分桶：_exp 是 {classId: value}
            exp = actor.get("_exp")
            if isinstance(exp, dict):
                for class_id, value in exp.items():
                    if not isinstance(value, (int, float)):
                        continue
                    out.append(RpgField(f"actor:{aid}:exp:{class_id}", "actor",
                                        f"{title} · 经验值（职业 {class_id}）", value,
                                        base + (Seg("key", "_exp"), Seg("key", str(class_id))),
                                        meaning="升到下一级所需的累计经验，改大可直接升级",
                                        advice="别一次填太大，先按当前等级的合理值试",
                                        tier="normal"))
            # 装备槽：_equips 是 [{_dataClass, _itemId}]，填物品数据库编号
            equips = actor.get("_equips")
            if isinstance(equips, list):
                slot_names = ("武器", "盾牌", "头盔", "防具", "饰品")
                for slot, eq in enumerate(equips):
                    if not isinstance(eq, dict) or "_itemId" not in eq:
                        continue
                    label = slot_names[slot] if slot < len(slot_names) else f"装备 {slot + 1}"
                    out.append(RpgField(f"actor:{aid}:equip:{slot}", "equip",
                                        f"{title} · {label}", eq.get("_itemId", 0),
                                        base + (Seg("key", "_equips"), Seg("index", slot),
                                                Seg("key", "_itemId")),
                                        meaning="当前装备的数据库编号，0 表示空",
                                        advice="先在游戏里穿一件装备存档，照着编号改更保险",
                                        tier="normal"))
    data = variables.get("_data") if isinstance(variables, dict) else None
    if isinstance(data, list):
        for i, value in enumerate(data):
            if i == 0 or value is None:
                continue
            name = db.variables.get(i)
            if not name and value in (0, False, ""):
                continue
            # 有些游戏把真正的钱存在命名变量里（如「所持金」），引擎金币字段反而是 0。
            # 这类变量提到金币分类，用户搜「金币」就能直接找到。
            money = any(k in (name or "") for k in
                        ("所持金", "金币", "金钱", "持有金", "Gold", "gold", "money", "Money"))
            out.append(RpgField(f"var:{i}", "gold" if money else "variable",
                                name or f"变量 {i}（未命名）", value,
                                (Seg("key", "variables"), Seg("key", "_data"), Seg("index", i)),
                                kind="bool" if isinstance(value, bool) else "int",
                                meaning=("名为「%s」的变量，很可能是游戏真正使用的金钱" % name
                                         if money else "剧情 / 任务用的计数器，名称来自游戏数据库"),
                                advice=("这就是游戏内显示的钱，改完回存档生效；建议先备份"
                                        if money else
                                        "不确定含义时先在游戏里改变它，再用内存页交叉确认"),
                                tier="recommended"))
    data = switches.get("_data") if isinstance(switches, dict) else None
    if isinstance(data, list):
        for i, value in enumerate(data):
            if i == 0 or value is None:
                continue
            name = db.switches.get(i)
            if not name and not value:
                continue
            out.append(RpgField(f"switch:{i}", "switch", name or f"开关 {i}（未命名）", value,
                                (Seg("key", "switches"), Seg("key", "_data"), Seg("index", i)),
                                kind="bool",
                                meaning="剧情开关，控制事件是否触发",
                                advice="改成 true 前先确认它对应哪段剧情，避免卡关",
                                tier="recommended" if name else "normal"))
    # 独立开关（事件自己的 A/B/C/D 开关）：selfSwitches._data 是
    # {"mapId eventId letter": bool}，控制单个事件的分支。
    ss = c.get("selfSwitches")
    ss_data = ss.get("_data") if isinstance(ss, dict) else None
    if isinstance(ss_data, dict):
        for key, value in ss_data.items():
            if not isinstance(value, bool):
                continue
            out.append(RpgField(f"selfswitch:{key}", "selfswitch", f"独立开关 {key}", value,
                                (Seg("key", "selfSwitches"), Seg("key", "_data"), Seg("key", key)),
                                kind="bool", meaning="某个事件专属的开关（地图号 事件号 A/B/C/D）",
                                advice="只在对应事件上生效；不确定时先在游戏里触发一次再对照",
                                tier="normal"))

    # 玩家位置 / 移动速度 / 步数：常用于跳过卡关或快速移动。
    player = c.get("player")
    if isinstance(player, dict):
        for attr, cn, advice in (
            ("_mapId", "地图编号", "换地图前先确认目标地图存在，否则可能卡住"),
            ("_x", "所在 X 坐标", "改成目标地图内的坐标；太大可能出界"),
            ("_y", "所在 Y 坐标", "改成目标地图内的坐标；太大可能出界"),
            ("_moveSpeed", "移动速度", "原版通常 4~6，别超过 8 以免穿模"),
        ):
            src = player if attr == "_mapId" else (player.get("map") if False else player)
            value = src.get(attr)
            if isinstance(value, (int, float)):
                out.append(RpgField(f"player:{attr}", "position", f"玩家 · {cn}", value,
                                    (Seg("key", "player"), Seg("key", attr)),
                                    meaning="角色当前所在地图 / 坐标 / 移动速度",
                                    advice=advice, tier="normal"))
    map_info = c.get("map")
    if isinstance(map_info, dict) and isinstance(map_info.get("_mapId"), (int, float)):
        out.append(RpgField("player:currentMap", "position", "当前地图编号",
                            map_info["_mapId"], (Seg("key", "map"), Seg("key", "_mapId")),
                            meaning="存档所在的地图，和坐标一起决定读档位置",
                            advice="改地图编号后建议同步改坐标，避免落在墙里",
                            tier="normal"))
    if isinstance(party, dict) and isinstance(party.get("_steps"), (int, float)):
        out.append(RpgField("party:steps", "position", "行走步数", party["_steps"],
                            (Seg("key", "party"), Seg("key", "_steps")),
                            meaning="游戏记录的步数，某些剧情 / 成就按它触发",
                            advice="一般不用改；改大可能触发按步数计算的事件",
                            tier="normal"))

    # 系统开关：菜单 / 遇敌 / 队形 / 存档允许。
    system = c.get("system")
    if isinstance(system, dict):
        for attr, cn, meaning in (
            ("_menuEnabled", "允许菜单", "是否可打开游戏菜单"),
            ("_encounterEnabled", "允许遇敌", "关闭后走路不会触发随机战斗"),
            ("_formationEnabled", "允许队形", "是否可调整队伍排列"),
            ("_saveEnabled", "允许存档", "关闭后游戏内无法存档"),
        ):
            if isinstance(system.get(attr), bool):
                out.append(RpgField(f"system:{attr}", "system", f"系统 · {cn}", system[attr],
                                    (Seg("key", "system"), Seg("key", attr)), kind="bool",
                                    meaning=meaning,
                                    advice="关掉遇敌可安心跑图；关掉存档前记得手动备份",
                                    tier="normal"))

    out += _fields_inventory_js(party, db)
    return out


def _fields_inventory_js(party: dict, db: RpgDatabase) -> list[RpgField]:
    out: list[RpgField] = []
    for attr, category, names, cn in (
        ("_items", "item", db.items, "物品"),
        ("_weapons", "weapon", db.weapons, "武器"),
        ("_armors", "armor", db.armors, "防具"),
    ):
        bag = party.get(attr)
        if not isinstance(bag, dict):
            continue
        for key, count in bag.items():
            try:
                item_id = int(str(key).lstrip("@"))
            except ValueError:
                continue
            if not isinstance(count, int) or count <= 0:
                continue
            out.append(RpgField(f"{category}:{item_id}", category,
                                f"{cn} · {names.get(item_id, '#' + str(item_id))}",
                                count, (Seg("key", "party"), Seg("key", attr), Seg("key", key)),
                                meaning="背包数量，0 表示没有该物品",
                                advice="填 1 先试；关键任务道具别一次塞太多",
                                tier="normal"))
    return out


def _fields_ruby(root, db: RpgDatabase) -> list[RpgField]:
    out: list[RpgField] = []
    party = root.get(ruby.RubySymbol("party")) if isinstance(root, ruby.RubyHash) else None
    variables = root.get(ruby.RubySymbol("variables")) if isinstance(root, ruby.RubyHash) else None
    switches = root.get(ruby.RubySymbol("switches")) if isinstance(root, ruby.RubyHash) else None
    actors_root = root.get(ruby.RubySymbol("actors")) if isinstance(root, ruby.RubyHash) else None

    if isinstance(party, ruby.RubyObject) and party.get("gold") is not None:
        out.append(RpgField("gold", "gold", "队伍金币", party.get("gold"),
                            (Seg("hash", ruby.RubySymbol("party")), Seg("ivar", "gold")),
                            meaning="游戏里显示的持有金钱",
                            advice="改完进游戏立刻生效，建议先备份存档",
                            tier="recommended"))
    if isinstance(variables, ruby.RubyObject):
        data = variables.get("data")
        if isinstance(data, list):
            for i, value in enumerate(data):
                if i == 0 or value is None:
                    continue
                name = db.variables.get(i)
                if not name and value in (0, False, ""):
                    continue
                out.append(RpgField(f"var:{i}", "variable", name or f"变量 {i}（未命名）", value,
                                    (Seg("hash", ruby.RubySymbol("variables")),
                                     Seg("ivar", "data"), Seg("index", i)),
                                    kind="bool" if isinstance(value, bool) else "int",
                                    meaning="剧情 / 任务计数器", tier="recommended" if name else "normal"))
    if isinstance(switches, ruby.RubyObject):
        data = switches.get("data")
        if isinstance(data, list):
            for i, value in enumerate(data):
                if i == 0 or value is None:
                    continue
                name = db.switches.get(i)
                if not name and not value:
                    continue
                out.append(RpgField(f"switch:{i}", "switch", name or f"开关 {i}（未命名）", value,
                                    (Seg("hash", ruby.RubySymbol("switches")),
                                     Seg("ivar", "data"), Seg("index", i)),
                                    kind="bool", meaning="剧情开关，控制事件触发",
                                    advice="改成 true 前先确认对应剧情，避免卡关",
                                    tier="recommended" if name else "normal"))
    if isinstance(actors_root, ruby.RubyObject):
        data = actors_root.get("data")
        if isinstance(data, list):
            for i, actor in enumerate(data):
                if not isinstance(actor, ruby.RubyObject):
                    continue
                aid = actor.get("actor_id") or i
                title = db.actors.get(aid) or f"角色 {aid}"
                base = (Seg("hash", ruby.RubySymbol("actors")), Seg("ivar", "data"),
                        Seg("index", i))
                for attr, cn in (("level", "等级"), ("hp", "当前 HP"), ("mp", "当前 MP")):
                    val = actor.get(attr)
                    if isinstance(val, int):
                        out.append(RpgField(f"actor:{aid}:{attr}", "actor", f"{title} · {cn}", val,
                                            base + (Seg("ivar", attr),),
                                            meaning="角色战斗数值", tier="recommended" if attr == "level" else "normal"))
    if isinstance(party, ruby.RubyObject):
        for attr, category, names, cn in (
            ("items", "item", db.items, "物品"),
            ("weapons", "weapon", db.weapons, "武器"),
            ("armors", "armor", db.armors, "防具"),
        ):
            bag = party.get(attr)
            if not isinstance(bag, ruby.RubyHash):
                continue
            for k, count in bag.pairs:
                try:
                    item_id = int(k)
                except (TypeError, ValueError):
                    continue
                if isinstance(count, (int, float)) and count > 0:
                    out.append(RpgField(f"{category}:{item_id}", category,
                                        f"{cn} · {names.get(item_id, '#' + str(item_id))}",
                                        count,
                                        (Seg("hash", ruby.RubySymbol("party")),
                                         Seg("ivar", attr), Seg("hash", item_id)),
                                        meaning="背包数量", tier="normal"))
    return out


def add_item_field(save: RpgSave, category: str, item_id: int, db: RpgDatabase) -> str | None:
    """把一个数据库里的物品/装备加入可编辑列表（背包里还没有也能新增）。"""
    if category not in ("item", "weapon", "armor"):
        return None
    key = f"{category}:{item_id}"
    for fld in save.fields:
        if fld.key == key:
            return key
    attr, names, cn = {"item": ("_items", db.items, "物品"),
                       "weapon": ("_weapons", db.weapons, "武器"),
                       "armor": ("_armors", db.armors, "防具")}[category]
    if save.version in ("MV", "MZ"):
        locator = (Seg("key", "party"), Seg("key", attr), Seg("key", str(item_id)))
    else:
        locator = (Seg("hash", ruby.RubySymbol("party")), Seg("ivar", attr.lstrip("_")),
                   Seg("hash", item_id))
    save.fields.append(RpgField(
        key, category, f"{cn} · {names.get(item_id, '#' + str(item_id))}", 0, locator,
        meaning="背包数量，写入后会新增这条记录", advice="先填 1 验证，确认无误后再加量",
        tier="recommended"))
    return key


def apply_edits(save: RpgSave, edits: dict[str, object]) -> tuple[bool, str]:
    """在深拷贝上应用修改并原子写回，最后回读校验；返回 (成功, 说明)。"""
    try:
        content = copy.deepcopy(save.content)
        by_key = {f.key: f for f in save.fields}
        for key, raw in edits.items():
            fld = by_key.get(key)
            if not fld:
                return False, f"未知字段 {key}"
            if fld.kind == "bool" or isinstance(fld.value, bool):
                # bool("false") 恒为 True，必须按字符串语义解析
                if isinstance(raw, str):
                    value = raw.strip().lower() in ("true", "1", "yes", "on", "是", "开")
                else:
                    value = bool(raw)
            elif isinstance(fld.value, float):
                value = float(raw)
            else:
                value = int(str(raw).strip().replace(",", ""), 0) \
                    if str(raw).strip().lower().startswith("0x") else int(float(raw))
            obj, seg = resolve(content, fld.locator)
            if obj is None:
                return False, f"字段 {fld.name} 在存档中已不存在"
            _set(obj, seg, value)
        payload = _encode_save(content, save.version, save.encoding)
        # 回读校验：先确认字节能还原，再替换原文件
        check, _ = _decode_save(payload, save.version)
        if check is None:
            return False, "写回前校验失败，已取消写入"
        tmp = save.path + ".hg_tmp"
        with open(tmp, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, save.path)
        save.content = check
        applied = set()
        for fld in save.fields:
            if fld.key in edits:
                applied.add(fld.key)
                obj, seg = resolve(content, fld.locator)
                fld.value = _get(obj, seg) if obj is not None else edits[fld.key]
        return True, f"已写入 {len(edits)} 项修改并回读校验通过"
    except Exception as e:
        tmp = save.path + ".hg_tmp"
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        return False, f"写入失败：{e}"
