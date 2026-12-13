"""能力探测：从 exe 与目录特征判断引擎，并给出可信度、证据与手工路径。

原则是「回答这个目录里有什么，而不是猜这是什么引擎」。识别不到就直说，
不硬凑界面。
"""
from __future__ import annotations

import os
import re

from .models import EngineHint
from .rpg_engine import detect_rpg_maker
from .popcap_pak import describe as describe_popcap
from .popcap_pak import inspect as inspect_popcap
from .popcap_pak import is_popcap_pak, is_unreal_pak
from .safety import read_exe_bytes

try:
    import pefile
except ImportError:
    pefile = None

SKIP_DIRS = {
    "node_modules", ".git", ".svn", "__pycache__", "windows", "system32",
    "syswow64", "microsoft", "nvidia", "directx", "redist", "vcredist",
    "dotnet", "cache", "caches", "temp", "tmp", "logs", "crash", "crashes",
    "$recycle.bin", "system volume information",
    "backups", "backup", "_backups", "_bk", "_bk2", ".hg_backup", "hg_backups",
}

GENERIC_MANUAL = (
    "未发现可自动处理的明文配置或存档结构。可用 Cheat Engine 定位内存数值，"
    "或寻找该游戏专用的存档编辑器 / 模组工具；HG 不会对未知二进制做猜测性改写。"
)

ENGINE_MANUAL = {
    "Unreal Engine": (
        "Unreal 的数据通常在 .pak / .utoc 容器内，并可能带 AES 加密、Oodle 压缩与索引签名。"
        "建议用 FModel / UnrealPak（仅限未加密、无签名校验的本地资源）查看，"
        "再由对应游戏的模组工具替换；HG 不自动提取密钥，也不重建 pak。"
    ),
    "Unity (IL2CPP)": (
        "IL2CPP 的数值多编译进 libil2cpp / GameAssembly.dll，需 Il2CppDumper 之类工具"
        "结合 global-metadata.dat 定位偏移。HG 只处理外置明文配置，不做 IL 补丁。"
    ),
    "Unity (Mono)": (
        "数值可能写在 Assembly-CSharp.dll 的 IL 常量里，用 dnSpy / ILSpy 定位后修改；"
        "Unity 序列化资源可用 UnityPy 脚本按具体资源导出导入。"
    ),
    "PyInstaller": (
        "可用 pyinstxtractor 解包得到 .pyc，再按 Python 版本反编译或编辑脚本常量；"
        "Python 3.11+ 的字节码兼容性差异较大。"
    ),
    "GameMaker": "data.win 为 GameMaker 打包数据，建议使用 UndertaleModTool 类工具查看。",
    "RPG Maker MV": "HG 可解码 www/save/fileN.rpgsave 并编辑金币、角色、变量、开关与背包；加密存档需专用工具。",
    "RPG Maker MZ": "HG 可解码 www/save/fileN.rmmzsave 并编辑金币、角色、变量、开关与背包；加密存档需专用工具。",
    "RPG Maker VX Ace": "HG 可解析 SaveN.rvdata2（Ruby Marshal）并编辑金币、角色、变量、开关与背包。",
    "RPG Maker VX": "HG 可解析 SaveN.rvdata（Ruby Marshal）并编辑金币、角色、变量与开关。",
    "RPG Maker XP": "HG 可解析 SaveN.rxdata（Ruby Marshal）并编辑金币、角色、变量与开关。",
    "Godot": ".pck 资源包可用 GDRETools 解包，HG 只处理外置明文配置。",
    "Ren'Py": "存档在 game/saves 与 persistent，可用 UnRen 或控制台；.rpyc 需反编译工具。",
    "PopCap / SexyFramework": (
        "这是《植物大战僵尸》及 PopCap 系游戏的引擎。main.pak 是资源容器（贴图 / 音频 / 字体 / 编译动画），"
        "阳光、金币、冷却、植物伤害等数值硬编码在 exe 或运行时内存里，改 pak 里的文件不会改变这些数值。"
        "可行路径：使用本目录自带的 PvZ_Tools 修改器，或 Cheat Engine 定位内存数值；"
        "HG 只处理外置的明文存档 / 配置。"
    ),
}

