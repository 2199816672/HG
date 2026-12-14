"""本地进程内存数值扫描与写入。

按通用内存扫描流程实现：进程分类列表、按当前值/未知初值扫描、
多变体一起扫描（所有类型）、可写/可执行/写时拷贝与对齐过滤、再次扫描收敛、写入与锁定。
另外处理两类常见落差：游戏把数值做变换后存储（例如显示 100、内存里存 200），
以及数值写入后被游戏逻辑覆盖回原值（多副本 / 只读页 / 高频刷新）。
不注入代码、不修改 exe、不改指针链、不联网、不碰反作弊组件。

合规边界与文件修改一致：仅本地、个人、买断制单机；
进程若加载 DRM / 反作弊模块即主动拒绝附加。
"""
from __future__ import annotations

import ctypes
import os
import struct
import sys
from collections import defaultdict
from ctypes import wintypes
from dataclasses import dataclass
from typing import Callable

IS_WINDOWS = sys.platform == "win32"

# (显示名, struct 格式, 字节数)
VALUE_TYPES: dict[str, tuple[str, str, int]] = {
    "int32": ("4 字节整数（金币 / 阳光 / 生命）", "i", 4),
    "uint32": ("4 字节无符号整数", "I", 4),
    "int64": ("8 字节整数", "q", 8),
    "uint64": ("8 字节无符号整数（64 位指针）", "Q", 8),
    "float": ("单精度小数", "f", 4),
    "double": ("双精度小数", "d", 8),
    "int16": ("2 字节整数", "h", 2),
    "uint16": ("2 字节无符号整数", "H", 2),
    "byte": ("1 字节整数（0-255 常见）", "b", 1),
    "ubyte": ("1 字节无符号整数", "B", 1),
    "all": ("所有类型（整数 + 小数一起扫描）", "", 0),
}

# 「所有类型」实际扫描的变体。有符号 / 无符号同宽时字节相同，eq 扫描只取一个代表，
# 顺序按游戏里最常见的类型优先，命中后不会被后续类型覆盖。
ALL_TYPES: tuple[str, ...] = ("int32", "uint32", "int64", "float", "double", "int16", "byte")

# (显示名, 操作 key, 是否再次扫描专有)
SCAN_OPS: tuple[tuple[str, str, bool], ...] = (
    ("精确数值", "eq", False),
    ("大于", "gt", False),
    ("小于", "lt", False),
    ("介于两者之间", "between", False),
    ("未知初始值", "unknown", False),
    ("增加了（比上次）", "gt_prev", True),
    ("减少了（比上次）", "lt_prev", True),
    ("值发生变化", "changed", True),
    ("值没有变化", "unchanged", True),
)


# --------------------------------------------------------------------------
# 数值变换：不少游戏不会按显示值原样存，例如显示 100、内存里是 200（×2），
# 或显示 100、内存里是 99（显示时 +1）。这里把「显示值 ↔ 内存值」的换算集中起来。
# encode: 用户看到的数值 → 内存里实际存的数值；decode 反之。
# 变换只用于精确数值扫描与写入；大于/小于这类比较仍按内存原值处理。
# --------------------------------------------------------------------------
def _same(v, _typ):
    return v


def _scale(k: float):
    def enc(v, _typ):
        return v * k

    def dec(v, _typ):
        out = v / k
        return int(out) if float(out).is_integer() else out

    return enc, dec


def _shift(offset: int):
    def enc(v, _typ):
        return int(v) + offset

    def dec(v, _typ):
        return int(v) - offset

    return enc, dec


def _xor(k: int):
    def apply(v, _typ):
        return int(v) ^ k

    return apply, apply


def _invert(v, _typ):
    return ~int(v)


def _negative(v, _typ):
    return -v


def _swap16(v, _typ):
    n = int(v) & 0xFFFF
    return ((n & 0xFF) << 8) | (n >> 8)


def _swap32(v, _typ):
    n = int(v) & 0xFFFFFFFF
    return ((n & 0x000000FF) << 24) | ((n & 0x0000FF00) << 8) | \
           ((n & 0x00FF0000) >> 8) | ((n & 0xFF000000) >> 24)


# 用户可在界面里改这两个键，scan/write 前由 set_custom_keys() 写入。
# 很多老游戏把金币做「异或固定值」或「加固定偏移」的简单混淆，固定值随游戏而变。
CUSTOM_XOR_KEY = 0x5A
CUSTOM_ADD_KEY = 100


def _custom_xor(v, _typ):
    return int(v) ^ CUSTOM_XOR_KEY


def _custom_shift(v, _typ):
    return int(v) + CUSTOM_ADD_KEY


def _bcd_encode(v, _typ):
    n = int(v)
    if n < 0:
        raise ValueError("BCD 编码只支持非负整数")
    digits = str(n)
    if any(ch not in "0123456789" for ch in digits):
        raise ValueError("不是十进制整数")
    return int(digits, 16)


def _bcd_decode(v, _typ):
    text = f"{int(v):X}"
    if any(ch not in "0123456789" for ch in text):
        raise ValueError("内存值不是合法 BCD 编码")
    return int(text)


def set_custom_keys(xor_key=None, add_key=None) -> tuple[int, int]:
    """更新自定义变换键；返回当前 (xor, add)，非法值保持原样。"""
    global CUSTOM_XOR_KEY, CUSTOM_ADD_KEY
    if xor_key is not None:
        key = int(xor_key)
        if 0 <= key <= 0xFFFFFFFFFFFFFFFF:
            CUSTOM_XOR_KEY = key
    if add_key is not None:
        key = int(add_key)
        if -(1 << 63) <= key <= (1 << 63) - 1:
            CUSTOM_ADD_KEY = key
    return CUSTOM_XOR_KEY, CUSTOM_ADD_KEY


@dataclass(frozen=True)
class ValueTransform:
    key: str
    label: str
    encode: Callable
    decode: Callable
    auto: bool = False           # 是否加入「自动尝试常见处理」
    integer_only: bool = False   # 位运算只对整数类型有意义


