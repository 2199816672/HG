"""本地游戏速度调节（0 ~ 500 倍）。

加速：在目标进程的导入表中，把 Sleep / GetTickCount / GetTickCount64 /
QueryPerformanceCounter 等计时 API 指向进程内分配的一小段受控本地桩，按比例缩放
时间与等待；不加载外部 DLL、不联网、不写磁盘，关闭时全部还原。
减速：按比例挂起 / 恢复目标进程全部线程（占空比），实现平滑慢放。
0 倍：保持所有线程挂起，即完全暂停；恢复正常时解挂。

仅用于已通过合规检查的本地单机进程；命中 DRM / 反作弊的进程不会走到这里。
"""
from __future__ import annotations

import ctypes
import os
import struct
import threading
import time
from ctypes import wintypes

from .memory import (IS_WINDOWS, MemoryError_, MemorySession, PROCESS_QUERY_INFORMATION,
                     PROCESS_VM_READ, k32, psapi, resume_process, suspend_process)

MEM_COMMIT = 0x1000
MEM_RESERVE = 0x2000
MEM_RELEASE = 0x8000
PAGE_EXECUTE_READWRITE = 0x40
PAGE_READWRITE = 0x04
LIST_MODULES_ALL = 0x03

if IS_WINDOWS and k32:
    k32.VirtualAllocEx.argtypes = [wintypes.HANDLE, wintypes.LPVOID, ctypes.c_size_t,
                                   wintypes.DWORD, wintypes.DWORD]
    k32.VirtualAllocEx.restype = wintypes.LPVOID
    k32.VirtualFreeEx.argtypes = [wintypes.HANDLE, wintypes.LPVOID,
                                  ctypes.c_size_t, wintypes.DWORD]
    k32.VirtualFreeEx.restype = wintypes.BOOL
    k32.VirtualProtectEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t,
                                     wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    k32.VirtualProtectEx.restype = wintypes.BOOL
    k32.IsWow64Process.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
    k32.IsWow64Process.restype = wintypes.BOOL
    k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    k32.GetModuleHandleW.restype = wintypes.HANDLE
    k32.GetProcAddress.argtypes = [wintypes.HANDLE, wintypes.LPCSTR]
    k32.GetProcAddress.restype = ctypes.c_void_p
    k32.GetTickCount64.restype = ctypes.c_uint64
    k32.QueryPerformanceCounter.argtypes = [ctypes.POINTER(ctypes.c_int64)]
    k32.QueryPerformanceCounter.restype = wintypes.BOOL


def _system_qpc_value() -> int:
    q = ctypes.c_int64()
    if k32.QueryPerformanceCounter(ctypes.byref(q)):
        return int(q.value) & 0xFFFFFFFFFFFFFFFF
    return 0


def _u16(data: bytes, off: int) -> int:
    return struct.unpack_from("<H", data, off)[0] if off + 2 <= len(data) else 0


def _u32(data: bytes, off: int) -> int:
    return struct.unpack_from("<I", data, off)[0] if off + 4 <= len(data) else 0


