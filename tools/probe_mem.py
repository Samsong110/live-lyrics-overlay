# -*- coding: utf-8 -*-
"""在 SodaMusic 进程内存里找指定字符串（验证 track_id 是否可读）。系统 Python310。"""
import ctypes
import ctypes.wintypes as wt
import sys

k32 = ctypes.windll.kernel32

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
MEM_COMMIT = 0x1000
PAGE_READABLE = (0x02, 0x04, 0x20, 0x40, 0x08)  # READONLY, READWRITE, EXECUTE_READ, EXECUTE_READWRITE, WRITECOPY
PAGE_GUARD = 0x100
PAGE_NOACCESS = 0x01


class MEMORY_BASIC_INFORMATION64(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_ulonglong),
        ("AllocationBase", ctypes.c_ulonglong),
        ("AllocationProtect", wt.DWORD),
        ("__alignment1", wt.DWORD),
        ("RegionSize", ctypes.c_ulonglong),
        ("State", wt.DWORD),
        ("Protect", wt.DWORD),
        ("Type", wt.DWORD),
        ("__alignment2", wt.DWORD),
    ]


def pids_of(name):
    import subprocess

    out = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq %s" % name, "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        errors="ignore",
    ).stdout
    ids = []
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 2 and parts[1].isdigit():
            ids.append(int(parts[1]))
    return ids


def scan(pid, needles, max_region=64 * 1024 * 1024):
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        return None, "OpenProcess failed err=%d" % k32.GetLastError()
    found = {}
    addr = 0
    mbi = MEMORY_BASIC_INFORMATION64()
    scanned = 0
    while addr < 0x7FFFFFFFFFFF:
        got = k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi))
        if not got:
            break
        if (
            mbi.State == MEM_COMMIT
            and (mbi.Protect & 0xFF) in PAGE_READABLE
            and not (mbi.Protect & PAGE_GUARD)
            and mbi.RegionSize <= max_region
        ):
            buf = ctypes.create_string_buffer(mbi.RegionSize)
            read = ctypes.c_size_t(0)
            ok = k32.ReadProcessMemory(
                h, ctypes.c_void_p(mbi.BaseAddress), buf, ctypes.c_size_t(mbi.RegionSize), ctypes.byref(read)
            )
            if ok:
                data = buf.raw[: read.value]
                scanned += len(data)
                for n in needles:
                    if n in found:
                        continue
                    i = data.find(n)
                    if i >= 0:
                        ctx = data[max(0, i - 120) : i + 200]
                        found[n] = (mbi.BaseAddress + i, ctx)
        addr = mbi.BaseAddress + mbi.RegionSize
    k32.CloseHandle(h)
    return (found, scanned), None


if __name__ == "__main__":
    needles = [x.encode() for x in sys.argv[1:]] or [b"7684094841009768486"]
    pids = pids_of("SodaMusic.exe")
    print("pids:", pids)
    for pid in pids:
        res, err = scan(pid, needles)
        if err:
            print("pid %d: %s" % (pid, err))
            continue
        found, scanned = res
        print("pid %d: scanned %.1f MB, hits %d/%d" % (pid, scanned / 1048576, len(found), len(needles)))
        for n, (addr, ctx) in found.items():
            txt = ctx.decode("utf-8", "ignore").replace("\x00", " ")
            print("   HIT", n.decode(), "at 0x%x" % addr)
            print("      ", " ".join(txt.split())[:220])
        if found:
            break
