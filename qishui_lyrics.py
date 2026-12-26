# -*- coding: utf-8 -*-
"""从汽水音乐本地客户端拿 track_id，再抓汽水分享页的逐字歌词。

链路（全程本地/公开页面，不登录、不签名、不破解）：
    SMTC 歌名 → QueueCache(gzip JSON) 或 进程内存 → track_id
    → https://www.qishui.com/share/track?track_id=<id> → lyrics.sentences
    → [[起始秒, 整句文本], ...]

分享页的歌词是 **逐字时间轴**（每句带 words，每个字有自己的 startMs），
比 LRC 精确，用来做"当前句/上一句/下一句"非常稳。
"""

import ctypes
import ctypes.wintypes as wt
import gzip
import json
import os
import re
import subprocess
import time
import urllib.request

APP_DATA = os.path.join(os.environ.get("APPDATA", ""), "SodaMusic")
QUEUE_CACHE = os.path.join(APP_DATA, "LunaStorage", "QueueCache")

SHARE_URL = "https://www.qishui.com/share/track?track_id=%s"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
}

ID_RE = re.compile(r"(?<!\d)(7\d{18})(?!\d)")
META_WORDS = ("作曲", "作词", "编曲", "混音", "母带", "制作人", "监制", "出品", "发行", "统筹", "吉他", "贝斯", "键盘", "鼓", "和声", "录音", "策划", "企划", "OP", "SP", "词", "曲")
# 版权/声明类整句（不是歌词），整句命中就丢
SKIP_PHRASES = (
    "版权所有",
    "未经许可",
    "请勿使用",
    "纯音乐",
    "没有填词",
    "无歌词",
    "歌词贡献者",
    "滚动歌词",
    "翻译贡献者",
    "本歌曲",
)


def log(msg):
    print("[qishui] %s" % msg, flush=True)


# ---------------------------------------------------------------- track_id

def _read_queue_cache():
    """播放/推荐队列缓存：LUNA 魔数 + gzip。返回 [(id, name, artists), ...]"""
    try:
        with open(QUEUE_CACHE, "rb") as fp:
            raw = fp.read()
        if raw[:4] == b"LUNA":
            raw = gzip.decompress(raw[4:])
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        log("QueueCache 读取失败: %s" % exc)
        return []

    out = []
    for _key, bucket in data.items():
        for item in (bucket or {}).get("playables") or []:
            tr = item.get("track") or {}
            tid = tr.get("id")
            name = tr.get("name") or ""
            if tid and name:
                artists = "/".join(a.get("name", "") for a in (tr.get("artists") or []))
                out.append((str(tid), name, artists))
    return out


def norm(s):
    s = re.sub(r"[（(\[【].*?[）)\]】]", "", s or "")
    s = re.sub(r"[\s·\-—_,，.。!！?？'\"“”‘’]", "", s)
    return s.strip().lower()


def find_in_queue(title, artist=""):
    """在队列缓存里按歌名匹配 track_id（快，但只覆盖队列里的歌）。"""
    want = norm(title)
    if not want:
        return None
    rows = _read_queue_cache()
    exact = [r for r in rows if norm(r[1]) == want]
    if exact and artist:
        same = [r for r in exact if artist in r[2] or r[2] in artist]
        if same:
            return same[0][0]
    if exact:
        return exact[0][0]
    near = [r for r in rows if want in norm(r[1]) or norm(r[1]) in want]
    return near[0][0] if near else None


# ---- 内存兜底 ----------------------------------------------------------

_k32 = ctypes.windll.kernel32
MEM_COMMIT = 0x1000
PAGE_READABLE = (0x02, 0x04, 0x20, 0x40)  # READONLY/READWRITE/EXECUTE_READ/EXECUTE_READWRITE
PAGE_GUARD = 0x100


class _MBI(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_ulonglong),
        ("AllocationBase", ctypes.c_ulonglong),
        ("AllocationProtect", wt.DWORD),
        ("_pad1", wt.DWORD),
        ("RegionSize", ctypes.c_ulonglong),
        ("State", wt.DWORD),
        ("Protect", wt.DWORD),
        ("Type", wt.DWORD),
        ("_pad2", wt.DWORD),
    ]


def _soda_pids():
    out = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq SodaMusic.exe", "/FO", "CSV", "/NH"],
        capture_output=True, text=True, errors="ignore",
        creationflags=0x08000000,
    ).stdout
    ids = []
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 2 and parts[1].isdigit():
            ids.append(int(parts[1]))
    return ids