def _tr(key, label, encode, decode, auto=False, integer_only=False):
    return ValueTransform(key, label, encode, decode, auto, integer_only)


_mul2_e, _mul2_d = _scale(2)
_mul4_e, _mul4_d = _scale(4)
_mul8_e, _mul8_d = _scale(8)
_mul10_e, _mul10_d = _scale(10)
_mul100_e, _mul100_d = _scale(100)
_div2_e, _div2_d = _scale(0.5)
_div10_e, _div10_d = _scale(0.1)
_div100_e, _div100_d = _scale(0.01)
_add1_e, _add1_d = _shift(1)
_add100_e, _add100_d = _shift(100)
_sub1_e, _sub1_d = _shift(-1)
_sub100_e, _sub100_d = _shift(-100)
_xor1_e, _xor1_d = _xor(1)
_xor2_e, _xor2_d = _xor(2)
_xor7_e, _xor7_d = _xor(7)
_xor7f_e, _xor7f_d = _xor(0x7F)
_xorff_e, _xorff_d = _xor(0xFF)

_mul3_e, _mul3_d = _scale(3)
_mul5_e, _mul5_d = _scale(5)
_mul16_e, _mul16_d = _scale(16)
_mul20_e, _mul20_d = _scale(20)
_mul50_e, _mul50_d = _scale(50)
_mul1000_e, _mul1000_d = _scale(1000)
_div3_e, _div3_d = _scale(1 / 3)
_div4_e, _div4_d = _scale(0.25)
_div5_e, _div5_d = _scale(0.2)
_div16_e, _div16_d = _scale(1 / 16)
_div20_e, _div20_d = _scale(0.05)
_div50_e, _div50_d = _scale(0.02)
_div1000_e, _div1000_d = _scale(0.001)
_add10_e, _add10_d = _shift(10)

TRANSFORMS: dict[str, ValueTransform] = {t.key: t for t in (
    _tr("raw", "原始数值（内存里就是显示值）", _same, _same, auto=True),
    _tr("mul2", "×2 存储（显示 100、内存 200）", _mul2_e, _mul2_d, auto=True),
    _tr("mul4", "×4 存储", _mul4_e, _mul4_d, auto=True),
    _tr("mul10", "×10 存储（常见定点小数）", _mul10_e, _mul10_d, auto=True),
    _tr("div2", "÷2 存储（显示是内存的两倍）", _div2_e, _div2_d, auto=True),
    _tr("div10", "÷10 存储（显示是内存的 10 倍）", _div10_e, _div10_d, auto=True),
    _tr("div100", "÷100 存储（显示是内存的 100 倍）", _div100_e, _div100_d),
    _tr("add1", "+1 存储（显示比内存少 1）", _add1_e, _add1_d, auto=True),
    _tr("add100", "+100 存储", _add100_e, _add100_d, auto=True),
    _tr("sub1", "-1 存储（显示比内存多 1）", _sub1_e, _sub1_d),
    _tr("sub100", "-100 存储", _sub100_e, _sub100_d),
    _tr("mul8", "×8 存储", _mul8_e, _mul8_d),
    _tr("mul100", "×100 存储（两位小数）", _mul100_e, _mul100_d),
    _tr("mul3", "×3 存储", _mul3_e, _mul3_d),
    _tr("mul5", "×5 存储", _mul5_e, _mul5_d),
    _tr("mul16", "×16 存储", _mul16_e, _mul16_d),
    _tr("mul20", "×20 存储", _mul20_e, _mul20_d),
    _tr("mul50", "×50 存储", _mul50_e, _mul50_d),
    _tr("mul1000", "×1000 存储（三位小数）", _mul1000_e, _mul1000_d),
    _tr("div3", "÷3 存储", _div3_e, _div3_d),
    _tr("div4", "÷4 存储", _div4_e, _div4_d),
    _tr("div5", "÷5 存储", _div5_e, _div5_d),
    _tr("div16", "÷16 存储", _div16_e, _div16_d),
    _tr("div20", "÷20 存储", _div20_e, _div20_d),
    _tr("div50", "÷50 存储", _div50_e, _div50_d),
    _tr("div1000", "÷1000 存储", _div1000_e, _div1000_d),
    _tr("add10", "+10 存储", _add10_e, _add10_d),
    _tr("custom_add", "自定义偏移 +K（K 在下方填写）", _custom_shift, _custom_shift),
    _tr("xor1", "异或 1 存储", _xor1_e, _xor1_d, auto=True, integer_only=True),
    _tr("xor2", "异或 2 存储", _xor2_e, _xor2_d, integer_only=True),
    _tr("xor7", "异或 7 存储", _xor7_e, _xor7_d, integer_only=True),
    _tr("xor7f", "异或 0x7F 存储", _xor7f_e, _xor7f_d, integer_only=True),
    _tr("xorff", "异或 0xFF 存储", _xorff_e, _xorff_d, auto=True, integer_only=True),
    _tr("xor_custom", "自定义异或 XOR K（K 在下方填写）",
        _custom_xor, _custom_xor, integer_only=True),
    _tr("invert", "按位取反存储", _invert, _invert, integer_only=True),
    _tr("neg", "取负数存储", _negative, _negative),
    _tr("bcd", "BCD 十进制编码（如 123 存为 0x123）",
        _bcd_encode, _bcd_decode, integer_only=True),
    _tr("swap16", "16 位高低字节交换", _swap16, _swap16, integer_only=True),
    _tr("swap32", "32 位字节序交换", _swap32, _swap32, integer_only=True),
)}
AUTO_TRANSFORMS: tuple[str, ...] = tuple(k for k, t in TRANSFORMS.items() if t.auto)
# 「自动尝试 + 所有类型」时只跑最常见的四种类型，避免几十轮全盘扫描拖太久。
AUTO_TYPES: tuple[str, ...] = ("int32", "uint32", "float", "int64")

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_VM_READ = 0x0010
PROCESS_VM_WRITE = 0x0020
PROCESS_VM_OPERATION = 0x0008
MEM_COMMIT = 0x1000
PAGE_NOACCESS = 0x01
PAGE_READONLY = 0x02
PAGE_READWRITE = 0x04
PAGE_GUARD = 0x100
READABLE_PROTECT = {0x02, 0x04, 0x08, 0x20, 0x40, 0x80}
WRITABLE_PROTECT = {0x04, 0x08, 0x40, 0x80}
EXECUTABLE_PROTECT = {0x10, 0x20, 0x40, 0x80}
COW_PROTECT = {0x08, 0x80}
TH32CS_SNAPPROCESS = 0x00000002
TH32CS_SNAPTHREAD = 0x00000004
THREAD_SUSPEND_RESUME = 0x0002
INVALID_HANDLE = ctypes.c_void_p(-1).value
STILL_ACTIVE = 259
WM_GETICON = 0x007F
ICON_SMALL = 0
ICON_SMALL2 = 2
ICON_BIG = 1
SMTO_ABORTIFHUNG = 0x0002

