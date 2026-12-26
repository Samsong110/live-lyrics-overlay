import json
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request
import ctypes

from PIL import Image, ImageGrab
import win32gui
import win32ui


WORK_DIR = os.path.dirname(os.path.abspath(__file__))
OCR_SCRIPT = os.path.join(WORK_DIR, "ocr_live.ps1")
MEDIA_SCRIPT = os.path.join(WORK_DIR, "media_status.ps1")
CAPTURE_PATH = os.path.join(WORK_DIR, "lyrics_live.png")
OCR_PATH = os.path.join(WORK_DIR, "lyrics_ocr.png")
LOG_PATH = os.path.join(WORK_DIR, "lyrics_bridge.log")
DISPLAY_URL = "http://127.0.0.1:8003/xiaozhi/display/"
STATUS_URL = "http://127.0.0.1:8003/xiaozhi/display/status"
PANEL_URL = "http://127.0.0.1:8004/text"

SCAN_INTERVAL = 0.7
OCR_RETRY_SECONDS = 6.0
STATUS_RETRY_SECONDS = 2.0
STATE_FETCH_SECONDS = 1.0
MIN_TEXT_LENGTH = 2
LYRICS_CACHE = {}


def log(msg):
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(LOG_PATH, "a", encoding="utf-8") as fp:
        fp.write(line + "\n")


def find_lyrics_window(cached=None):
    if cached:
        try:
            if win32gui.IsWindow(cached) and "歌词" in win32gui.GetWindowText(cached):
                return cached
        except Exception:
            pass
    try:
        out = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "(Get-Process SodaMusic -ErrorAction SilentlyContinue | "
                "Where-Object { $_.MainWindowTitle -match '歌词' } | "
                "Select-Object -First 1 -ExpandProperty MainWindowHandle)",
            ],
            capture_output=True,
            text=True,
            timeout=6,
        ).stdout.strip()
    except Exception:
        return None
    try:
        value = int(out)
    except ValueError:
        return None
    return value if value else None


def has_content(img):
    gray = img.convert("L")
    return gray.getextrema()[1] >= 8


def capture_printwindow(hwnd):
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    width = max(1, right - left)
    height = max(1, bottom - top)
    hwnd_dc = win32gui.GetWindowDC(hwnd)
    mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
    save_dc = mfc_dc.CreateCompatibleDC()
    bitmap = win32ui.CreateBitmap()
    bitmap.CreateCompatibleBitmap(mfc_dc, width, height)
    save_dc.SelectObject(bitmap)
    result = ctypes.windll.user32.PrintWindow(hwnd, save_dc.GetSafeHdc(), 2)
    if not result:
        result = ctypes.windll.user32.PrintWindow(hwnd, save_dc.GetSafeHdc(), 0)
    info = bitmap.GetInfo()
    bits = bitmap.GetBitmapBits(True)
    img = Image.frombuffer(
        "RGB",
        (info["bmWidth"], info["bmHeight"]),
        bits,
        "raw",
        "BGRX",
        0,
        1,
    ).copy()
    win32gui.DeleteObject(bitmap.GetHandle())
    save_dc.DeleteDC()
    mfc_dc.DeleteDC()
    win32gui.ReleaseDC(hwnd, hwnd_dc)
    return img


def capture_window(hwnd):
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    img = None
    try:
        img = capture_printwindow(hwnd)
    except Exception:
        img = None
    if img is None or not has_content(img):
        try:
            img = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
        except Exception:
            img = None
    img.save(CAPTURE_PATH, "PNG")
    return img


def ocr_prepare(img):
    prepared = img.convert("RGB").resize(
        (img.width * 2, img.height * 2), Image.LANCZOS
    )
    prepared.save(OCR_PATH, "PNG")
    return prepared


def fingerprint(img):
    return list(img.convert("L").resize((32, 16)).getdata())


def fingerprint_diff(a, b):
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def run_ocr_on_path(path):
    proc = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            OCR_SCRIPT,
            "-ImagePath",
            path,
        ],
        capture_output=True,
        timeout=30,
    )
    out = proc.stdout.decode("utf-8", errors="replace")
    lines = []
    for raw in out.splitlines():
        parts = raw.split("\t")
        if len(parts) != 5:
            continue
        text = parts[0].strip()
        try:
            x0 = int(parts[1])
            y0 = int(parts[2])
            x1 = int(parts[3])
            y1 = int(parts[4])
        except ValueError:
            continue
        if len(text) >= MIN_TEXT_LENGTH and x1 > x0 and y1 > y0:
            lines.append((text, (x0, y0, x1, y1)))
    return lines


