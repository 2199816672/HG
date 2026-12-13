"""本地进程调试器附加与硬件断点。

只做本机、用户自有进程的基础调试：附加 / 脱离、查看线程、给指定地址下硬件写断点，
命中时通知界面「是谁改写了这个地址」。不修改目标代码、不加载外部模块、不联网。
命中 DRM / 反作弊的进程不会走到这里。
"""
from __future__ import annotations

import ctypes
import queue
import struct
import threading
import time
from ctypes import wintypes

from . import memory as mem

if not mem.IS_WINDOWS:
    k32 = None
    advapi32 = None
else:
    k32 = mem.k32
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

EXCEPTION_DEBUG_EVENT = 1
EXIT_PROCESS_DEBUG_EVENT = 5
EXCEPTION_SINGLE_STEP = 0x80000004
DBG_CONTINUE = 0x00010002
THREAD_GET_CONTEXT = 0x0008
THREAD_SET_CONTEXT = 0x0010
THREAD_SUSPEND_RESUME = 0x0002
TOKEN_ADJUST_PRIVILEGES = 0x0020
TOKEN_QUERY = 0x0008
SE_PRIVILEGE_ENABLED = 0x0002

CONTEXT_X86_DEBUG = 0x00010010
CONTEXT_AMD64_DEBUG = 0x00100010


class DEBUG_EVENT(ctypes.Structure):
    # 联合体在 C 里按 8 字节对齐，三个 DWORD 后需要 4 字节填充
    _fields_ = [("dwDebugEventCode", wintypes.DWORD),
                ("dwProcessId", wintypes.DWORD),
                ("dwThreadId", wintypes.DWORD),
                ("_pad", ctypes.c_byte * 4),
                ("u", ctypes.c_byte * 512)]


class CONTEXT64(ctypes.Structure):
    """AMD64 CONTEXT，字段排布到 Dr7 / Rip；后面留足填充。"""
    _fields_ = [
        ("P1Home", ctypes.c_uint64), ("P2Home", ctypes.c_uint64),
        ("P3Home", ctypes.c_uint64), ("P4Home", ctypes.c_uint64),
        ("P5Home", ctypes.c_uint64), ("P6Home", ctypes.c_uint64),
        ("ContextFlags", wintypes.DWORD), ("MxCsr", wintypes.DWORD),
        ("SegCs", wintypes.WORD), ("SegDs", wintypes.WORD),
        ("SegEs", wintypes.WORD), ("SegFs", wintypes.WORD),
        ("SegGs", wintypes.WORD), ("SegSs", wintypes.WORD),
        ("EFlags", wintypes.DWORD),
        ("Dr0", ctypes.c_uint64), ("Dr1", ctypes.c_uint64),
        ("Dr2", ctypes.c_uint64), ("Dr3", ctypes.c_uint64),
        ("Dr6", ctypes.c_uint64), ("Dr7", ctypes.c_uint64),
        ("Rax", ctypes.c_uint64), ("Rcx", ctypes.c_uint64),
        ("Rdx", ctypes.c_uint64), ("Rbx", ctypes.c_uint64),
        ("Rsp", ctypes.c_uint64), ("Rbp", ctypes.c_uint64),
        ("Rsi", ctypes.c_uint64), ("Rdi", ctypes.c_uint64),
        ("R8", ctypes.c_uint64), ("R9", ctypes.c_uint64),
        ("R10", ctypes.c_uint64), ("R11", ctypes.c_uint64),
        ("R12", ctypes.c_uint64), ("R13", ctypes.c_uint64),
        ("R14", ctypes.c_uint64), ("R15", ctypes.c_uint64),
        ("Rip", ctypes.c_uint64),
        ("_pad", ctypes.c_byte * 1024),
    ]


class WOW64_CONTEXT(ctypes.Structure):
    """32 位线程在 64 位系统上的调试寄存器布局。"""
    _fields_ = [("ContextFlags", wintypes.DWORD),
                ("Dr0", wintypes.DWORD), ("Dr1", wintypes.DWORD),
                ("Dr2", wintypes.DWORD), ("Dr3", wintypes.DWORD),
                ("Dr6", wintypes.DWORD), ("Dr7", wintypes.DWORD),
                ("_pad", ctypes.c_byte * 1024)]


