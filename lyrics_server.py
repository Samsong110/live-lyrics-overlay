import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

BASE = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(BASE, "lyrics_cache")
WATCHER = os.path.join(BASE, "tools", "media_watch.ps1")
CONTROL = os.path.join(BASE, "tools", "media_control.ps1")
PORT = int(os.environ.get("LYRICS_PORT", "8770"))

# 汽水音乐自己的歌词（逐字时间轴，首选源）
try:
    import qishui_lyrics
except Exception as _exc:  # 缺文件也不影响其它源
    qishui_lyrics = None
    print("qishui_lyrics 不可用:", _exc)

os.makedirs(CACHE_DIR, exist_ok=True)

LOCK = threading.Lock()
STATE = {
    "app": "",
    "status": "",
    "title": "",
    "artist": "",
    "pos": 0.0,
    "dur": 0.0,
    "stamp": 0.0,
}
OFFSET_MS = 0
LYRICS = {"key": None, "lines": [], "loading": False, "plain": ""}


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def clean_title(title):
    t = title
    t = re.sub(r"[（(\[【][^）)\]】]*(?:cover|翻自|翻唱|live|版|remix|伴奏|片段)[^）)\]】]*[）)\]】]", "", t, flags=re.I)
    t = re.sub(r"[（(].*?[）)]", "", t)
    t = re.sub(r"[\[【].*?[\]】]", "", t)
    t = re.sub(r"\s+", " ", t).strip(" -—·")
    return t or title


def media_key(title, artist):
    return f"{title.strip()}||{artist.strip()}"


def cache_path(key):
    safe = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff]+", "_", key)[:120]
    return os.path.join(CACHE_DIR, safe + ".json")


def lrclib_search(track, artist):
    params = {"track_name": track}
    if artist:
        params["artist_name"] = artist
    url = "https://lrclib.net/api/search?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "XiaoxianLyricsOverlay/1.0"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data if isinstance(data, list) else []


NETEASE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "Referer": "https://music.163.com/",
    "Cookie": "appver=8.7.01",
}

META_LINE = re.compile(
    r"^\s*(OP\s*/\s*SP|作词|作曲|编曲|制作人|监制|出品|发行|录音|混音|母带|吉他|贝斯|鼓|键盘|和声|弦乐|统筹|策划|词|曲|OP|SP)\s*[:：]"
)

# 署名关键词（英文/中英混排），只用于「短前缀 + 冒号」的判定
META_WORDS_EN = re.compile(
    r"作词|作曲|编曲|制作|监制|出品|发行|录音|混音|母带|吉他|贝斯|鼓|键盘|和声|弦乐|统筹|策划|题字|文案|封面|词|曲|OP|SP|"
    r"producer|lyric|compos|arrang|mixing|mix|mastering|recording|guitar|bass|drum|piano|keyboard|chorus|strings|vocal|music|a&r",
    re.IGNORECASE,
)


def norm_name(s):
    s = re.sub(r"[（(\[【].*?[）)\]】]", "", s)
    s = re.sub(r"[\s·\-—_,，.。!！?？'\"“”‘’]", "", s)
    return s.strip().lower()