CHUNK = 4 * 1024 * 1024
MAX_REGION = 512 * 1024 * 1024
MAX_SCAN_BYTES = 2 * 1024 * 1024 * 1024
MAX_RESULTS = 300_000

if IS_WINDOWS:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    try:
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
    except OSError:
        psapi = None

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260),
        ]

    class MEMORY_BASIC_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
            ("AllocationProtect", wintypes.DWORD), ("RegionSize", ctypes.c_size_t),
            ("State", wintypes.DWORD), ("Protect", wintypes.DWORD),
            ("Type", wintypes.DWORD),
        ]

    class RECT(ctypes.Structure):
        _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                    ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

    class THREADENTRY32(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ThreadID", wintypes.DWORD),
                    ("th32OwnerProcessID", wintypes.DWORD),
                    ("tpBasePri", wintypes.LONG), ("tpDeltaPri", wintypes.LONG),
                    ("dwFlags", wintypes.DWORD)]

    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32FirstW.restype = wintypes.BOOL
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32NextW.restype = wintypes.BOOL
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                               wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    k32.VirtualQueryEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p,
                                   ctypes.POINTER(MEMORY_BASIC_INFORMATION), ctypes.c_size_t]
    k32.VirtualQueryEx.restype = ctypes.c_size_t
    k32.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    k32.ReadProcessMemory.restype = wintypes.BOOL
    k32.WriteProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    k32.WriteProcessMemory.restype = wintypes.BOOL
    k32.VirtualProtectEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t,
                                     wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    k32.VirtualProtectEx.restype = wintypes.BOOL
    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.GetExitCodeProcess.restype = wintypes.BOOL
    k32.IsWow64Process.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
    k32.IsWow64Process.restype = wintypes.BOOL
    k32.Thread32First.argtypes = [wintypes.HANDLE, ctypes.POINTER(THREADENTRY32)]
    k32.Thread32First.restype = wintypes.BOOL
    k32.Thread32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(THREADENTRY32)]
    k32.Thread32Next.restype = wintypes.BOOL
    k32.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenThread.restype = wintypes.HANDLE
    k32.SuspendThread.argtypes = [wintypes.HANDLE]
    k32.SuspendThread.restype = wintypes.DWORD
    k32.ResumeThread.argtypes = [wintypes.HANDLE]
    k32.ResumeThread.restype = wintypes.DWORD

    user32.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                           wintypes.LPARAM, wintypes.UINT, wintypes.UINT,
                                           ctypes.POINTER(ctypes.c_ssize_t)]
    user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t

    if psapi:
        try:
            psapi.EnumProcessModulesEx.argtypes = [wintypes.HANDLE,
                                                   ctypes.POINTER(wintypes.HMODULE),
                                                   wintypes.DWORD,
                                                   ctypes.POINTER(wintypes.DWORD),
                                                   wintypes.DWORD]
            psapi.EnumProcessModulesEx.restype = wintypes.BOOL
        except AttributeError:
            psapi = None
        if psapi:
            psapi.GetModuleFileNameExW.argtypes = [wintypes.HANDLE, wintypes.HMODULE,
                                                   wintypes.LPWSTR, wintypes.DWORD]
            psapi.GetModuleFileNameExW.restype = wintypes.DWORD
else:
    k32 = None
    user32 = None
    psapi = None
    PROCESSENTRY32W = None
    MEMORY_BASIC_INFORMATION = None
    RECT = None
    THREADENTRY32 = None


@dataclass
class ProcessInfo:
    pid: int
    name: str
    path: str = ""
    title: str = ""
    hwnd: int = 0
    window_count: int = 1


@dataclass
class WindowInfo:
    hwnd: int
    pid: int
    title: str
    class_name: str = ""
    path: str = ""


@dataclass
class ScanOptions:
    """内存扫描过滤条件。"""
    writable: bool = True
    executable: bool = False
    copy_on_write: bool = False
    alignment: int = 4
    start: int = 0
    end: int = 0
    pause_game: bool = False

    def flags(self) -> set[int]:
        out: set[int] = set()
        if self.writable:
            out |= WRITABLE_PROTECT
        if self.executable:
            out |= EXECUTABLE_PROTECT
        if self.copy_on_write:
            out |= COW_PROTECT
        return out & READABLE_PROTECT or set(READABLE_PROTECT)


class MemoryError_(Exception):
    """内存操作失败（带可展示给用户的中文原因）。"""


def supported() -> bool:
    return IS_WINDOWS


def _handle_error(prefix: str) -> MemoryError_:
    code = ctypes.get_last_error()
    return MemoryError_(f"{prefix}（Windows 错误 {code}，可能是权限不足或进程已退出）")