def run_ocr():
    return run_ocr_on_path(OCR_PATH)


def pick_active_line(lines, img):
    gray = img.convert("L")
    best = None
    for text, box in lines:
        x0, y0, x1, y1 = box
        x0 = max(0, min(x0, gray.width - 1))
        y0 = max(0, min(y0, gray.height - 1))
        x1 = max(x0 + 1, min(x1, gray.width))
        y1 = max(y0 + 1, min(y1, gray.height))
        pixels = list(gray.crop((x0, y0, x1, y1)).getdata())
        brightness = sum(pixels) / len(pixels) if pixels else 0.0
        if best is None:
            best = (text, brightness, y0)
        elif brightness > best[1] + 0.5:
            best = (text, brightness, y0)
        elif abs(brightness - best[1]) <= 0.5 and y0 > best[2]:
            best = (text, brightness, y0)
    return best


def push_text(text):
    ok = False
    payload = json.dumps({"text": text}, ensure_ascii=False).encode("utf-8")
    for url in (DISPLAY_URL, PANEL_URL):
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=6) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                if bool(body.get("ok")):
                    ok = True
        except Exception:
            continue
    return ok


def get_display_state():
    try:
        req = urllib.request.Request(STATUS_URL)
        with urllib.request.urlopen(req, timeout=4) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def get_media():
    proc = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            MEDIA_SCRIPT,
        ],
        capture_output=True,
        timeout=12,
    )
    out = proc.stdout.decode("utf-8", errors="replace")
    for raw in out.splitlines():
        parts = raw.split("\t")
        if len(parts) < 2:
            continue
        app = parts[0].strip()
        status = parts[1].strip().lower()
        if (
            "soda" in app.lower() or "汽水" in app or "音乐" in app
        ) and status in ("playing", "paused", "stopped"):
            title = parts[2].strip() if len(parts) > 2 else ""
            artist = parts[3].strip() if len(parts) > 3 else ""
            try:
                position = float(parts[4]) if len(parts) > 4 else 0.0
            except ValueError:
                position = 0.0
            try:
                duration = float(parts[5]) if len(parts) > 5 else 0.0
            except ValueError:
                duration = 0.0
            return {
                "app": app,
                "status": status,
                "title": title,
                "artist": artist,
                "position": position,
                "duration": duration,
            }
    return None


def fetch_lrc(title, artist):
    if not title:
        return None
    key = (title, artist)
    if key in LYRICS_CACHE:
        return LYRICS_CACHE[key]
    params = {"track_name": title, "artist_name": artist}
    url = "https://lrclib.net/api/search?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "CodexLyricsBridge/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            results = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    lrc = None
    if isinstance(results, list):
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
                score = 3
            elif want and (want in name or name in want):
                score = 2
            if score > best_score:
                best = synced
                best_score = score
        if best:
            lrc = parse_lrc(best)
    LYRICS_CACHE[key] = lrc
    return lrc


def parse_lrc(text):
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        match = re.match(r"\[(\d+):(\d+)(?:[.:](\d+))?]", line)
        if not match:
            continue
        minutes = int(match.group(1))
        seconds = int(match.group(2))
        frac = match.group(3) or ""
        frac = (frac + "00")[:2]
        timestamp = minutes * 60 + seconds + int(frac) / 100.0
        content = line[match.end():].strip()
        if content:
            lines.append((round(timestamp, 2), content))
    return lines


def pick_lrc_line(lrc, position):
    current = None
    for timestamp, text in lrc:
        if timestamp <= position:
            current = text
        else:
            break
    return current


def status_label(status):
    if status == "playing":
        return "播放 "
    if status == "paused" or status == "stopped":
        return "暂停 "
    return ""