def module_bases(pid: int) -> list[tuple[int, str]]:
    """进程已加载模块 (基址, 文件名)，主模块优先。"""
    if not IS_WINDOWS or not psapi:
        return []
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        return []
    try:
        arr = (wintypes.HMODULE * 512)()
        need = wintypes.DWORD(0)
        if not psapi.EnumProcessModulesEx(h, arr, ctypes.sizeof(arr),
                                          ctypes.byref(need), LIST_MODULES_ALL):
            return []
        n = min(int(need.value) // ctypes.sizeof(wintypes.HMODULE), 512)
        out: list[tuple[int, str]] = []
        for i in range(n):
            buf = ctypes.create_unicode_buffer(1024)
            if psapi.GetModuleFileNameExW(h, arr[i], buf, 1024):
                out.append((int(arr[i]), buf.value))
        return out
    finally:
        k32.CloseHandle(h)


def _find_iat_slots(session: MemorySession, base: int, dll: str, api: str,
                    ptr: int) -> list[int]:
    """导入表里某个 API 的全部槽地址。"""
    slots: list[int] = []
    try:
        head = session.read(base, 0x1000)
        if head[:2] != b"MZ":
            return slots
        pe = _u32(head, 0x3C)
        if head[pe:pe + 4] != b"PE\0\0":
            return slots
        opt = pe + 4 + 20
        magic = _u16(head, opt)
        if magic == 0x20B:
            directory = opt + 0x70
        elif magic == 0x10B:
            directory = opt + 0x60
        else:
            return slots
        import_rva = _u32(head, directory + 8)   # DataDirectory[1]
        if not import_rva:
            return slots
        desc = session.read(base + import_rva, 0x800)
        high_bit = 1 << (ptr * 8 - 1)
        for off in range(0, len(desc) - 19, 20):
            oft, _ts, _fwd, name_rva, first_thunk = struct.unpack_from("<IIIII", desc, off)
            if not (oft or first_thunk or name_rva):
                break
            name = session.read(base + name_rva, 260).split(b"\0")[0].decode("latin1", "ignore")
            if name.lower() != dll.lower():
                continue
            for idx in range(400):
                slot = base + first_thunk + idx * ptr
                raw = session.read(slot, ptr)
                if len(raw) < ptr:
                    break
                val = int.from_bytes(raw, "little")
                if not val:
                    break
                if val & high_bit:      # 按序号导入，跳过
                    continue
                hint_name = session.read(base + val, 520)
                fn = hint_name[2:].split(b"\0")[0].decode("latin1", "ignore")
                if fn.lower() == api.lower():
                    slots.append(slot)
    except Exception:
        pass
    return slots


def _find_iat_slot(session: MemorySession, base: int, dll: str, api: str, ptr: int):
    found = _find_iat_slots(session, base, dll, api, ptr)
    return found[0] if found else None


def _patch_rip(buf: bytearray, instr_off: int, disp_off: int, data_off: int):
    field = instr_off + disp_off
    struct.pack_into("<i", buf, field, data_off - (field + 4))


def _align8(n: int) -> int:
    return (n + 7) & ~7


class _X64Asm:
    """只支持本模块需要的少量 x64 指令，用标签自动算 RIP / 短跳转偏移。"""

    def __init__(self):
        self.buf = bytearray()
        self._rip: list[tuple[int, int, str]] = []
        self._jumps: list[tuple[int, str]] = []
        self.labels: dict[str, int] = {}

    def label(self, name: str):
        self.labels[name] = len(self.buf)

    def emit(self, *data: int):
        self.buf.extend(data)

    def rip(self, name: str, *opcode_with_placeholder: int):
        start = len(self.buf)
        disp_at = len(opcode_with_placeholder) - 4
        self.buf.extend(opcode_with_placeholder)
        self._rip.append((start, disp_at, name))

    def jne(self, name: str):
        self.buf.extend((0x75, 0))
        self._jumps.append((len(self.buf) - 1, name))

    def finish(self, data_offsets: dict[str, int], data: dict[str, bytes]):
        base = _align8(len(self.buf))
        for start, disp_at, name in self._rip:
            struct.pack_into("<i", self.buf, start + disp_at,
                             data_offsets[name] - (start + disp_at + 4))
        for pos, name in self._jumps:
            self.buf[pos + 1] = self.labels[name] - (pos + 1)
        size = max([base] + [data_offsets[k] + len(v) for k, v in data.items()])
        out = bytearray(size)
        out[:len(self.buf)] = self.buf
        for name, payload in data.items():
            off = data_offsets[name]
            out[off:off + len(payload)] = payload
        return bytes(out)


def _stub_tick_x64(original: int, factor: float, initial: int) -> bytes:
    """GetTickCount(64)/timeGetTime：返回 初始 + (当前-初始)*倍率。"""
    a = _X64Asm()
    a.emit(0x48, 0x83, 0xEC, 0x28)                    # sub rsp,28
    a.rip("orig", 0x48, 0x8B, 0x05, 0, 0, 0, 0)
    a.emit(0xFF, 0xD0)                                # call rax
    a.emit(0x48, 0x89, 0xC2)                          # mov rdx,rax (current)
    a.rip("initial", 0x48, 0x8B, 0x05, 0, 0, 0, 0)
    a.emit(0x48, 0x29, 0xC2)                          # sub rdx,rax
    a.emit(0xF2, 0x48, 0x0F, 0x2A, 0xC2)              # cvtsi2sd xmm0,rdx
    a.rip("speed", 0xF2, 0x0F, 0x59, 0x05, 0, 0, 0, 0)
    a.rip("offset", 0x48, 0x8B, 0x05, 0, 0, 0, 0)
    a.emit(0xF2, 0x48, 0x0F, 0x2A, 0xC8)              # cvtsi2sd xmm1,rax
    a.emit(0xF2, 0x0F, 0x58, 0xC1)                    # addsd xmm0,xmm1
    a.emit(0xF2, 0x48, 0x0F, 0x2C, 0xC0)              # cvttsd2si rax,xmm0
    a.emit(0x48, 0x83, 0xC4, 0x28)                    # add rsp,28
    a.emit(0xC3)
    base = _align8(len(a.buf))
    offs = {"orig": base, "initial": base + 8,
            "offset": base + 16, "speed": base + 24}
    return a.finish(offs, {"orig": struct.pack("<Q", original),
                           "initial": struct.pack("<Q", initial),
                           "offset": struct.pack("<Q", initial),
                           "speed": struct.pack("<d", factor)})


def _stub_qpc_x64(original: int, factor: float, initial: int) -> bytes:
    """QueryPerformanceCounter：缩放 LARGE_INTEGER* 指向的计数值。"""
    a = _X64Asm()
    a.emit(0x48, 0x83, 0xEC, 0x38)                    # sub rsp,38
    a.emit(0x48, 0x89, 0x4C, 0x24, 0x30)              # mov [rsp+30],rcx
    a.rip("orig", 0x48, 0x8B, 0x05, 0, 0, 0, 0)
    a.emit(0xFF, 0xD0)                                # call rax
    a.emit(0x48, 0x8B, 0x4C, 0x24, 0x30)              # mov rcx,[rsp+30]
    a.emit(0x48, 0x8B, 0x11)                          # mov rdx,[rcx] (current)
    a.rip("initial", 0x48, 0x8B, 0x05, 0, 0, 0, 0)
    a.emit(0x48, 0x29, 0xC2)                          # sub rdx,rax
    a.emit(0xF2, 0x48, 0x0F, 0x2A, 0xC2)              # cvtsi2sd xmm0,rdx
    a.rip("speed", 0xF2, 0x0F, 0x59, 0x05, 0, 0, 0, 0)
    a.rip("offset", 0x48, 0x8B, 0x05, 0, 0, 0, 0)
    a.emit(0xF2, 0x48, 0x0F, 0x2A, 0xC8)              # cvtsi2sd xmm1,rax
    a.emit(0xF2, 0x0F, 0x58, 0xC1)                    # addsd xmm0,xmm1
    a.emit(0xF2, 0x48, 0x0F, 0x2C, 0xC0)              # cvttsd2si rax,xmm0
    a.emit(0x48, 0x89, 0x01)                          # mov [rcx],rax
    a.emit(0xB8, 0x01, 0x00, 0x00, 0x00)              # mov eax,1
    a.emit(0x48, 0x83, 0xC4, 0x38)
    a.emit(0xC3)
    base = _align8(len(a.buf))
    offs = {"orig": base, "initial": base + 8,
            "offset": base + 16, "speed": base + 24}
    return a.finish(offs, {"orig": struct.pack("<Q", original),
                           "initial": struct.pack("<Q", initial),
                           "offset": struct.pack("<Q", initial),
                           "speed": struct.pack("<d", factor)})


def _stub_sleep_x64(original: int, factor: float) -> bytes:
    """Sleep(ms)：把等待时长按倍率缩短。"""
    a = _X64Asm()
    a.emit(0x48, 0x83, 0xEC, 0x28)                    # sub rsp,28
    a.emit(0xF2, 0x0F, 0x2A, 0xC1)                    # cvtsi2sd xmm0,ecx
    a.rip("speed", 0xF2, 0x0F, 0x5E, 0x05, 0, 0, 0, 0)
    a.emit(0xF2, 0x0F, 0x2C, 0xC8)                    # cvttsd2si ecx,xmm0
    a.rip("orig", 0x48, 0x8B, 0x05, 0, 0, 0, 0)
    a.emit(0xFF, 0xD0)                                # call rax
    a.emit(0x48, 0x83, 0xC4, 0x28)
    a.emit(0xC3)
    base = _align8(len(a.buf))
    offs = {"orig": base, "speed": base + 8}
    return a.finish(offs, {"orig": struct.pack("<Q", original),
                           "speed": struct.pack("<d", max(0.01, factor))})


def _stub_tick_x86(original: int, factor: float, ctx) -> bytes:
    """32 位 GetTickCount / timeGetTime 桩（stdcall）。ctx = (stub_base, initial)"""
    stub_base, initial = ctx
    code = bytearray([
        0xFF, 0x15, 0, 0, 0, 0,                       # call [orig]
        0xF2, 0x0F, 0x2A, 0xC0,                       # cvtsi2sd xmm0,eax
        0xF2, 0x0F, 0x5C, 0x05, 0, 0, 0, 0,           # subsd xmm0,[initial]
        0xF2, 0x0F, 0x59, 0x05, 0, 0, 0, 0,           # mulsd xmm0,[speed]
        0xF2, 0x0F, 0x58, 0x05, 0, 0, 0, 0,           # addsd xmm0,[offset]
        0xF2, 0x0F, 0x2C, 0xC0,                       # cvttsd2si eax,xmm0
        0xC3,                                         # ret
    ])
    base = _align8(len(code))
    o_orig, o_init, o_offset, o_speed = base, base + 4, base + 12, base + 20
    struct.pack_into("<I", code, 2, stub_base + o_orig)
    struct.pack_into("<I", code, 14, stub_base + o_init)
    struct.pack_into("<I", code, 22, stub_base + o_speed)
    struct.pack_into("<I", code, 30, stub_base + o_offset)
    out = bytearray(base + 28)
    out[:len(code)] = code
    struct.pack_into("<I", out, o_orig, original)
    struct.pack_into("<d", out, o_init, float(initial))
    struct.pack_into("<d", out, o_offset, float(initial))
    struct.pack_into("<d", out, o_speed, factor)
    return bytes(out)


def _stub_sleep_x86(original: int, factor: float, ctx) -> bytes:
    stub_base = ctx[0] if isinstance(ctx, tuple) else ctx
    code = bytearray([
        0x8B, 0x44, 0x24, 0x04,                       # mov eax,[esp+4]
        0xF2, 0x0F, 0x2A, 0xC0,                       # cvtsi2sd xmm0,eax
        0xF2, 0x0F, 0x5E, 0x05, 0, 0, 0, 0,           # divsd xmm0,[speed]
        0xF2, 0x0F, 0x2C, 0xC0,                       # cvttsd2si eax,xmm0
        0x89, 0x44, 0x24, 0x04,                       # mov [esp+4],eax
        0xFF, 0x15, 0, 0, 0, 0,                       # call [orig]
        0xC2, 0x04, 0x00,                             # ret 4
    ])
    base = _align8(len(code))
    o_orig, o_speed = base, base + 4
    struct.pack_into("<I", code, 12, stub_base + o_speed)
    struct.pack_into("<I", code, 27, stub_base + o_orig)
    out = bytearray(base + 12)
    out[:len(code)] = code
    struct.pack_into("<I", out, o_orig, original)
    struct.pack_into("<d", out, o_speed, max(0.01, factor))
    return bytes(out)


def probe_apis(pid: int, name: str = "") -> dict:
    """只读探测目标进程里可用的计时 API 与导入表槽数量。"""
    result: dict = {"loaded": [], "slots": {}, "error": ""}
    if not IS_WINDOWS:
        result["error"] = "仅在 Windows 上可用"
        return result
    session = None
    try:
        session = MemorySession(pid, name)
        wow = wintypes.BOOL()
        if k32.IsWow64Process(session.handle, ctypes.byref(wow)):
            ptr = 4 if wow.value else 8
        else:
            ptr = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 4
        mods = module_bases(pid)
        result["loaded"] = [os.path.basename(p).lower() for _, p in mods
                            if os.path.basename(p).lower() in
                            ("kernel32.dll", "kernelbase.dll", "winmm.dll", "ntdll.dll")]
        checks = (
            ("Sleep", ("kernel32.dll", "kernelbase.dll")),
            ("GetTickCount64", ("kernel32.dll", "kernelbase.dll")),
            ("GetTickCount", ("kernel32.dll", "kernelbase.dll")),
            ("timeGetTime", ("winmm.dll",)),
            ("QueryPerformanceCounter", ("kernel32.dll", "ntdll.dll")),
        )
        bases = mods[:40]
        for api, dlls in checks:
            count = 0
            seen: set[int] = set()
            for base, _path in bases:
                for dll in dlls:
                    for slot in _find_iat_slots(session, base, dll, api, ptr):
                        if slot not in seen:
                            seen.add(slot)
                            count += 1
            result["slots"][api] = count
    except Exception as exc:
        result["error"] = str(exc)
    finally:
        if session is not None:
            session.close()
    return result


class SpeedController:
    """一个附加进程的变速控制器。同一时刻只会启用暂停 / 加速 / 减速其中一种。"""

    def __init__(self, pid: int, name: str = ""):
        if not IS_WINDOWS:
            raise MemoryError_("速度调节仅在 Windows 上可用")
        self.pid = pid
        self.name = name
        self.session = MemorySession(pid, name)
        wow = wintypes.BOOL()
        if k32.IsWow64Process(self.session.handle, ctypes.byref(wow)):
            self.is_64bit = not bool(wow.value)
        else:
            self.is_64bit = ctypes.sizeof(ctypes.c_void_p) == 8
        self.ptr = 8 if self.is_64bit else 4
        self._patches: list[dict] = []
        self._inline_addr: int | None = None
        self._original_bytes: bytes | None = None
        self._stop = threading.Event()
        self._slow_thread: threading.Thread | None = None
        self._paused_tids: list[int] = []
        self.mode = "normal"
        self.speed = 1.0
        self.strategy = "auto"

    # ------------------------------------------------------------- helpers
    def _api_address(self, dlls: tuple[str, ...], api: str) -> int:
        targets = {os.path.basename(path).lower(): base
                   for base, path in module_bases(self.pid)}
        for dll in dlls:
            local_base = k32.GetModuleHandleW(dll)
            local_addr = k32.GetProcAddress(local_base, api.encode("ascii"))
            target_base = targets.get(dll.lower())
            if local_base and local_addr and target_base:
                return target_base + (int(local_addr) - int(local_base))
        return 0

    def _write_slot(self, slot: int, value: int):
        page = slot & ~0xFFF
        old = wintypes.DWORD(0)
        if not k32.VirtualProtectEx(self.session.handle, ctypes.c_void_p(page),
                                    self.ptr, PAGE_READWRITE, ctypes.byref(old)):
            raise MemoryError_("无法修改导入表所在内存页的保护属性")
        try:
            ok, detail = self.session.write_ex(slot, value.to_bytes(self.ptr, "little"))
        finally:
            k32.VirtualProtectEx(self.session.handle, ctypes.c_void_p(page),
                                 self.ptr, old.value, ctypes.byref(wintypes.DWORD(0)))
        if not ok:
            raise MemoryError_("导入表改写失败：" + detail)

    def _hook_api(self, dlls: tuple[str, ...], api: str, builder):
        original = self._api_address(dlls, api)
        if not original:
            return 0
        hooked = 0
        for base, _path in module_bases(self.pid)[:40]:
            for dll in dlls:
                for slot in _find_iat_slots(self.session, base, dll, api, self.ptr):
                    if any(p["slot"] == slot for p in self._patches):
                        continue
                    stub_addr = k32.VirtualAllocEx(self.session.handle, None, 256,
                                                   MEM_COMMIT | MEM_RESERVE,
                                                   PAGE_EXECUTE_READWRITE)
                    if not stub_addr:
                        continue
                    if self.is_64bit:
                        ctx = (_system_qpc_value() if api == "QueryPerformanceCounter"
                               else int(k32.GetTickCount64()))
                    else:
                        ctx = (int(stub_addr), int(k32.GetTickCount64()) & 0xFFFFFFFF)
                    code = builder(original, self.speed, ctx)
                    ok, _ = self.session.write_ex(stub_addr, code)
                    if not ok:
                        k32.VirtualFreeEx(self.session.handle, ctypes.c_void_p(stub_addr),
                                          0, MEM_RELEASE)
                        continue
                    old = int.from_bytes(self.session.read(slot, self.ptr), "little")
                    try:
                        self._write_slot(slot, int(stub_addr))
                    except MemoryError_:
                        k32.VirtualFreeEx(self.session.handle, ctypes.c_void_p(stub_addr),
                                          0, MEM_RELEASE)
                        continue
                    self._patches.append({"slot": slot, "original": old,
                                          "stub": int(stub_addr), "api": api})
                    hooked += 1
                    if hooked >= 24:
                        return hooked
        return hooked

    def _restore_fast(self):
        for patch in self._patches:
            try:
                self._write_slot(patch["slot"], patch["original"])
            except MemoryError_:
                pass
            if patch["stub"]:
                k32.VirtualFreeEx(self.session.handle, ctypes.c_void_p(patch["stub"]),
                                  0, MEM_RELEASE)
        self._patches.clear()
        if self._inline_addr is not None and self._original_bytes:
            page = self._inline_addr & ~0xFFF
            old = wintypes.DWORD(0)
            if k32.VirtualProtectEx(self.session.handle, ctypes.c_void_p(page),
                                    len(self._original_bytes), PAGE_READWRITE,
                                    ctypes.byref(old)):
                self.session.write_ex(self._inline_addr, self._original_bytes)
                k32.VirtualProtectEx(self.session.handle, ctypes.c_void_p(page),
                                     len(self._original_bytes), old.value,
                                     ctypes.byref(wintypes.DWORD(0)))
        self._inline_addr = self._original_bytes = None

    def _enable_fast(self, factor: float, strategy: str = "auto"):
        if self._patches:
            return
        sleep_stub = _stub_sleep_x64 if self.is_64bit else _stub_sleep_x86
        tick_stub = _stub_tick_x64 if self.is_64bit else _stub_tick_x86
        qpc_stub = _stub_qpc_x64 if self.is_64bit else None
        all_builders = (
            (("kernel32.dll", "KERNELBASE.dll"), "Sleep", sleep_stub),
            (("kernel32.dll", "KERNELBASE.dll"), "GetTickCount64", _stub_tick_x64),
            (("kernel32.dll", "KERNELBASE.dll"), "GetTickCount", tick_stub),
            (("winmm.dll",), "timeGetTime", tick_stub),
            (("kernel32.dll", "ntdll.dll"), "QueryPerformanceCounter", qpc_stub),
        )
        if strategy == "sleep":
            builders = tuple(b for b in all_builders if b[1] == "Sleep")
        elif strategy == "tick":
            builders = tuple(b for b in all_builders
                             if b[1] in ("GetTickCount64", "GetTickCount",
                                         "timeGetTime", "QueryPerformanceCounter"))
        elif strategy == "inline":
            builders = ()
        else:
            builders = all_builders
        for dlls, api, builder in builders:
            if builder is None:
                continue
            try:
                self._hook_api(dlls, api, builder)
            except Exception:
                continue
        if self._patches and strategy not in ("auto", "sleep"):
            return
        # 没有可改写的导入表时，退回到改写本进程私有映像里的 Sleep 入口。
        # 该回退只能跳过等待，适合加速；慢放时宁可明确失败并提示换线程节流。
        if factor <= 1.0:
            raise MemoryError_(
                "未找到可缩放的计时导入表；慢放请换「线程节流」方案")
        # 写入会触发系统写时复制，不会影响其它进程。
        code = b"\xC3" if self.is_64bit else b"\xC2\x04\x00"
        own_base = k32.GetModuleHandleW("kernel32.dll")
        own_func = k32.GetProcAddress(own_base, b"Sleep")
        target_base = next((b for b, n in module_bases(self.pid)
                            if n.lower().endswith("kernel32.dll")), 0)
        if not own_base or not own_func or not target_base:
            raise MemoryError_("无法定位 Sleep 函数，不能加速；可以改用减速模式")
        addr = target_base + (int(own_func) - int(own_base))
        original = self.session.read(addr, len(code))
        if len(original) != len(code):
            raise MemoryError_("目标进程里的 Sleep 入口不可读")
        page = addr & ~0xFFF
        old = wintypes.DWORD(0)
        if not k32.VirtualProtectEx(self.session.handle, ctypes.c_void_p(page),
                                    len(code), PAGE_READWRITE, ctypes.byref(old)):
            raise MemoryError_("无法修改 Sleep 所在内存页的保护属性")
        ok, detail = self.session.write_ex(addr, code)
        k32.VirtualProtectEx(self.session.handle, ctypes.c_void_p(page),
                             len(code), old.value, ctypes.byref(wintypes.DWORD(0)))
        if not ok:
            raise MemoryError_("Sleep 入口改写失败：" + detail)
        self._inline_addr, self._original_bytes = addr, original

    def _disable_slow(self):
        self._stop.set()
        if self._slow_thread and self._slow_thread.is_alive():
            self._slow_thread.join(timeout=0.6)
        self._slow_thread = None

    def _enable_slow(self, factor: float):
        if self._slow_thread and self._slow_thread.is_alive() and not self._stop.is_set():
            return
        self._stop.clear()
        period = 0.1

        def loop():
            try:
                while not self._stop.wait(period * factor):
                    tids: list[int] = []
                    try:
                        tids = suspend_process(self.pid)
                        if self._stop.wait(period * (1.0 - factor)):
                            break
                    finally:
                        if tids:
                            resume_process(tids)
                    if not self.session.alive():
                        break
            except Exception:
                pass

        self._slow_thread = threading.Thread(target=loop, daemon=True,
                                             name="hg-speed-slow")
        self._slow_thread.start()

    def _resume_paused(self):
        if self._paused_tids:
            resume_process(self._paused_tids)
            self._paused_tids = []

    def set_speed(self, factor: float, strategy: str = "auto") -> str:
        """0 暂停；(0,1) 慢放；1 恢复；(1,500] 加速。strategy 见 UI 下拉项。"""
        if not self.session.alive():
            raise MemoryError_("进程已退出，请重新选择游戏进程")
        try:
            factor = float(factor)
        except (TypeError, ValueError):
            raise MemoryError_("速度必须是数字")
        factor = max(0.0, min(500.0, factor))
        strategy = strategy if strategy in (
            "auto", "timer", "sleep", "tick", "inline", "throttle") else "auto"
        self.speed = factor
        self.strategy = strategy

        if factor == 0:
            self._disable_slow()
            self._restore_fast()
            if not self._paused_tids:
                self._paused_tids = suspend_process(self.pid)
            self.mode = "paused"
            return "已暂停目标进程（0x）；点「恢复正常」或设置其它倍率即可继续"

        self._resume_paused()
        if 0.99 <= factor <= 1.01:
            self._disable_slow()
            self._restore_fast()
            self.mode = "normal"
            return "已恢复到正常速度"

        if strategy == "throttle" and factor > 1:
            raise MemoryError_(
                "线程节流只能慢放（0~1x）；加速请换成「自动」或「计时 API」方案")

        if factor > 1 or strategy in ("timer", "sleep", "tick", "inline"):
            self._disable_slow()
            self._restore_fast()
            self._enable_fast(factor, strategy)
            self.mode = "fast"
            hooked = ", ".join(sorted({p["api"] for p in self._patches}))
            if hooked:
                return (f"已开启{factor:g}x（方案：{strategy}）；已接管计时：{hooked}。"
                        "实际倍率取决于游戏采用的计时方式，关闭后自动还原")
            if self._inline_addr is not None:
                return (f"已开启{factor:g}x（方案：inline Sleep）；"
                        "游戏若主要按帧或服务器时间推进则可能无效果，关闭后自动还原")
            raise MemoryError_(
                f"方案「{strategy}」没有找到可改写的计时入口；"
                "请换用「自动」或「仅 Sleep 等待」后重试")

        self._restore_fast()
        self._enable_slow(factor)
        self.mode = "slow"
        return f"已开启减速（线程占空比 {factor:.2f}x）。关闭后线程会完整恢复"

    def close(self):
        try:
            self._disable_slow()
            self._restore_fast()
            self._resume_paused()
        finally:
            self.session.close()
