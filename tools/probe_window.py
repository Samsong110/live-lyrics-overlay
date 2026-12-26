# -*- coding: utf-8 -*-
"""探测汽水音乐所有顶层窗口（含隐藏/分层窗口），并可选截图。系统 Python310 运行。"""
import ctypes
import ctypes.wintypes as wt
import sys

user32 = ctypes.windll.user32

EnumWindows = user32.EnumWindows
EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)

results = []


def _title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _class(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _pid(hwnd):
    p = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
    return p.value


def _cb(hwnd, lparam):
    t = _title(hwnd)
    c = _class(hwnd)
    pid = _pid(hwnd)
    if not t and "Soda" not in c and "Chrome" not in c and "Electron" not in c:
        return True
    r = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    visible = bool(user32.IsWindowVisible(hwnd))
    results.append((hwnd, pid, visible, t, c, r.left, r.top, r.right - r.left, r.bottom - r.top))
    return True


EnumWindows(EnumWindowsProc(_cb), 0)

for hwnd, pid, vis, t, c, x, y, w, h in results:
    if not t:
        continue
    print("hwnd=%d pid=%d vis=%d [%dx%d @%d,%d] class=%s title=%r" % (hwnd, pid, vis, w, h, x, y, c, t))

if "--shot" in sys.argv:
    target = None
    for hwnd, pid, vis, t, c, x, y, w, h in results:
        if vis and "汽水" in t and w > 400:
            target = (hwnd, x, y, w, h)
            break
    if not target:
        print("NO_TARGET")
        sys.exit(2)
    hwnd, x, y, w, h = target
    user32.SetForegroundWindow(hwnd)
    import time

    time.sleep(0.9)
    from PIL import ImageGrab

    img = ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True)
    out = sys.argv[sys.argv.index("--shot") + 1]
    img.save(out)
    print("SHOT", out, img.size)