# 进程列表默认降噪：这些是明显的系统组件 / 后台服务 / 日常软件，几乎不可能是单机游戏本体。
# 仅影响「显示」，不影响手动输入 PID；经验不足时可到设置里打开「显示全部程序」。
_NON_GAME_NAMES: frozenset[str] = frozenset({
    # Windows 系统进程
    "system", "registry", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe",
    "services.exe", "lsass.exe", "lsaiso.exe", "svchost.exe", "dwm.exe",
    "fontdrvhost.exe", "audiodg.exe", "conhost.exe", "sihost.exe", "ctfmon.exe",
    "taskhostw.exe", "taskhost.exe", "runtimebroker.exe", "searchhost.exe",
    "searchindexer.exe", "searchapp.exe", "searchfilterhost.exe", "startmenuexperiencehost.exe",
    "shellexperiencehost.exe", "applicationframehost.exe", "textinputhost.exe",
    "lockapp.exe", "logonui.exe", "consent.exe", "spoolsv.exe", "msmpeng.exe",
    "securityhealthservice.exe", "smartscreen.exe", "officeclicktorun.exe",
    "compattelemetry.exe", "schedsqm.exe", "wudfhost.exe", "wlanext.exe",
    "unsecapp.exe", "wmiprvse.exe", "dllhost.exe", "rundll32.exe", "verclsid.exe",
    "wscript.exe", "cscript.exe", "powershell.exe", "pwsh.exe", "cmd.exe",
    "windowsterminal.exe", "openconsole.exe", "git.exe", "bash.exe", "sh.exe",
    "explorer.exe", "taskmgr.exe", "notepad.exe", "regedit.exe", "mmc.exe",
    # 常见浏览器 / 通讯 / 开发工具
    "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "brave.exe",
    "iexplore.exe", "chromium.exe", "360chrome.exe", "qqbrowser.exe",
    "sogouexplorer.exe", "wechat.exe", "weixin.exe", "qq.exe", "wxwork.exe",
    "dingtalk.exe", "feishu.exe", "lark.exe", "telegram.exe", "discord.exe",
    "slack.exe", "skype.exe", "teams.exe", "outlook.exe", "thunderbird.exe",
    "code.exe", "devenv.exe", "pycharm64.exe", "idea64.exe", "eclipse.exe",
    "notepad++.exe", "sublime_text.exe", "atom.exe", "cursor.exe", "python.exe",
    "pythonw.exe", "node.exe", "wps.exe", "et.exe", "wpp.exe", "winword.exe",
    "excel.exe", "powerpnt.exe", "acrobat.exe", "acrord32.exe", "vlc.exe",
    "potplayer.exe", "qqmusic.exe", "neteasecloudmusic.exe", "studio.exe",
    "obs64.exe", "photoshop.exe", "illustrator.exe",
})


def looks_like_non_game(name: str, path: str = "", title: str = "") -> bool:
    """判断一个进程是否「明显不是游戏」。只用于列表默认隐藏，不影响手动选择。

    游戏本体可能在系统目录外却叫常见名字（例如某些启动器），因此这里只做保守过滤：
    命中已知名单，或路径位于 Windows 系统目录，才隐藏。
    """
    n = (name or "").strip().lower()
    if n in _NON_GAME_NAMES:
        return True
    p = (path or "").replace("/", "\\").lower()
    if p:
        # C:\Windows\... 与 C:\ProgramData\... 下的基本都是系统/服务组件
        if "\\windows\\" in p or p.startswith("c:\\windows"):
            return True
    return False


def list_processes(limit: int = 800) -> list[ProcessInfo]:
    """列出本机进程（不附加、不读取其内存）。"""
    if not IS_WINDOWS:
        return []
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE:
        return []
    out: list[ProcessInfo] = []
    ent = PROCESSENTRY32W()
    ent.dwSize = ctypes.sizeof(ent)
    try:
        ok = k32.Process32FirstW(snap, ctypes.byref(ent))
        while ok and len(out) < limit:
            pid = int(ent.th32ProcessID)
            if pid > 4:
                path = ""
                h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
                if h:
                    try:
                        buf = ctypes.create_unicode_buffer(1024)
                        sz = wintypes.DWORD(1024)
                        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz)):
                            path = buf.value
                    finally:
                        k32.CloseHandle(h)
                out.append(ProcessInfo(pid, ent.szExeFile, path))
            ok = k32.Process32NextW(snap, ctypes.byref(ent))
    finally:
        k32.CloseHandle(snap)
    out.sort(key=lambda p: p.name.lower())
    return out


_SKIP_WINDOW_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
                        "Windows.UI.Core.CoreWindow", "ApplicationFrameTitleBarWindow"}


def list_windows(include_invisible: bool = False,
                 path_map: dict[int, str] | None = None) -> list[WindowInfo]:
    """枚举顶层窗口；用于「视窗」/「应用程序」列表。"""
    if not IS_WINDOWS:
        return []
    out: list[WindowInfo] = []
    cb_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        try:
            if not include_invisible and not user32.IsWindowVisible(hwnd):
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value.strip()
            if not title:
                return True
            cls_buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls_buf, 256)
            cls = cls_buf.value
            if cls in _SKIP_WINDOW_CLASSES:
                return True
            rect = RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return True
            if rect.right - rect.left <= 0 or rect.bottom - rect.top <= 0:
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value <= 4:
                return True
            out.append(WindowInfo(int(hwnd), int(pid.value), title, cls,
                                  (path_map or {}).get(pid.value, "")))
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(cb_type(cb), 0)
    except Exception:
        return out
    out.sort(key=lambda w: w.title.lower())
    return out


def list_applications() -> list[ProcessInfo]:
    """按进程分组顶层窗口，带窗口标题与数量。"""
    procs = {p.pid: p for p in list_processes()}
    wins = list_windows(include_invisible=False, path_map={pid: p.path for pid, p in procs.items()})
    groups: dict[int, list[WindowInfo]] = defaultdict(list)
    for w in wins:
        groups[w.pid].append(w)
    out: list[ProcessInfo] = []
    for pid, ws in groups.items():
        p = procs.get(pid)
        if not p:
            continue
        main = max(ws, key=lambda w: len(w.title))
        out.append(ProcessInfo(pid, p.name, p.path, main.title, main.hwnd, len(ws)))
    # 有窗口的优先，再按名称，便于浏览
    out.sort(key=lambda p: (0 if p.name.lower() == os.path.basename(p.path or "").lower() else 1,
                            p.name.lower()))
    return out