# 目录里自带的第三方修改器 / 工具：识别出来要明确告诉用户，别让人白找
HELPER_PATTERNS = ("tools", "trainer", "modifier", "修改器", "辅助", "cheat",
                   "editor", "patcher", "存档编辑")


def pe_imports(path: str) -> list[str]:
    if not pefile or not path or not os.path.isfile(path):
        return []
    try:
        pe = pefile.PE(path, fast_load=True)
        pe.parse_data_directories(
            directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])
        out = []
        for entry in getattr(pe, "DIRECTORY_ENTRY_IMPORT", []):
            try:
                out.append(entry.dll.decode("ascii", "ignore").lower())
            except Exception:
                pass
        pe.close()
        return out
    except Exception:
        return []


def pe_product_name(path: str) -> str:
    if not pefile or not path or not os.path.isfile(path):
        return ""
    try:
        pe = pefile.PE(path, fast_load=True)
        pe.parse_data_directories(
            directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
        for entry in getattr(pe, "FileInfo", []):
            for info in getattr(entry, "StringTable", []):
                for k, v in info.entries.items():
                    if k.decode("ascii", "ignore") in ("ProductName", "FileDescription"):
                        name = v.decode("utf-8", "ignore").strip()
                        if name:
                            pe.close()
                            return name
        pe.close()
    except Exception:
        pass
    return ""


def string_hints(path: str) -> dict[str, bool]:
    blob = read_exe_bytes(path) if path else b""
    if not blob:
        return {}
    low = blob.lower()
    keys = {
        "unity": [b"unityplayer", b"unityengine", b"mono.dll", b"il2cpp", b"global-metadata"],
        # 短串（ue4 / ue5）在任意 exe 里都可能出现，会造成严重误报，已移除
        "unreal": [b"unreal engine", b"pakchunk", b"io store", b"iostore",
                   b"engine/binaries/win64", b"/game/content/"],
        "pyinstaller": [b"_meipass", b"pyz-00.pyz", b"pyi-", b"pyimod"],
        "godot": [b"godot", b".pck"],
        "gamemaker": [b"gamemaker", b"data.win"],
        "renpy": [b"renpy", b"ren'py"],
        "rpgmaker": [b"rgss", b"rpg maker", b"rpgmaker"],
        # mscoree.dll 会作为 MSVC CRT 的静态字符串出现在纯 C++ 程序里（伴随
        # "access violation - no rtti data!"），因此 .NET 判定只能看导入表
        "dotnet": [b"monogame", b"microsoft.xna.framework"],
        "denuvo": [b"denuvo"],
    }
    out = {}
    for k, needles in keys.items():
        out[k] = any(n in low or n.decode("ascii", "ignore").encode("utf-16-le").lower() in low
                     for n in needles)
    return out


def detect_engines(root: str, exe: str, names: list[str]) -> list[EngineHint]:
    """names: 扫描得到的相对/绝对文件名列表（小写化后用于匹配）。"""
    raw = [n.replace("\\", "/") for n in names]
    rel = [n.lower() for n in raw]
    low = [n.rsplit("/", 1)[-1] for n in rel]
    joined = set(low)

    def full(n: str) -> str:
        return os.path.join(root, n.replace("/", os.sep))
    imports = pe_imports(exe)
    hints = string_hints(exe)
    results: list[EngineHint] = []

    def add(name, conf, evidence, supported=True, manual=None):
        results.append(EngineHint(
            name=name, confidence=min(1.0, conf), evidence=evidence,
            supported=supported,
            manual_path=manual or ENGINE_MANUAL.get(name, GENERIC_MANUAL)))

    # Unity IL2CPP
    ev = []
    if "gameassembly.dll" in joined:
        ev.append("GameAssembly.dll")
    if any("global-metadata.dat" in n for n in low):
        ev.append("global-metadata.dat")
    if any("il2cpp_data" in n for n in low):
        ev.append("il2cpp_data/")
    if b"il2cpp" in (read_exe_bytes(exe, 6_000_000).lower() if exe else b""):
        ev.append("exe 内含 IL2CPP 特征串")
    if ev:
        add("Unity (IL2CPP)", 0.55 + 0.12 * len(ev), ev, supported=True)

    # Unity Mono
    ev = []
    if "unityplayer.dll" in joined:
        ev.append("UnityPlayer.dll")
    if any("assembly-csharp.dll" in n for n in low):
        ev.append("Assembly-CSharp.dll")
    if any("_data/" in n for n in rel):
        ev.append("*_Data 数据目录")
    if "mono.dll" in imports or "mono.dll" in joined:
        ev.append("mono.dll 导入")
    if hints.get("unity") and not ev:
        ev.append("exe 内含 Unity 特征串")
    if ev:
        add("Unity (Mono)", 0.5 + 0.12 * len(ev), ev, supported=True)

    # 容器格式先按 magic 分类，不能只看 .pak 后缀：
    # PopCap(PvZ) 的 main.pak 与 Unreal 的 pak 是完全不同的东西
    pak_files = [n for n in raw if n.lower().endswith(".pak")]
    unreal_paks = [n for n in pak_files if is_unreal_pak(full(n))]
    popcap_paks = [n for n in pak_files if is_popcap_pak(full(n))]

    # PopCap / SexyFramework
    ev = []
    if popcap_paks:
        ev.append(f"{os.path.basename(popcap_paks[0])} 为 PopCap Pak 资源容器")
    if any(n.endswith("lawnstrings.txt") for n in rel):
        ev.append("properties/LawnStrings.txt")
    if any("/properties/" in n for n in rel):
        ev.append("properties/ 资源清单结构")
    if "plantsvszombies.exe" in joined:
        ev.append("PlantsVsZombies.exe")
    if popcap_paks or len(ev) >= 2:
        add("PopCap / SexyFramework", 0.94 if popcap_paks else 0.72, ev, supported=False)

    # Unreal：必须有独立证据，单凭 .pak 后缀不判
    ev = []
    if unreal_paks:
        ev.append("Unreal pak footer 签名")
    if any(n.endswith((".utoc", ".ucas")) for n in low):
        ev.append("IoStore 容器")
    if any("engine/binaries" in n for n in rel):
        ev.append("Engine/Binaries 结构")
    if hints.get("unreal"):
        ev.append("exe 内含 Unreal 特征串")
    if ev and (len(ev) >= 2 or unreal_paks):
        add("Unreal Engine", 0.55 + 0.12 * len(ev), ev, supported=False)

    # PyInstaller
    ev = []
    if any(n.startswith("pyz-") or n.endswith(".pyz") for n in low):
        ev.append(".pyz 归档")
    if hints.get("pyinstaller"):
        ev.append("exe 内含 PyInstaller / _MEIPASS 特征串")
    if ev:
        add("PyInstaller", 0.6 + 0.15 * len(ev), ev, supported=True)

    # RPG Maker：必须多信号交叉验证，不用 exe 短串或单个后缀猜版本
    rpg = detect_rpg_maker(root, names, exe)
    if rpg:
        add(rpg.label, rpg.confidence, rpg.evidence, supported=True)

    # GameMaker / Godot / Ren'Py
    if "data.win" in joined:
        add("GameMaker", 0.9, ["data.win"], supported=False)
    if any(n.endswith(".pck") for n in low) or hints.get("godot"):
        add("Godot", 0.8, [".pck 资源包" if any(n.endswith(".pck") for n in low) else "exe 内含 Godot 特征"], supported=False)
    if any(n.endswith(".rpyc") for n in low) or hints.get("renpy"):
        add("Ren'Py", 0.85, [".rpyc / Ren'Py 特征"], supported=False)
    if "mscoree.dll" in imports:
        add(".NET / MonoGame", 0.75, ["exe 导入 mscoree.dll"], supported=True)
    elif hints.get("dotnet"):
        add(".NET / MonoGame", 0.6, ["exe 内含 MonoGame / XNA 特征"], supported=True)

    if not results:
        add("未识别的本地引擎", 0.0,
            ["未发现已知引擎的导入表或特征串", f"共扫描 {len(names)} 个文件"],
            supported=False, manual=GENERIC_MANUAL)

    results.sort(key=lambda e: -e.confidence)
    return results


def inspect_containers(root: str, names: list[str]) -> dict[str, dict]:
    """对已识别的资源容器做只读清点，供报告页说明「里面有什么、能不能改」。"""
    out = {}
    for n in names:
        p = os.path.join(root, n.replace("/", os.sep))
        if not n.lower().endswith(".pak") or not os.path.isfile(p):
            continue
        if is_popcap_pak(p):
            info = inspect_popcap(p)
            info["human"] = describe_popcap(info)
            out[n] = info
    return out


def find_helper_tools(root: str, names: list[str]) -> list[str]:
    """找出游戏目录里自带的修改器 / 编辑器，报告里直接指给用户。"""
    out = []
    for n in names:
        if not n.lower().endswith((".exe", ".bat", ".cmd")):
            continue
        base = os.path.basename(n).lower()
        # 排除主程序与常见运行库安装器
        if any(k in base for k in HELPER_PATTERNS) or "修改" in base:
            out.append(n)
    return out[:8]


def build_why_not(report) -> str:
    """把「为什么这些数值改不了」写成人话。"""
    eng = report.primary_engine.name
    parts = []
    if report.container_info:
        for name, info in report.container_info.items():
            parts.append(f"{os.path.basename(name)}：" + info.get("human", ""))
    if eng == "PopCap / SexyFramework":
        parts.append("阳光、金币、冷却、伤害这类数值由 exe 的代码在运行时计算，"
                     "不存在于任何可编辑的配置文件里：HG 不修改 exe 文件，"
                     "但可以在「内存修改」页用数值扫描定位运行时数据并改值。")
    if getattr(report, "rpg", None):
        parts.append(f"已精确识别为 {report.rpg.label}（置信度 {report.rpg.confidence:.0%}）："
                     "到「RPG 编辑」页可直接改金币、角色等级、变量、开关和背包，"
                     "写入前自动备份并回读校验。" + (report.rpg.note or ""))
    if report.helper_tools:
        tools = "、".join(os.path.basename(x) for x in report.helper_tools[:3])
        parts.append(f"这个目录里自带 {tools}，改这类运行时数值它最省事；"
                     f"也可用 HG 的「内存修改」页做通用数值定位。不建议与其他工具同时写同一份存档。")
    if not parts:
        parts.append(report.primary_engine.manual_path)
    return "\n".join("· " + p for p in parts)


def discover_save_locations(root: str, exe: str, max_items: int = 24) -> list[str]:
    """在常见用户目录里找与游戏名相关的存档目录（只读探测，不递归深处）。"""
    base = os.path.basename(root.rstrip("\\/"))
    product = pe_product_name(exe)
    exe_name = os.path.splitext(os.path.basename(exe))[0] if exe else ""
    tokens = set()
    for t in (base, product, exe_name):
        t = re.sub(r"[^\w\u4e00-\u9fff ]", " ", t or "").strip().lower()
        for part in t.split():
            if len(part) >= 3 and part not in ("game", "the", "bin", "win64", "win32", "x64", "steam"):
                tokens.add(part)
    if not tokens:
        return []

    homes = []
    for var in ("LOCALAPPDATA", "APPDATA", "USERPROFILE"):
        v = os.environ.get(var)
        if v:
            homes.append(v)
    up = os.environ.get("USERPROFILE", "")
    if up:
        homes += [os.path.join(up, "Documents"),
                  os.path.join(up, "Saved Games"),
                  os.path.join(up, "AppData", "LocalLow")]
    # Steam 常见位置
    for sp in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", "")):
        if sp:
            homes.append(os.path.join(sp, "Steam", "userdata"))
    homes += [os.path.join(root, "Saves"), os.path.join(root, "save"),
              os.path.join(root, "UserData"), os.path.join(root, "userdata")]
    homes = list(dict.fromkeys(h for h in homes if h and os.path.isdir(h)))

    out: list[str] = []
    for home in homes:
        try:
            entries = os.listdir(home)
        except OSError:
            continue
        for name in entries:
            lname = name.lower()
            if not any(tok in lname for tok in tokens):
                continue
            p = os.path.join(home, name)
            if os.path.isdir(p):
                out.append(p)
            elif os.path.isfile(p):
                out.append(p)
            if len(out) >= max_items:
                return out
    return out