if mem.IS_WINDOWS:
    k32.DebugActiveProcess.argtypes = [wintypes.DWORD]
    k32.DebugActiveProcess.restype = wintypes.BOOL
    k32.DebugActiveProcessStop.argtypes = [wintypes.DWORD]
    k32.DebugActiveProcessStop.restype = wintypes.BOOL
    k32.WaitForDebugEventEx.argtypes = [ctypes.POINTER(DEBUG_EVENT), wintypes.DWORD]
    k32.WaitForDebugEventEx.restype = wintypes.BOOL
    k32.ContinueDebugEvent.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
    k32.ContinueDebugEvent.restype = wintypes.BOOL
    k32.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenThread.restype = wintypes.HANDLE
    k32.GetThreadContext.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    k32.GetThreadContext.restype = wintypes.BOOL
    k32.SetThreadContext.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    k32.SetThreadContext.restype = wintypes.BOOL
    k32.SuspendThread.argtypes = [wintypes.HANDLE]
    k32.SuspendThread.restype = wintypes.DWORD
    k32.ResumeThread.argtypes = [wintypes.HANDLE]
    k32.ResumeThread.restype = wintypes.DWORD
    try:
        k32.Wow64GetThreadContext.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        k32.Wow64GetThreadContext.restype = wintypes.BOOL
        k32.Wow64SetThreadContext.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        k32.Wow64SetThreadContext.restype = wintypes.BOOL
    except AttributeError:
        pass

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class LUID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("Luid", LUID), ("Attributes", wintypes.DWORD)]

    class TOKEN_PRIVILEGES(ctypes.Structure):
        _fields_ = [("PrivilegeCount", wintypes.DWORD),
                    ("Privileges", LUID_AND_ATTRIBUTES * 1)]

    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                          ctypes.POINTER(wintypes.HANDLE)]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR,
                                               ctypes.POINTER(LUID)]
    advapi32.LookupPrivilegeValueW.restype = wintypes.BOOL
    advapi32.AdjustTokenPrivileges.argtypes = [wintypes.HANDLE, wintypes.BOOL,
                                               ctypes.POINTER(TOKEN_PRIVILEGES),
                                               wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
    advapi32.AdjustTokenPrivileges.restype = wintypes.BOOL
else:
    LUID = LUID_AND_ATTRIBUTES = TOKEN_PRIVILEGES = None


def enable_debug_privilege() -> bool:
    """尝试开启 SeDebugPrivilege；非管理员时可能失败，由调用方提示。"""
    if not mem.IS_WINDOWS:
        return False
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(k32.GetCurrentProcess(),
                                     TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY,
                                     ctypes.byref(token)):
        return False
    try:
        luid = LUID()
        if not advapi32.LookupPrivilegeValueW(None, "SeDebugPrivilege", ctypes.byref(luid)):
            return False
        tp = TOKEN_PRIVILEGES()
        tp.PrivilegeCount = 1
        tp.Privileges[0].Luid = luid
        tp.Privileges[0].Attributes = SE_PRIVILEGE_ENABLED
        return bool(advapi32.AdjustTokenPrivileges(token, False, ctypes.byref(tp),
                                                   ctypes.sizeof(tp), None, None))
    finally:
        k32.CloseHandle(token)


def thread_ids(pid: int) -> list[int]:
    if not mem.IS_WINDOWS:
        return []
    snap = k32.CreateToolhelp32Snapshot(mem.TH32CS_SNAPTHREAD, 0)
    if not snap or snap == mem.INVALID_HANDLE:
        return []
    out: list[int] = []
    ent = mem.THREADENTRY32()
    ent.dwSize = ctypes.sizeof(ent)
    try:
        ok = k32.Thread32First(snap, ctypes.byref(ent))
        while ok:
            if int(ent.th32OwnerProcessID) == pid and int(ent.th32ThreadID):
                out.append(int(ent.th32ThreadID))
            ok = k32.Thread32Next(snap, ctypes.byref(ent))
    finally:
        k32.CloseHandle(snap)
    return out


def _len_bits(size: int) -> int:
    return {1: 0, 2: 1, 8: 2, 4: 3}.get(int(size), 3)


def _rw_bits(trigger: str) -> int:
    return 3 if trigger == "readwrite" else 1


class DebugSession:
    """附加到进程的调试会话；命令在后台线程串行执行。"""

    def __init__(self, pid: int, name: str = ""):
        if not mem.IS_WINDOWS:
            raise mem.MemoryError_("调试器仅在 Windows 上可用")
        self.pid = pid
        self.name = name
        self.events: queue.Queue = queue.Queue()
        self._commands: queue.Queue = queue.Queue()
        self._running = False
        self._thread: threading.Thread | None = None
        self.attached = False
        self.is_wow64 = False
        self.bp_addr = 0
        self.bp_size = 4
        self.bp_trigger = "write"
        self.bp_active = False

    # ------------------------------------------------------------ public
    def open(self, timeout: float = 3.0) -> str:
        """附加进程；返回中文状态，失败时抛 MemoryError_。"""
        if self._thread:
            return "已附加"
        if not enable_debug_privilege():
            pass   # 同权限进程通常也能附加，失败时再给出提示
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="hg-debugger")
        self._thread.start()
        end = time.time() + timeout
        while time.time() < end:
            try:
                kind, payload = self.events.get(timeout=0.2)
            except queue.Empty:
                continue
            if kind == "attached":
                self.attached = True
                return payload
            if kind == "error":
                self._running = False
                self._thread = None
                raise mem.MemoryError_(payload)
        self._running = False
        self._thread = None
        raise mem.MemoryError_("附加超时（进程可能已被其它调试器占用）")

    def set_breakpoint(self, addr: int, size: int = 4,
                       trigger: str = "write") -> str:
        return self._command("set_bp", addr=addr, size=size, trigger=trigger)

    def clear_breakpoint(self) -> str:
        return self._command("clear_bp")

    def close(self):
        if not self._thread:
            return
        try:
            self._command("stop", timeout=1.0)
        except Exception:
            pass
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None
        self.attached = False

    def poll_events(self) -> list[tuple[str, object]]:
        out = []
        while True:
            try:
                out.append(self.events.get_nowait())
            except queue.Empty:
                return out

    # ------------------------------------------------------------ internals
    def _command(self, name: str, timeout: float = 2.0, **kwargs) -> str:
        done: queue.Queue = queue.Queue()
        self._commands.put((name, kwargs, done))
        try:
            kind, payload = done.get(timeout=timeout)
        except queue.Empty:
            return "操作超时" if name != "stop" else "已请求停止"
        return payload if kind == "ok" else "失败：" + str(payload)

    def _new_context(self):
        return WOW64_CONTEXT() if self.is_wow64 else CONTEXT64()

    def _context_flags(self) -> int:
        return CONTEXT_X86_DEBUG if self.is_wow64 else CONTEXT_AMD64_DEBUG

    def _get_context(self, handle, ctx):
        fn = k32.Wow64GetThreadContext if self.is_wow64 else k32.GetThreadContext
        return bool(fn(handle, ctypes.byref(ctx)))

    def _set_context(self, handle, ctx):
        fn = k32.Wow64SetThreadContext if self.is_wow64 else k32.SetThreadContext
        return bool(fn(handle, ctypes.byref(ctx)))

    def _apply_bp(self, ctx, enable: bool):
        ctx.ContextFlags = self._context_flags()
        if enable:
            rw = _rw_bits(self.bp_trigger)
            length = _len_bits(self.bp_size)
            dr7 = 1 | (rw << 16) | (length << 18)
            ctx.Dr0 = int(self.bp_addr)
            ctx.Dr7 = dr7
        else:
            ctx.Dr0 = 0
            ctx.Dr7 = 0
        ctx.Dr6 = 0

    def _for_each_thread(self, enable: bool) -> tuple[int, str]:
        count = 0
        err = ""
        for tid in thread_ids(self.pid):
            h = k32.OpenThread(THREAD_GET_CONTEXT | THREAD_SET_CONTEXT |
                               THREAD_SUSPEND_RESUME, False, tid)
            if not h:
                err = f"线程 {tid:X} 打开失败"
                continue
            try:
                k32.SuspendThread(h)
                ctx = self._new_context()
                ctx.ContextFlags = self._context_flags()
                if not self._get_context(h, ctx):
                    err = f"线程 {tid:X} 读取上下文失败"
                    continue
                self._apply_bp(ctx, enable)
                if self._set_context(h, ctx):
                    count += 1
                else:
                    err = f"线程 {tid:X} 写入上下文失败"
            finally:
                k32.ResumeThread(h)
                k32.CloseHandle(h)
        return count, err

    def _run(self):
        try:
            if not k32.DebugActiveProcess(self.pid):
                code = ctypes.get_last_error()
                self.events.put(("error", f"附加失败（Windows 错误 {code}）；"
                                           "进程可能已退出、权限不足或已被其它调试器附加"))
                return
        except Exception as e:
            self.events.put(("error", f"附加失败：{e}"))
            return

        wow = wintypes.BOOL()
        if k32.IsWow64Process(k32.GetCurrentProcess(), ctypes.byref(wow)) and wow.value:
            self.events.put(("error", "HG 当前是 32 位进程，无法调试 64 位游戏；"
                                       "请使用 64 位版本"))
            k32.DebugActiveProcessStop(self.pid)
            return
        hproc = k32.OpenProcess(mem.PROCESS_QUERY_LIMITED_INFORMATION, False, self.pid)
        if hproc:
            target_wow = wintypes.BOOL()
            if k32.IsWow64Process(hproc, ctypes.byref(target_wow)):
                self.is_wow64 = bool(target_wow.value)
            k32.CloseHandle(hproc)
        self.events.put(("attached", "已附加。可给候选地址下硬件写断点，"
                                     "命中后会显示改写它的线程"))

        while self._running:
            # 处理界面命令
            try:
                name, kwargs, done = self._commands.get_nowait()
            except queue.Empty:
                name = None
                done = None
            if name == "set_bp":
                self.bp_addr = int(kwargs.get("addr", 0))
                self.bp_size = int(kwargs.get("size", 4))
                self.bp_trigger = kwargs.get("trigger", "write")
                count, err = self._for_each_thread(True)
                self.bp_active = count > 0
                done.put(("ok" if count else "error",
                          f"已在 {count} 个线程上设置断点" if count else (err or "没有可设置的线程")))
                continue
            if name == "clear_bp":
                count, err = self._for_each_thread(False)
                self.bp_active = False
                done.put(("ok" if count else "error",
                          f"已清除 {count} 个线程的断点" if count else (err or "没有可清除的线程")))
                continue
            if name == "stop":
                done.put(("ok", "已停止"))
                self._running = False
                break

            event = DEBUG_EVENT()
            ok = k32.WaitForDebugEventEx(ctypes.byref(event), 100)
            if not ok:
                continue
            code = int(event.dwDebugEventCode)
            tid = int(event.dwThreadId)
            status = DBG_CONTINUE
            if code == EXCEPTION_DEBUG_EVENT:
                exc = struct.unpack_from("<I", bytes(event.u)[:4], 0)[0] \
                    if ctypes.sizeof(event.u) >= 4 else 0
                if exc == EXCEPTION_SINGLE_STEP and self.bp_active:
                    h = k32.OpenThread(THREAD_GET_CONTEXT | THREAD_SET_CONTEXT, False, tid)
                    if h:
                        try:
                            ctx = self._new_context()
                            ctx.ContextFlags = self._context_flags()
                            if self._get_context(h, ctx):
                                hit = bool(ctx.Dr6 & 1)
                                if hit:
                                    self.events.put(("hit", (tid, self.bp_addr)))
                                    # 一次性断点：命中后解除，避免每帧刷屏
                                    self._apply_bp(ctx, False)
                                    self._set_context(h, ctx)
                                    self.bp_active = False
                                ctx.Dr6 = 0
                                ctx.EFlags |= 0x10000   # RF，允许从当前指令继续
                                self._set_context(h, ctx)
                        finally:
                            k32.CloseHandle(h)
            elif code == EXIT_PROCESS_DEBUG_EVENT:
                self.events.put(("exit", self.pid))
                self._running = False
            k32.ContinueDebugEvent(self.pid, tid, status)

        if self.bp_active:
            self._for_each_thread(False)
            self.bp_active = False
        k32.DebugActiveProcessStop(self.pid)