def find_in_memory(title, budget_mb=900):
    """扫汽水进程内存，按歌名找 near 的 19 位 track id（覆盖任何在播的歌）。"""
    needle = (title or "").encode("utf-8")
    if len(needle) < 4:
        return None
    t0 = time.time()
    for pid in _soda_pids():
        h = _k32.OpenProcess(0x0410, False, pid)  # QUERY_INFORMATION | VM_READ
        if not h:
            continue
        try:
            addr, scanned = 0, 0
            mbi = _MBI()
            while addr < 0x7FFFFFFF0000 and scanned < budget_mb * 1048576:
                if not _k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
                    break
                size = mbi.RegionSize
                readable = (
                    mbi.State == MEM_COMMIT
                    and (mbi.Protect & 0xFF) in PAGE_READABLE
                    and not (mbi.Protect & PAGE_GUARD)
                    and 0 < size <= 128 * 1048576
                )
                if readable:
                    buf = ctypes.create_string_buffer(size)
                    got = ctypes.c_size_t(0)
                    if _k32.ReadProcessMemory(h, ctypes.c_void_p(mbi.BaseAddress), buf,
                                              ctypes.c_size_t(size), ctypes.byref(got)):
                        data = buf.raw[: got.value]
                        scanned += len(data)
                        i = data.find(needle)
                        if i >= 0:
                            # id 就在歌名前面几十字节内（汽水的 track 对象是 id,name,...）
                            win = data[max(0, i - 160): i + 40]
                            ids = ID_RE.findall(win.decode("utf-8", "ignore"))
                            if ids:
                                log("内存命中 %s（扫 %.0fMB，%.1fs）" % (title, scanned / 1048576, time.time() - t0))
                                return ids[-1]
                addr = mbi.BaseAddress + size
        finally:
            _k32.CloseHandle(h)
    log("内存未命中 %s（%.1fs）" % (title, time.time() - t0))
    return None


# ---------------------------------------------------------------- 歌词

def _unescape(s):
    return s.replace('\\"', '"').replace("\\/", "/").replace("\\n", " ").replace("\\\\", "\\")


def _slice_json_array(html, start):
    """从 html[start] 的 '[' 开始，按括号配对切出完整 JSON 数组（跳过字符串内的括号）。"""
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(html)):
        c = html[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                return html[start: i + 1]
    return ""


def fetch_share_lyrics(track_id):
    """抓分享页，返回 [[秒, 整句], ...]；拿不到返回 []。"""
    url = SHARE_URL % track_id
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=15) as resp:
            html = resp.read().decode("utf-8", "ignore")
    except Exception as exc:
        log("分享页请求失败 %s: %s" % (track_id, exc))
        return []

    pos = html.find('"sentences"')
    if pos < 0:
        return []
    bracket = html.find("[", pos)
    if bracket < 0:
        return []
    raw = _slice_json_array(html, bracket)
    if not raw:
        return []
    try:
        sentences = json.loads(raw)
    except Exception as exc:
        log("歌词 JSON 解析失败: %s" % exc)
        return []

    out = []
    for item in sentences:
        if not isinstance(item, dict):
            continue
        text = (item.get("text") or "").strip()
        if not text:
            continue
        if any(p in text for p in SKIP_PHRASES):
            continue
        # 过滤署名行（作曲/作词/制作人…）
        head = re.split(r"[：:]", text)[0]
        if len(head) <= 6 and any(w in head for w in META_WORDS):
            continue
        try:
            ts = round(int(item.get("startMs") or 0) / 1000.0, 2)
        except Exception:
            continue
        out.append([ts, text])

    out.sort(key=lambda x: x[0])
    seen, cleaned = set(), []
    for ts, text in out:
        if (ts, text) in seen:
            continue
        seen.add((ts, text))
        cleaned.append([ts, text])
    return cleaned


def get_lyrics(title, artist="", use_memory=True):
    """对外主函数：歌名+歌手 → 歌词（汽水源）。失败返回 []。"""
    tid = find_in_queue(title, artist)
    if tid:
        log("队列命中 %s → %s" % (title, tid))
    elif use_memory:
        tid = find_in_memory(title)
    if not tid:
        return []

    lines = fetch_share_lyrics(tid)
    if lines:
        log("汽水歌词 %s · %d 句" % (title, len(lines)))
    return lines


if __name__ == "__main__":
    import sys

    t = sys.argv[1] if len(sys.argv) > 1 else "这世界那么多人"
    a = sys.argv[2] if len(sys.argv) > 2 else ""
    ls = get_lyrics(t, a)
    print("lines:", len(ls))
    for ts, txt in ls[:12]:
        print("  %6.2fs  %s" % (ts, txt))