def netease_search(keyword):
    url = "https://music.163.com/api/search/get/web?" + urllib.parse.urlencode(
        {"s": keyword, "type": 1, "offset": 0, "limit": 10}
    )
    req = urllib.request.Request(url, headers=NETEASE_HEADERS)
    with urllib.request.urlopen(req, timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    songs = ((data.get("result") or {}).get("songs")) or []
    return songs


# 版权/声明类整句（不是歌词），整句命中就丢
SKIP_PHRASES = (
    "版权所有", "未经许可", "请勿使用", "纯音乐", "没有填词", "无歌词",
    "歌词贡献者", "滚动歌词", "翻译贡献者", "本歌曲",
)


def is_meta_line(content):
    if META_LINE.match(content):
        return True
    # 版权/声明类整句（「版权所有未经许可请勿使用」这类，不是歌词）
    if any(p in content for p in SKIP_PHRASES):
        return True
    if re.match(r"^\s*[【\[].*[】\]]\s*$", content):
        return True
    # 署名行（中英混排也覆盖，如「制作人Music Producer：郑浩」「监制Executive Producer：xx」）：
    # 冒号前是较短前缀，且含署名关键词
    m = re.match(r"^\s*([^：:]{1,24})\s*[:：]", content)
    if m and META_WORDS_EN.search(m.group(1)):
        return True
    if re.match(r"^\s*[^：:]{1,10}\s*[:：]\s*\S", content):
        return True
    return False


def netease_lyrics(title, artist, dur=None):
    base = norm_name(title)
    clean = clean_title(title)
    songs = []
    for keyword in (f"{clean} {artist}".strip(), clean, title):
        if not keyword:
            continue
        try:
            songs = netease_search(keyword)
        except Exception as exc:
            log(f"网易云检索失败 {keyword}: {exc}")
            continue
        if songs:
            break
    if not songs:
        return []

    scored = []
    for song in songs:
        name = norm_name(song.get("name") or "")
        artists = " ".join(a.get("name", "") for a in (song.get("artists") or []))
        score = 0
        if name == base:
            score += 6
        elif base and (base in name or name in base):
            score += 3
        if artist and artist in artists:
            score += 4
        elif artist and any(a and a in artist for a in artists.split()):
            score += 2
        # 时长是最可靠的判据：汽水上常见同名翻唱，靠时长挑到同一版本
        if dur:
            d = (song.get("duration") or 0) / 1000.0
            if d > 1:
                diff = abs(d - dur)
                if diff <= 2:
                    score += 5
                elif diff <= 6:
                    score += 3
                elif diff <= 15:
                    score += 1
                elif diff > 30:
                    score -= 4
        album = (song.get("album") or {}).get("name", "")
        if album and ("伴奏" in album or "off vocal" in album.lower()):
            score -= 6
        if score >= 6:
            scored.append((score, song))

    if not scored:
        return []
    scored.sort(key=lambda x: -x[0])

    # 同名歌可能好几个版本，逐个试，取第一个真正有词的
    for score, song in scored[:3]:
        try:
            url = (
                "https://music.163.com/api/song/lyric?"
                + urllib.parse.urlencode({"id": song["id"], "lv": -1, "kv": -1, "tv": -1})
            )
            req = urllib.request.Request(url, headers=NETEASE_HEADERS)
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            lrc = ((data.get("lrc") or {}).get("lyric")) or ""
        except Exception as exc:
            log(f"网易云歌词失败: {exc}")
            continue
        out = [x for x in parse_lrc(lrc) if not is_meta_line(x[1])]
        if len(out) >= 5:
            log(
                "网易云命中: %s / %s · %d行（score=%d）"
                % (song.get("name"), ",".join(a.get("name", "") for a in song.get("artists") or []), len(out), score)
            )
            return out
    return []


def pick_best(results, title):
    want = title.strip().lower()
    best = None
    best_score = -1
    for item in results:
        if not isinstance(item, dict):
            continue
        synced = item.get("syncedLyrics")
        if not synced:
            continue
        name = (item.get("trackName") or "").strip().lower()
        score = 0
        if name == want:
            score = 10
        elif want and want in name:
            score = 6
        elif want and name and name in want:
            score = 4
        if item.get("duration"):
            score += 1
        if score > best_score:
            best_score = score
            best = synced
    return best


def parse_lrc(text):
    out = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        match = re.match(r"\[(\d+):(\d+)(?:[.:](\d+))?\]", line)
        if not match:
            continue
        minutes = int(match.group(1))
        seconds = int(match.group(2))
        frac = (match.group(3) or "")
        frac = (frac + "00")[:2]
        ts = minutes * 60 + seconds + int(frac) / 100.0
        content = line[match.end():].strip()
        content = re.sub(r"^[（(].*?[）)]$", "", content).strip()
        if content:
            out.append([round(ts, 2), content])
    out.sort(key=lambda x: x[0])
    return out


def fetch_lyrics(key, title, artist, dur=None):
    path = cache_path(key)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fp:
                cached = json.load(fp)
            if cached:
                return cached
        except Exception:
            pass

    lines = []
    for source in ("qishui", "netease", "lrclib"):
        try:
            if source == "qishui":
                if qishui_lyrics is None:
                    continue
                lines = qishui_lyrics.get_lyrics(title, artist)
            elif source == "netease":
                lines = netease_lyrics(title, artist, dur)
            else:
                base = clean_title(title)
                for track, art in ((title, artist), (base, artist), (base, "")):
                    if not track:
                        continue
                    picked = pick_best(lrclib_search(track, art), base)
                    if picked:
                        lines = [x for x in parse_lrc(picked) if not is_meta_line(x[1])]
                        break
        except Exception as exc:
            log(f"{source} 出错: {exc}")
        if lines:
            log(f"歌词来源 {source}: {title} / {artist} · {len(lines)} 行")
            break

    if lines:
        with open(path, "w", encoding="utf-8") as fp:
            json.dump(lines, fp, ensure_ascii=False)
    else:
        # 空结果不入缓存：换歌回来可以重试（源站偶发失败时不会永久锁死）
        log(f"没找到歌词: {title} / {artist}")
    return lines


def lyrics_worker():
    while True:
        with LOCK:
            key = media_key(STATE["title"], STATE["artist"]) if STATE["title"] not in ("", "-") else None
        if key and key != LYRICS["key"] and not LYRICS["loading"]:
            LYRICS["loading"] = True
            LYRICS["key"] = key
            LYRICS["lines"] = []
            title, artist, dur = STATE["title"], STATE["artist"], STATE["dur"]
            def run(k=key, t=title, a=artist, d=dur):
                try:
                    lines = fetch_lyrics(k, t, a, d)
                except Exception as exc:
                    log(f"取歌词异常: {exc}")
                    lines = []
                with LOCK:
                    if LYRICS["key"] == k:
                        LYRICS["lines"] = lines
                    LYRICS["loading"] = False
            threading.Thread(target=run, daemon=True).start()
        time.sleep(0.3)


STATE_FILE = os.path.join(BASE, "_now_playing.txt")


def watcher_worker():
    warned = False
    while True:
        try:
            age = time.time() - os.path.getmtime(STATE_FILE)
            with open(STATE_FILE, "r", encoding="utf-8", errors="replace") as fp:
                line = fp.read().strip()
            parts = line.split("\t")
            if len(parts) >= 6 and age < 5:
                app, status, title, artist = parts[0], parts[1], parts[2], parts[3]
                try:
                    pos = float(parts[4])
                    dur = float(parts[5])
                except ValueError:
                    pos, dur = 0.0, 0.0
                with LOCK:
                    same = (title == STATE["title"] and status == STATE["status"])
                    # 汽水音乐的 SMTC 进度上报是稀疏的：进度没跳变就本地续走，跳变了才重新对表
                    if same and status == "playing" and STATE["stamp"] > 0 and abs(pos - STATE["pos"]) <= 1.5:
                        STATE.update(app=app, title=title, artist=artist, dur=dur)
                    else:
                        STATE.update(app=app, status=status, title=title, artist=artist,
                                     pos=pos, dur=dur, stamp=time.time())
                warned = False
            elif age >= 5 and not warned:
                log("媒体监听无输出（是否没启动 media_watch.ps1？）")
                warned = True
        except FileNotFoundError:
            if not warned:
                log("还没收到播放信息，等待媒体监听写入 _now_playing.txt")
                warned = True
        except Exception:
            pass
        time.sleep(0.25)


def current_index(lines, pos):
    lo, hi, idx = 0, len(lines) - 1, -1
    while lo <= hi:
        mid = (lo + hi) // 2
        if lines[mid][0] <= pos:
            idx = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return idx


def build_state():
    with LOCK:
        status = STATE["status"]
        title = STATE["title"]
        artist = STATE["artist"]
        app = STATE["app"]
        base = STATE["pos"]
        dur = STATE["dur"]
        stamp = STATE["stamp"]
        playing = status == "playing"
        pos = base
        if playing and stamp:
            pos = base + (time.time() - stamp)
        if dur and pos > dur:
            pos = dur
        lines = list(LYRICS["lines"])
        loading = LYRICS["loading"]
    pos = max(0.0, pos + OFFSET_MS / 1000.0)
    payload = {
        "app": app,
        "title": "" if title == "-" else clean_title(title),
        "artist": "" if artist == "-" else artist,
        "status": status,
        "pos": round(pos, 2),
        "dur": dur,
        "hasLyrics": bool(lines),
        "loading": loading,
        "prev": "",
        "line": "",
        "next": "",
        "nextAt": 0,
    }
    if lines:
        idx = current_index(lines, pos)
        if idx >= 0:
            payload["line"] = lines[idx][1]
            if idx > 0:
                payload["prev"] = lines[idx - 1][1]
            if idx + 1 < len(lines):
                payload["next"] = lines[idx + 1][1]
                payload["nextAt"] = lines[idx + 1][0]
        else:
            payload["next"] = lines[0][1] if lines else ""
            payload["nextAt"] = lines[0][0] if lines else 0
    return payload


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        return

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        if path == "/api/state":
            self._send(200, json.dumps(build_state(), ensure_ascii=False))
            return
        if path == "/api/control":
            action = (query.get("action", [""])[0] or "").lower()
            if action not in ("next", "prev", "toggle"):
                self._send(400, json.dumps({"ok": False, "error": "bad action"}))
                return
            try:
                proc = subprocess.run(
                    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                     "-File", CONTROL, "-Action", action,
                     "-LogFile", os.path.join(BASE, "_ps_control.log")],
                    capture_output=True, text=True, timeout=15,
                    creationflags=0x08000000,
                )
                text = (proc.stdout or "").strip()
                ok = text == "OK"
                log(f"播放控制 {action}: {text or (proc.stderr or '').strip()[:60]}")
                self._send(200, json.dumps({"ok": ok, "action": action, "result": text}))
            except Exception as exc:
                log(f"播放控制失败 {action}: {exc}")
                self._send(500, json.dumps({"ok": False, "error": str(exc)}))
            return
        if path == "/api/offset":
            global OFFSET_MS
            try:
                value = int(query.get("ms", ["0"])[0])
            except ValueError:
                value = 0
            with LOCK:
                pass
            OFFSET_MS = value
            self._send(200, json.dumps({"ok": True, "offset": OFFSET_MS}))
            return
        if path in ("/", "/index.html"):
            self._send(200, PAGE, "text/html; charset=utf-8")
            return
        self._send(404, json.dumps({"ok": False}))


PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>歌词上屏</title>
<style>
  html, body { margin:0; padding:0; background:transparent; overflow:hidden; }
  body {
    font-family: "Source Han Sans SC", "Microsoft YaHei", "PingFang SC", sans-serif;
    height:100vh;
    display:flex;
    align-items:flex-end;
    justify-content:center;
    padding-bottom: var(--bottom, 60px);
    box-sizing:border-box;
  }
  #wrap { text-align:center; max-width:92vw; }
  .line {
    font-weight:800;
    letter-spacing: 2px;
    line-height:1.35;
    color: var(--fg, #ffffff);
    text-shadow:
      0 0 2px rgba(0,0,0,.95),
      0 0 6px rgba(0,0,0,.85),
      0 3px 14px rgba(0,0,0,.85),
      1px 1px 0 rgba(0,0,0,.9),
      -1px -1px 0 rgba(0,0,0,.9),
      1px -1px 0 rgba(0,0,0,.9),
      -1px 1px 0 rgba(0,0,0,.9);
    white-space:pre-wrap;
  }
  #cur { font-size: var(--size, 54px); color: var(--accent, #f2ca7e); }
  #nxt { font-size: calc(var(--size, 54px) * .62); opacity:.72; margin-top:10px; color: var(--fg, #ffffff); }
  #meta {
    margin-top:16px; font-size: calc(var(--size, 54px) * .3); font-weight:600;
    color: var(--fg, #ffffff); opacity:.55; letter-spacing:1px;
    text-shadow: 0 0 6px rgba(0,0,0,.9);
  }
  #cur.idle { color: var(--fg, #ffffff); opacity:.0; }
  .fade { transition: opacity .18s ease; }
</style>
</head>
<body>
<div id="wrap">
  <div id="cur" class="line fade"></div>
  <div id="nxt" class="line fade"></div>
  <div id="meta"></div>
</div>
<script>
const q = new URLSearchParams(location.search);
const root = document.documentElement;
if (q.get('size')) root.style.setProperty('--size', q.get('size') + 'px');
if (q.get('color')) root.style.setProperty('--fg', '#' + q.get('color').replace('#',''));
if (q.get('accent')) root.style.setProperty('--accent', '#' + q.get('accent').replace('#',''));
if (q.get('bottom')) root.style.setProperty('--bottom', q.get('bottom') + 'px');
const showMeta = q.get('meta') !== '0';
const elCur = document.getElementById('cur');
const elNxt = document.getElementById('nxt');
const elMeta = document.getElementById('meta');
let last = {key:'', next:'', title:'', status:''};

async function tick(){
  try {
    const r = await fetch('/api/state', {cache:'no-store'});
    const s = await r.json();
    const key = s.line + '|' + s.title;
    if (key !== last.key) {
      elCur.textContent = s.line || s.title || '';
      elCur.classList.toggle('idle', !s.line && !s.title);
      last.key = key;
    }
    if (s.next !== last.next) {
      elNxt.textContent = s.next || '';
      last.next = s.next;
    }
    const metaText = showMeta && s.title ? (s.artist ? s.title + ' · ' + s.artist : s.title) : '';
    if (metaText !== last.title) { elMeta.textContent = metaText; last.title = metaText; }
    const paused = s.status === 'paused';
    elCur.style.filter = paused ? 'grayscale(.6) opacity(.75)' : 'none';
  } catch(e) {}
  setTimeout(tick, 180);
}
tick();
</script>
</body>
</html>
"""


def main():
    log(f"歌词上屏服务启动 http://127.0.0.1:{PORT}/ （局域网可访问，手机 App 用）")
    threading.Thread(target=watcher_worker, daemon=True).start()
    threading.Thread(target=lyrics_worker, daemon=True).start()
    try:
        # 0.0.0.0：允许手机（同局域网）连，App 里那页「歌词」就是连这里
        server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    except OSError:
        log(f"端口 {PORT} 被占用，可能已在运行。浏览器打开 http://127.0.0.1:{PORT}/ 即可")
        time.sleep(3)
        return
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