def icon_handle(hwnd: int) -> int:
    """从窗口取小图标 HICON；0 表示取不到（调用方负责回退到 exe 图标）。"""
    if not IS_WINDOWS or not hwnd:
        return 0
    for which in (ICON_SMALL2, ICON_SMALL, ICON_BIG):
        res = ctypes.c_ssize_t(0)
        try:
            ok = user32.SendMessageTimeoutW(wintypes.HWND(hwnd), WM_GETICON,
                                            wintypes.WPARAM(which), 0, SMTO_ABORTIFHUNG,
                                            120, ctypes.byref(res))
        except Exception:
            return 0
        if ok and res.value:
            return int(res.value)
    return 0


def suspend_process(pid: int) -> list[int]:
    """临时挂起目标进程的线程，返回成功挂起的线程 ID，供 resume_process 还原。"""
    if not IS_WINDOWS:
        return []
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0)
    if not snap or snap == INVALID_HANDLE:
        return []
    suspended: list[int] = []
    ent = THREADENTRY32()
    ent.dwSize = ctypes.sizeof(ent)
    try:
        ok = k32.Thread32First(snap, ctypes.byref(ent))
        while ok:
            tid = int(ent.th32ThreadID)
            if int(ent.th32OwnerProcessID) == pid and tid:
                h = k32.OpenThread(THREAD_SUSPEND_RESUME, False, tid)
                if h:
                    try:
                        if k32.SuspendThread(h) != 0xFFFFFFFF:
                            suspended.append(tid)
                    finally:
                        k32.CloseHandle(h)
            ok = k32.Thread32Next(snap, ctypes.byref(ent))
    finally:
        k32.CloseHandle(snap)
    return suspended


def resume_process(tids: list[int]):
    """还原 suspend_process 挂起的线程。"""
    if not IS_WINDOWS:
        return
    for tid in reversed(tids or []):
        h = k32.OpenThread(THREAD_SUSPEND_RESUME, False, tid)
        if h:
            try:
                k32.ResumeThread(h)
            finally:
                k32.CloseHandle(h)


