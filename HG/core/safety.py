"""合规边界检查。

HG 只处理本地、个人的买断制单机游戏数据。这里主动识别 DRM、激活验证、
反作弊与联网校验组件：命中 DRM / 反作弊即拒绝自动处理，命中联网组件
则给出明确警告。宁可少覆盖，也不越界。
"""
from __future__ import annotations

import os

from .models import RiskItem

# 文件名 / DLL 名特征
FILE_SIGNATURES: list[tuple[str, str, bool, str]] = [
    ("Denuvo", "drm", True, "Denuvo 反篡改"),
    ("vmprotect", "drm", True, "VMProtect 加壳"),
    ("themida", "drm", True, "Themida / WinLicense 加壳"),
    ("securom", "drm", True, "SecuROM 激活验证"),
    ("secdrv", "drm", True, "SafeDisc 驱动"),
    ("easyanticheat", "anticheat", True, "Easy Anti-Cheat"),
    ("battleye", "anticheat", True, "BattlEye"),
    ("be_service", "anticheat", True, "BattlEye 服务"),
    ("vanguard", "anticheat", True, "RICOCHET / Vanguard 反作弊"),
    ("xigncode", "anticheat", True, "XIGNCODE 反作弊"),
    ("nprotect", "anticheat", True, "nProtect 反作弊"),
    ("eos_sdk", "online", False, "Epic Online Services 组件"),
    ("eossdk", "online", False, "Epic Online Services 组件"),
    ("steam_api", "online", False, "Steamworks 联网/成就接口"),
    ("steamworks", "online", False, "Steamworks 组件"),
    ("galaxy", "online", False, "GOG Galaxy 联网组件"),
    ("uplay", "online", False, "Ubisoft Connect 组件"),
    ("ubi_", "online", False, "Ubisoft 组件"),
    ("onlinefix", "online", False, "联网相关补丁"),
]

# exe 内特征串（大小写不敏感，同时查 ASCII 与 UTF-16LE）
STRING_SIGNATURES: list[tuple[bytes, str, bool, str]] = [
    (b"Denuvo", "drm", True, "检测到 Denuvo 反篡改特征串"),
    (b"VMProtect", "drm", True, "检测到 VMProtect 特征串"),
    (b"Themida", "drm", True, "检测到 Themida 特征串"),
    (b"Easy Anti-Cheat", "anticheat", True, "检测到 Easy Anti-Cheat 特征串"),
    (b"BattlEye", "anticheat", True, "检测到 BattlEye 特征串"),
    (b"Vanguard", "anticheat", True, "检测到内核级反作弊特征串"),
    (b"SteamAPI_Init", "online", False, "检测到 Steamworks 初始化"),
    (b"EOS_Initialize", "online", False, "检测到 Epic Online Services 初始化"),
]

MAX_EXE_SCAN = 48 * 1024 * 1024


def read_exe_bytes(path: str, limit: int = MAX_EXE_SCAN) -> bytes:
    try:
        with open(path, "rb") as f:
            return f.read(limit)
    except OSError:
        return b""


def check_risks(root: str, exe: str, file_names: list[str]) -> list[RiskItem]:
    found: dict[str, RiskItem] = {}

    lowered = [os.path.basename(p).lower() for p in file_names]
    for name in lowered:
        for sig, kind, blocking, label in FILE_SIGNATURES:
            if sig in name:
                key = f"{kind}:{sig}"
                if key not in found:
                    found[key] = RiskItem(label, kind, name, blocking)
                break

    blob = read_exe_bytes(exe) if exe else b""
    if blob:
        low = blob.lower()
        for sig, kind, blocking, label in STRING_SIGNATURES:
            needle = sig.lower()
            if needle in low or needle.decode("ascii", "ignore").encode("utf-16-le").lower() in low:
                key = f"{kind}:{sig.decode()}"
                if key not in found:
                    found[key] = RiskItem(label, kind, f"{os.path.basename(exe)} 内含 {sig.decode()}", blocking)

    return sorted(found.values(), key=lambda r: (not r.blocking, r.kind, r.name))


DISCLAIMER = """HG 仅供学习与技术交流使用。

1. 本工具仅面向你已合法购买、可离线运行的买断制单机游戏的「本地」数据文件
   与本地进程内存，用于跳过重复性操作，不得用于联网、多人、竞技或商业场景。
   2. 不提供也不得用于绕过 DRM、激活验证、联网校验、反作弊系统；不修改 exe。
   除用户主动开启的版本检测（仅访问 GitHub Release）外，不与第三方服务端交互。
   速度调节会在目标进程内临时放置本地代码桩并在关闭时还原，
   仅用于调试你自有的离线单机游戏；检测到受保护组件时 HG 会主动拒绝处理。
3. 修改前请自行备份。作者不对存档损坏、数据丢失、游戏无法启动或由此产生的
   任何后果负责，亦不保证游戏厂商的服务条款允许此类修改。
4. 请在充分了解并接受上述风险后使用。继续使用即表示你已阅读并同意本声明。"""

BLOCK_MESSAGE = (
    "检测到 DRM / 反作弊相关组件。\n\n"
    "HG 的边界是「仅本地、个人使用，不碰 DRM、激活验证、联网校验、反作弊」，"
    "因此不会对该目录做任何读取或改写。\n\n"
    "如果这是你已买断的单机游戏但仍带此类组件，请改用游戏内置的难度选项、"
    "官方控制台或厂商提供的修改支持。"
)
