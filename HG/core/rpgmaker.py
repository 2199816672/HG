"""RPG Maker 存档 / 数据库的读取与安全编辑。

MV/MZ：Base64(JSON)（MV 额外 LZString 压缩），保留 JsonEx 的 @ / @c / @r 标记。
XP/VX/VX Ace：Ruby Marshal 4.8，保留对象类、实例变量与引用表。
写入前由调用方创建备份；这里只做深拷贝 → 改值 → 原子替换，并回读校验。
"""
from __future__ import annotations

import base64
import copy
import gzip
import json
import os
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
    return sorted(candidates, key=lambda p: (len(os.path.basename(p)), p))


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
        out.append(RpgField("gold", "gold", "队伍金币", party["_gold"],
                            (Seg("key", "party"), Seg("key", "_gold")),
                            meaning="游戏里显示的持有金钱，改完进游戏立刻生效",
                            advice="常用的起步资金；建议先备份，别一次改得过高",
                            tier="recommended"))
    data = actors.get("_data") if isinstance(actors, dict) else None
    if isinstance(data, list):
        for i, actor in enumerate(data):
            if not isinstance(actor, dict):
                continue
            aid = actor.get("_actorId") or i
            title = db.actors.get(aid) or actor.get("_name") or f"角色 {aid}"
            base = (Seg("key", "actors"), Seg("key", "_data"), Seg("index", i))
            for attr, cn, meaning, advice in (
                ("_level", "等级", "角色等级，影响属性成长与可用技能", "通常 1~99，别超过游戏上限"),
                ("_hp", "当前 HP", "角色当前生命值", "战斗中也有效，别超过最大 HP 太多"),
                ("_mp", "当前 MP", "角色当前魔法值", "改成大数值可以少喝蓝药"),
            ):
                if attr in actor:
                    out.append(RpgField(f"actor:{aid}:{attr}", "actor", f"{title} · {cn}",
                                        actor[attr], base + (Seg("key", attr),),
                                        meaning=meaning, advice=advice,
                                        tier="recommended" if attr == "_level" else "normal"))
    data = variables.get("_data") if isinstance(variables, dict) else None
    if isinstance(data, list):
        for i, value in enumerate(data):
            if i == 0 or value is None:
                continue
            name = db.variables.get(i)
            if not name and value in (0, False, ""):
                continue
            out.append(RpgField(f"var:{i}", "variable", name or f"变量 {i}（未命名）", value,
                                (Seg("key", "variables"), Seg("key", "_data"), Seg("index", i)),
                                kind="bool" if isinstance(value, bool) else "int",
                                meaning="剧情 / 任务用的计数器，名称来自游戏数据库",
                                advice="不确定含义时先在游戏里改变它，再用内存页交叉确认",
                                tier="recommended" if name else "normal"))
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
            if fld.kind == "bool":
                value = bool(raw)
            elif isinstance(fld.value, bool):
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