def module_names(pid: int) -> list[str]:
    if not IS_WINDOWS or not psapi:
        return []
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return []
    try:
        arr = (wintypes.HMODULE * 1024)()
        need = wintypes.DWORD(0)
        if not psapi.EnumProcessModulesEx(h, arr, ctypes.sizeof(arr),
                                          ctypes.byref(need), 0x03):
            return []
        n = min(int(need.value) // ctypes.sizeof(wintypes.HMODULE), 1024)
        names: list[str] = []
        for i in range(n):
            buf = ctypes.create_unicode_buffer(1024)
            if psapi.GetModuleFileNameExW(h, arr[i], buf, 1024):
                names.append(os.path.basename(buf.value).lower())
        return names
    finally:
        k32.CloseHandle(h)


def check_process(pid: int, name: str) -> tuple[bool, list[str], list[str]]:
    """返回 (是否允许附加, 阻断原因, 警告)。命中 DRM/反作弊即拒绝。"""
    from .safety import FILE_SIGNATURES
    blocks: list[str] = []
    warns: list[str] = []
    hay = [name.lower()] + module_names(pid)
    for sig, kind, blocking, caption in FILE_SIGNATURES:
        if any(sig in x for x in hay):
            (blocks if blocking else warns).append(caption)
    if not IS_WINDOWS:
        blocks.append("内存扫描仅在 Windows 上可用")
    return (not blocks), list(dict.fromkeys(blocks)), list(dict.fromkeys(warns))


def parse_value(text: str, typ: str):
    fmt = VALUE_TYPES[typ][1]
    s = (text or "").strip().replace(",", "")
    if not s:
        raise ValueError("请输入要搜索的数值")
    if fmt in ("i", "I", "q", "h", "H", "b", "B"):
        value = int(s, 0) if s.lower().startswith(("0x", "-0x")) else int(float(s))
    else:
        value = float(s)
    try:
        struct.pack("<" + fmt, value)
    except (struct.error, OverflowError) as e:
        raise ValueError(f"数值超出「{VALUE_TYPES[typ][0]}」的可表示范围") from e
    return value


def try_parse(text: str, typ: str):
    try:
        return parse_value(text, typ)
    except (ValueError, TypeError, OverflowError):
        return None


def pack_value(value, typ: str) -> bytes:
    return struct.pack("<" + VALUE_TYPES[typ][1], value)


def unpack_value(data: bytes, typ: str):
    try:
        return struct.unpack("<" + VALUE_TYPES[typ][1], data)[0]
    except (struct.error, TypeError):
        return None


def format_value(value, typ: str) -> str:
    if value is None:
        return "读取失败"
    if VALUE_TYPES.get(typ, ("", "", 0))[1] in ("f", "d"):
        return f"{value:g}"
    return str(value)


def transform_target(value, typ: str, key: str):
    """显示值 → 内存值。返回 None 表示该变换对此类型不适用或会溢出。"""
    tr = TRANSFORMS.get(key) or TRANSFORMS["raw"]
    if tr.integer_only and VALUE_TYPES.get(typ, ("", "", 0))[1] in ("f", "d"):
        return None
    try:
        stored = tr.encode(value, typ)
        fmt = VALUE_TYPES[typ][1]
        if fmt in ("i", "I", "q", "h", "H", "b", "B") and \
                isinstance(stored, float) and stored.is_integer():
            stored = int(stored)   # ÷2 之类换算在整数类型上要变回整数才能 pack
        struct.pack("<" + fmt, stored)
        return stored
    except (struct.error, ValueError, TypeError, OverflowError, ZeroDivisionError):
        return None


def transform_display(stored, typ: str, key: str):
    """内存值 → 显示值。失败时原样返回，至少不会让界面读出空白。"""
    if stored is None:
        return None
    tr = TRANSFORMS.get(key) or TRANSFORMS["raw"]
    try:
        return tr.decode(stored, typ)
    except (ValueError, TypeError, OverflowError, ZeroDivisionError):
        return stored


class MemorySession:
    """一个已附加的进程。所有操作都在此实例内进行，关闭时释放句柄。"""

    def __init__(self, pid: int, name: str = ""):
        if not IS_WINDOWS:
            raise MemoryError_("内存扫描仅在 Windows 上可用")
        self.pid = pid
        self.name = name
        self.handle = k32.OpenProcess(
            PROCESS_QUERY_INFORMATION | PROCESS_VM_READ | PROCESS_VM_WRITE |
            PROCESS_VM_OPERATION, False, pid)
        if not self.handle:
            raise _handle_error("无法打开进程，请以管理员身份运行 HG 再试")

    def close(self):
        if getattr(self, "handle", None):
            k32.CloseHandle(self.handle)
            self.handle = None

    def alive(self) -> bool:
        if not getattr(self, "handle", None):
            return False
        code = wintypes.DWORD(0)
        return bool(k32.GetExitCodeProcess(self.handle, ctypes.byref(code))) and \
            code.value == STILL_ACTIVE

    def pointer_size(self) -> int:
        """目标进程的指针宽度：32 位进程返回 4，64 位返回 8。"""
        wow = wintypes.BOOL()
        if k32.IsWow64Process(self.handle, ctypes.byref(wow)):
            return 4 if wow.value else 8
        return 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 4

    def regions(self, options: ScanOptions | None = None) -> list[tuple[int, int]]:
        """可读且已提交的内存区域（排除 guard / noaccess / 超大块），按选项过滤。"""
        opts = options or ScanOptions()
        flags = opts.flags()
        lo, hi = opts.start, opts.end
        out: list[tuple[int, int]] = []
        mbi = MEMORY_BASIC_INFORMATION()
        addr = 0
        ceiling = 0x7FFFFFFFFFFF if ctypes.sizeof(ctypes.c_void_p) == 8 else 0x7FFFFFFF
        total = 0
        while addr < ceiling:
            r = k32.VirtualQueryEx(self.handle, ctypes.c_void_p(addr),
                                   ctypes.byref(mbi), ctypes.sizeof(mbi))
            if not r:
                break
            base = int(mbi.BaseAddress or 0)
            size = int(mbi.RegionSize or 0)
            if size <= 0:
                break
            protect = int(mbi.Protect) & 0xFF
            if (mbi.State == MEM_COMMIT and not (mbi.Protect & PAGE_GUARD)
                    and not (mbi.Protect & PAGE_NOACCESS)
                    and protect in flags and size <= MAX_REGION):
                start, end = base, base + size
                if hi:
                    if lo:
                        start, end = max(start, lo), min(end, hi)
                    else:
                        end = min(end, hi)
                elif lo:
                    start = max(start, lo)
                if end > start:
                    out.append((start, end - start))
                    total += end - start
                    if total >= MAX_SCAN_BYTES:
                        break
            addr = base + size
        return out

    def read(self, addr: int, size: int) -> bytes:
        if not self.handle or size <= 0:
            return b""
        buf = (ctypes.c_char * size)()
        got = ctypes.c_size_t(0)
        ok = k32.ReadProcessMemory(self.handle, ctypes.c_void_p(addr), buf,
                                   size, ctypes.byref(got))
        if not ok:
            return b""
        return buf.raw[:got.value]

    def protect_of(self, addr: int) -> int:
        """该地址所在内存页的保护属性；0 表示查询失败。"""
        if not self.handle:
            return 0
        mbi = MEMORY_BASIC_INFORMATION()
        r = k32.VirtualQueryEx(self.handle, ctypes.c_void_p(addr),
                               ctypes.byref(mbi), ctypes.sizeof(mbi))
        return int(mbi.Protect) & 0xFF if r else 0

    def write_ex(self, addr: int, data: bytes) -> tuple[bool, str]:
        """写入原始字节，失败时尝试临时解除页面写保护，并返回中文诊断。"""
        if not self.handle or not data:
            return False, "进程未附加或写入数据为空"
        src = ctypes.create_string_buffer(data)
        sent = ctypes.c_size_t(0)
        if k32.WriteProcessMemory(self.handle, ctypes.c_void_p(addr), src,
                                  len(data), ctypes.byref(sent)):
            if sent.value == len(data):
                return True, "写入成功"
            return False, f"只写入了 {sent.value}/{len(data)} 字节" \
                          f"（Windows 错误 {ctypes.get_last_error()}）"
        code = ctypes.get_last_error()

        # 只读 / 可执行只读页并不代表不能写：临时改成 READWRITE，写完立刻还原。
        protect = self.protect_of(addr)
        if protect:
            page = addr & ~0xFFF
            span = (addr - page) + len(data)
            old = wintypes.DWORD(0)
            if k32.VirtualProtectEx(self.handle, ctypes.c_void_p(page), span,
                                    PAGE_READWRITE, ctypes.byref(old)):
                sent = ctypes.c_size_t(0)
                ok = k32.WriteProcessMemory(self.handle, ctypes.c_void_p(addr), src,
                                            len(data), ctypes.byref(sent))
                code2 = ctypes.get_last_error()
                k32.VirtualProtectEx(self.handle, ctypes.c_void_p(page), span,
                                     old.value, ctypes.byref(wintypes.DWORD(0)))
                if ok and sent.value == len(data):
                    return True, "该页原本只读，已临时解除写保护后写入成功"
                return False, f"已临时解除写保护仍写入失败（Windows 错误 {code2}）"

        hint = {5: "访问被拒绝，可能需要管理员权限或该地址受系统保护",
                6: "进程句柄已失效",
                87: "地址参数无效",
                299: "只写入了部分字节"}.get(code, "可能是权限不足、地址失效或进程已退出")
        return False, f"写入被拒绝（Windows 错误 {code}）：{hint}"

    def write(self, addr: int, data: bytes) -> bool:
        ok, _ = self.write_ex(addr, data)
        return ok

    def read_values(self, addrs: list[int], typ: str) -> dict[int, object]:
        """按页批量读取，避免几十万次系统调用。"""
        return self.read_values_mixed(addrs, {a: typ for a in addrs})

    def read_values_mixed(self, addrs: list[int],
                          types: dict[int, str]) -> dict[int, object]:
        """一次读取多种数值类型（「所有类型」扫描的候选）。"""
        pages: dict[int, list[int]] = defaultdict(list)
        for a in addrs:
            if a in types:
                pages[a & ~0xFFF].append(a)
        result: dict[int, object] = {}
        for page, group in pages.items():
            data = self.read(page, 4096)
            if len(data) < 4096:
                continue
            for a in group:
                size = VALUE_TYPES[types[a]][2]
                off = a - page
                result[a] = unpack_value(data[off:off + size], types[a])
        return result

    # ------------------------------------------------------------ first scan
    def _scan_exact(self, regs: list[tuple[int, int]], typ: str, value,
                    options: ScanOptions, progress, cancel) -> list[int]:
        size = VALUE_TYPES[typ][2]
        align = max(1, int(options.alignment or 1))
        needle = pack_value(value, typ)
        results: list[int] = []
        done = 0
        total = sum(s for _, s in regs) or 1
        for ri, (base, rsize) in enumerate(regs):
            if cancel and cancel():
                break
            if progress:
                progress(int(90 * done / total),
                         f"扫描 {VALUE_TYPES[typ][0]} · 区域 {ri + 1}/{len(regs)} · "
                         f"已找到 {len(results):,} 个候选")
            off = 0
            while off < rsize:
                n = min(CHUNK, rsize - off)
                data = self.read(base + off, n)
                if data:
                    pos = data.find(needle)
                    while pos >= 0:
                        a = base + off + pos
                        if a % align == 0:
                            results.append(a)
                            if len(results) >= MAX_RESULTS:
                                return results
                        pos = data.find(needle, pos + 1)
                off += n
                done += n
                if cancel and cancel():
                    break
        return results

    def _scan_compare(self, regs: list[tuple[int, int]], typ: str, op: str,
                      value, value2, options: ScanOptions,
                      progress, cancel) -> list[int]:
        size = VALUE_TYPES[typ][2]
        step = max(1, int(options.alignment or 1))
        results: list[int] = []
        done = 0
        total = sum(s for _, s in regs) or 1
        for ri, (base, rsize) in enumerate(regs):
            if cancel and cancel():
                break
            if progress:
                progress(int(90 * done / total),
                         f"扫描 {VALUE_TYPES[typ][0]} · 区域 {ri + 1}/{len(regs)} · "
                         f"已找到 {len(results):,} 个候选")
            off = 0
            while off < rsize:
                n = min(CHUNK, rsize - off)
                data = self.read(base + off, n)
                limit = len(data) - size
                if op == "unknown":
                    # 未知初值只需要地址，值稍后按页批量读取，避免逐槽 unpack 拖慢扫描
                    for pos in range(0, limit + 1, step):
                        results.append(base + off + pos)
                        if len(results) >= MAX_RESULTS:
                            return results
                elif step == size:
                    # 对齐步长等于类型宽度时用 C 层 iter_unpack，明显快于逐个切片
                    usable = (limit + 1) // size * size
                    fmt = "<" + VALUE_TYPES[typ][1]
                    for idx, (v,) in enumerate(struct.iter_unpack(fmt, data[:usable])):
                        if (op == "gt" and v > value) or (op == "lt" and v < value) or \
                           (op == "between" and value <= v <= value2):
                            results.append(base + off + idx * size)
                            if len(results) >= MAX_RESULTS:
                                return results
                else:
                    for pos in range(0, limit + 1, step):
                        v = unpack_value(data[pos:pos + size], typ)
                        if v is None:
                            continue
                        if (op == "gt" and v > value) or (op == "lt" and v < value) or \
                           (op == "between" and value <= v <= value2):
                            results.append(base + off + pos)
                            if len(results) >= MAX_RESULTS:
                                return results
                off += n
                done += n
                if cancel and cancel():
                    break
        return results

    def scan(self, value, typ: str, progress=None, cancel=None,
             options: ScanOptions | None = None) -> tuple[list[int], bool]:
        """兼容旧接口：单类型精确扫描，返回 (地址, 是否截断)。"""
        addrs, _types, _base, truncated = self.scan_advanced(
            "eq", str(value), "", typ, options, progress, cancel)
        return addrs, truncated

    def scan_advanced(self, op: str, raw: str, raw2: str, typ: str,
                      options: ScanOptions | None = None,
                      progress=None, cancel=None,
                      transform: str = "raw",
                      transforms_out: dict[int, str] | None = None) -> tuple[list[int], dict[int, str],
                                                                             dict[int, object], bool]:
        """首次扫描。返回 (地址列表, 地址→类型, 内存原值, 是否截断)。

        transform 为数值处理方式；"auto" 会依次尝试常见变换，并把每个地址命中的
        处理方式写进 transforms_out。变换只作用于精确数值扫描。
        """
        opts = options or ScanOptions()
        if op == "unknown":
            keys = ["raw"]
        elif transform == "auto":
            keys = list(AUTO_TRANSFORMS)
        elif op not in ("eq", "unknown"):
            # 大于/小于按内存原值比较，变换在这里没有可靠语义。
            keys = ["raw"]
        else:
            keys = [transform if transform in TRANSFORMS else "raw"]
        types = list(AUTO_TYPES if transform == "auto" and typ == "all" and op == "eq"
                     else (ALL_TYPES if typ == "all" else (typ,)))
        regs = self.regions(opts)
        found: dict[int, str] = {}
        mapping: dict[int, str] = {}
        truncated = False
        passes = max(1, len(keys) * len(types))
        done_pass = 0
        for key in keys:
            # 大于 / 小于等比较在变换后的数值上没有可靠语义，只有精确扫描参与。
            if key != "raw" and op not in ("eq", "unknown"):
                done_pass += len(types)
                continue
            for t in types:
                if cancel and cancel():
                    break
                base = try_parse(raw, t) if op != "unknown" else None
                val = transform_target(base, t, key) if base is not None else None
                val2 = transform_target(try_parse(raw2, t), t, key) \
                    if op == "between" and key == "raw" else None
                if op != "unknown" and val is None:
                    done_pass += 1
                    continue
                if progress:
                    progress(int(92 * done_pass / passes),
                             f"正在扫描{TRANSFORMS[key].label} · "
                             f"{VALUE_TYPES[t][0]}（{done_pass + 1}/{passes} 轮）")

                def sub(pct, text, base_pct=int(92 * done_pass / passes), span=92 / passes):
                    if progress:
                        progress(int(base_pct + pct * span / 100), text)

                if op == "eq":
                    addrs = self._scan_exact(regs, t, val, opts, sub, cancel)
                else:
                    addrs = self._scan_compare(regs, t, op, val, val2, opts, sub, cancel)
                for a in addrs:
                    if a not in found:
                        found[a] = t
                        mapping[a] = key
                        if len(found) >= MAX_RESULTS:
                            truncated = True
                            break
                done_pass += 1
                if truncated or (cancel and cancel()):
                    break
            if truncated or (cancel and cancel()):
                break
        if progress:
            progress(95, "正在读取候选当前值…")
        baseline = self.read_values_mixed(list(found), found)
        if transforms_out is not None:
            transforms_out.clear()
            transforms_out.update(mapping)
        if progress:
            progress(100, "完成")
        return list(found), dict(found), baseline, truncated

    # ------------------------------------------------------------ next scan
    def filter(self, addrs: list[int], typ: str, compare: str,
               value=None, baseline: dict[int, object] | None = None,
               progress=None, cancel=None,
               types: dict[int, str] | None = None,
               raw: str = "", raw2: str = "",
               transforms: dict[int, str] | None = None,
               transform: str = "raw",
               transforms_out: dict[int, str] | None = None) -> list[int]:
        """再次扫描：eq/gt/lt/between + 相对上次的 gt_prev/lt_prev/changed/unchanged。

        带变换的候选按各自命中的处理方式换算目标值；changed 一类比较只看内存原值。
        """
        baseline = baseline or {}
        types = types or {a: typ for a in addrs}
        transforms = transforms or {}
        default_key = transform if transform in TRANSFORMS else "raw"
        targets: dict[tuple[str, str], object] = {}
        targets2: dict[tuple[str, str], object] = {}
        if compare in ("eq", "gt", "lt", "between"):
            for t in set(types.values()):
                keys = {transforms.get(a, default_key) for a in addrs if types.get(a) == t}
                for key in keys or {default_key}:
                    text = raw if raw else ("" if value is None else str(value))
                    targets[(t, key)] = transform_target(try_parse(text, t), t, key)
                    if compare == "between":
                        targets2[(t, key)] = transform_target(try_parse(raw2, t), t, key)
        kept: list[int] = []
        total = max(1, len(addrs))
        for i in range(0, len(addrs), 4096):
            if cancel and cancel():
                break
            chunk = addrs[i:i + 4096]
            vals = self.read_values_mixed(chunk, types)
            for a in chunk:
                v = vals.get(a)
                if v is None:
                    continue
                old = baseline.get(a)
                t = types.get(a)
                key = transforms.get(a, default_key)
                target = targets.get((t, key))
                keep = False
                if compare == "eq":
                    keep = target is not None and v == target
                elif compare == "gt":
                    keep = target is not None and v > target
                elif compare == "lt":
                    keep = target is not None and v < target
                elif compare == "between":
                    keep = target is not None and targets2.get((t, key)) is not None \
                        and target <= v <= targets2[(t, key)]
                elif compare == "gt_prev":
                    keep = old is not None and v > old
                elif compare == "lt_prev":
                    keep = old is not None and v < old
                elif compare == "changed":
                    keep = old is not None and v != old
                elif compare == "unchanged":
                    keep = old is not None and v == old
                if keep:
                    kept.append(a)
            if progress:
                progress(int(90 * (i + len(chunk)) / total),
                         f"筛选候选 {min(i + len(chunk), len(addrs)):,}/{len(addrs):,}")
        if transforms_out is not None:
            transforms_out.clear()
            transforms_out.update({a: transforms.get(a, default_key) for a in kept})
        if progress:
            progress(100, "完成")
        return kept

    # ------------------------------------------------------------ writing
    def write_value_ex(self, addr: int, typ: str, value,
                       transform: str = "raw") -> tuple[bool, str]:
        """按显示值写入；返回 (是否成功, 中文诊断)。"""
        stored = transform_target(value, typ, transform)
        if stored is None:
            return False, f"「{TRANSFORMS.get(transform, TRANSFORMS['raw']).label}」" \
                          f"换算后的数值超出「{VALUE_TYPES[typ][0]}」范围或不适用"
        return self.write_ex(addr, pack_value(stored, typ))

    def write_value(self, addr: int, typ: str, value,
                    transform: str = "raw") -> bool:
        ok, _ = self.write_value_ex(addr, typ, value, transform)
        return ok

    def write_many(self, items: list[tuple[int, str, str, object]],
                   progress=None) -> tuple[int, list[tuple[int, str]]]:
        """批量写入 (地址, 类型, 数值处理, 显示值)；返回 (成功数, 失败原因)。"""
        ok_count = 0
        failures: list[tuple[int, str]] = []
        for i, (addr, typ, key, value) in enumerate(items):
            ok, detail = self.write_value_ex(addr, typ, value, key)
            if ok:
                ok_count += 1
            else:
                failures.append((addr, detail))
            if progress:
                progress(int(100 * (i + 1) / max(1, len(items))),
                         f"写入 {i + 1}/{len(items)} · 成功 {ok_count}")
        return ok_count, failures