def main():
    log("歌词桥接服务启动")
    last_pushed = ""
    media = None
    media_status = None
    last_title = None
    last_status_check = 0.0
    last_state_fetch = 0.0
    last_offline_log = 0.0
    last_failed_log = 0.0
    last_chat_notify = None
    display_state = {}
    last_fp = None
    last_ocr = 0.0
    window = None
    pos_base = 0.0
    pos_last_time = None
    track_key = None

    while True:
        now = time.time()
        if now - last_status_check >= STATUS_RETRY_SECONDS:
            media = get_media()
            media_status = media.get("status") if media else None
            last_status_check = now
        if now - last_state_fetch >= STATE_FETCH_SECONDS:
            display_state = get_display_state() or {}
            last_state_fetch = now
        connected = bool(display_state.get("connected"))
        chatting = bool(display_state.get("chatting"))

        if not connected:
            if now - last_offline_log >= 30:
                log("设备不在线，暂停歌词推送")
                last_offline_log = now
            if last_chat_notify != "offline":
                if last_chat_notify == "chat":
                    log("设备掉线，歌词暂时无法上屏")
                last_chat_notify = "offline"
            last_fp = None
            time.sleep(SCAN_INTERVAL)
            continue

        if chatting and last_chat_notify != "chat":
            log("语音对话中，暂停歌词推送")
            last_chat_notify = "chat"
        elif not chatting and last_chat_notify == "chat":
            log("语音对话结束，恢复歌词推送")
            last_chat_notify = "idle"
            last_pushed = ""

        now_key = (media.get("title"), media.get("artist")) if media else None
        if media_status == "playing":
            smtc_pos = media.get("position", 0.0) if media else 0.0
            duration = media.get("duration", 0.0) if media else 0.0
            if now_key != track_key:
                track_key = now_key
                pos_base = 0.0
                pos_last_time = now
            elif pos_last_time is None:
                pos_last_time = now
            else:
                if smtc_pos > pos_base + 2.0:
                    pos_base = smtc_pos
                    pos_last_time = now
                else:
                    pos_base += now - pos_last_time
                    pos_last_time = now
            if duration and pos_base > duration + 3.0:
                pos_base = 0.0
                pos_last_time = now
        else:
            pos_last_time = None

        lib_matched = False
        lib_line = None
        if media and media.get("title") and media_status in ("playing", "paused"):
            lrc = fetch_lrc(media["title"], media.get("artist", ""))
            if lrc:
                lib_matched = True
                if media_status == "playing":
                    lib_line = pick_lrc_line(lrc, pos_base)
            if media["title"] != last_title:
                if lrc:
                    log(f"歌词库匹配: {media['title']} {media.get('artist', '')}")
                else:
                    log(f"歌词库未匹配，使用识别兜底: {media['title']} {media.get('artist', '')}")
                last_title = media["title"]
        if lib_matched:
            if lib_line and not chatting:
                text = status_label(media_status) + lib_line
                if text != last_pushed:
                    ok = push_text(text)
                    if ok:
                        last_pushed = text
                        log(f"推送成功: {text}")
                    elif now - last_failed_log >= 30:
                        log(f"推送失败: {text}")
                        last_failed_log = now
            time.sleep(SCAN_INTERVAL)
            continue

        window = find_lyrics_window(window)
        if window is None:
            label = status_label(media_status)
            text = (label + "等待歌词窗口").strip() if label else "等待汽水音乐歌词窗口"
            if not chatting and last_pushed != text and push_text(text):
                last_pushed = text
                log(f"已推送: {text}")
            last_fp = None
            time.sleep(SCAN_INTERVAL)
            continue

        try:
            img = capture_window(window)
        except Exception as exc:
            log(f"截图失败: {exc}")
            time.sleep(SCAN_INTERVAL)
            continue

        fp = fingerprint(img)
        change = 999.0 if last_fp is None else fingerprint_diff(last_fp, fp)
        last_fp = fp
        if change < 1.5 and now - last_ocr < OCR_RETRY_SECONDS:
            time.sleep(SCAN_INTERVAL)
            continue

        last_ocr = now
        try:
            ocr_prepare(img)
            ocr_lines = run_ocr()
        except Exception as exc:
            log(f"OCR失败: {exc}")
            time.sleep(SCAN_INTERVAL)
            continue

        picked = pick_active_line(ocr_lines, img)
        if picked is None:
            text = (status_label(media_status) + "未识别到歌词").strip()
            if not chatting and last_pushed != text and push_text(text):
                last_pushed = text
                log(f"已推送: {text}")
            time.sleep(SCAN_INTERVAL)
            continue

        lyric = picked[0]
        text = (status_label(media_status) + lyric).strip()
        if not chatting and text != last_pushed:
            ok = push_text(text)
            if ok:
                last_pushed = text
                log(f"推送成功: {text}")
            elif now - last_failed_log >= 30:
                log(f"推送失败: {text}")
                last_failed_log = now
        time.sleep(SCAN_INTERVAL)


if __name__ == "__main__":
    main()
