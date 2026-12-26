# Live Lyrics Overlay — 直播歌词上屏

Turns the song playing in Soda Music (汽水音乐) into a live lyrics subtitle for streaming: add one OBS browser source and lyrics update line by line. Reads the Windows media session, fetches timed lyrics with fallbacks, caches locally.

**Tech stack:** Python, Windows media session APIs, OBS browser source

**Quick start:** Windows + OBS; double-click `启动歌词上屏.bat`, add browser source `http://127.0.0.1:8770/` (1920x300).

---

> 把电脑汽水音乐正在播的歌，实时变成一条**直播用歌词字幕**。
> OBS 加一个「浏览器源」就能上屏；不用摄像头、不动推流设置。

## 怎么用

1. 双击 `启动歌词上屏.bat`（会自动开浏览器预览 + 最小化一个媒体监听窗口，别关）
2. OBS → 来源 → + → **浏览器**：
   - URL：`http://127.0.0.1:8770/`
   - 宽 1920 高 300（按需）
   - 勾「关闭来源时关闭」（默认即可）
3. 播放汽水音乐，歌词自动逐句刷新

## 工作原理

```
汽水音乐 → Windows 系统媒体会话(歌名/歌手/进度)
        → 汽水自家歌词(首选) → 网易云(次选) → LRCLIB(兜底) → 本地缓存 lyrics_cache/
        → 0.0.0.0:8770  →  OBS 浏览器源 / 手机 App 歌词页
```

- 歌词按秒逐句推，暂停时变暗不消失
- 查过的歌全部缓存本地，第二次 0 网络请求
- 没找到歌词时显示歌名 + 一句说明（不再是空白）

## 首选源：直接读汽水自己的歌词（2026-10-20 打通）

外部歌词库（网易云/酷狗/QQ/LRCLIB）对汽水上的新歌、网络翻唱覆盖很差，
常常整首歌一句都没有。所以改成**直接拿汽水自己的词**，链路是：

```
歌名 → track_id  →  https://www.qishui.com/share/track?track_id=<id>
     → 页面里 SSR 的 lyrics.sentences → 逐字时间轴 → 整句串
```

- **track_id 从哪来**（`qishui_lyrics.py`，两条路，全程本地）：
  1. `%APPDATA%\SodaMusic\LunaStorage\QueueCache` —— `LUNA` 魔数 + gzip，解开就是 JSON，
     每首自带 `track.id`（快，但只覆盖队列里的歌）；
  2. 队列里没有时，扫汽水进程内存：按歌名字节定位，前面几十字节内就是 19 位 track id（慢几秒，但任何在播的歌都能命中）。
- **歌词质量**：分享页给的是 **krc 逐字时间轴**（每个字都有自己的 startMs），
  比普通 LRC 精确，用来算「上一句/当前句/下一句」非常稳。
- **不登录、不签名、不抓包、不破解**：分享页是公开的 SSR 页面，只发歌名对应的 id。
- 分享页里没有词的歌（有些连汽水自己都没上传），自动往下走网易云 → LRCLIB。

## 调样式（URL 参数，改完重新填一次 OBS 源）

| 参数 | 默认 | 说明 |
|---|---|---|
| `size` | 54 | 当前句字号(px)，下一句自动缩小 |
| `color` | ffffff | 副句/歌名颜色 |
| `accent` | f2ca7e | 当前句颜色（金） |
| `bottom` | 60 | 距底部距离(px) |
| `meta` | 1 | 0 = 隐藏歌名歌手行 |

例：`http://127.0.0.1:8770/?size=64&bottom=120&accent=7ec8f2`

## 歌词对不上拍？

浏览器里按 → `http://127.0.0.1:8770/api/offset?ms=-500`（提前 0.5 秒）
`ms=500` 为推后。重启后失效（要常用告诉我做成记忆）。

## 文件

- `lyrics_server.py`：服务（读媒体状态 + 查歌词 + 出页面）
- `qishui_lyrics.py`：汽水歌词源（QueueCache/内存找 track_id → 抓分享页逐字歌词）
- `tools/media_watch.ps1`：常驻读 Windows 媒体会话，写 `_now_playing.txt`
- `tools/media_control.ps1`：上一曲/下一曲/暂停
- `tools/probe_mem.py`：诊断用，查进程内存里有没有某个 track id
- `lyrics_cache/`：歌词缓存（可整目录删，会重新查）
- `_now_playing.txt`：当前播放快照（中间产物）

## 隐私

对外只发**歌名对应的 track_id**（汽水分享页）或**歌名歌手**（网易云/LRCLIB），
不登录、不带账号、不上传播放记录；缓存全部留在本机。

## 局域网访问（2026-10-20 追加）

服务已改为监听 `0.0.0.0:8770`：同一 Wi-Fi 下的手机可以访问 `http://<电脑IP>:8770/`。
配套 App 的「歌词」页连的就是这里（默认 `<your-pc-ip>:8770`，可在页内改）。
首次从别的设备访问时，Windows 防火墙若弹窗，对 Python 选「允许」。
若连不上：查电脑 Wi-Fi 所在网络是否被路由器开了设备隔离（手机→NAS 通、手机→电脑不通 = 电脑被隔离）。

### 署名过滤增强
中英混排署名行（如「制作人Music Producer：xx」「监制Executive Producer：xx」）已过滤：
判定 = 冒号前 ≤24 字符的前缀中含署名关键词（中英合并词表）。改完过滤规则要**清 `lyrics_cache/`**（过滤发生在抓取时，结果会缓存）。

## 播放控制接口（2026-10-20 追加）

`GET /api/control?action=next|prev|toggle`

- 由 `tools/media_control.ps1` 执行：走 Windows SMTC（`TrySkipNextAsync / TrySkipPreviousAsync / TryTogglePlayPauseAsync`），**直接命令当前播放器，不模拟全局媒体键**，不会误伤别的程序。
- 选播放器的规则与监听脚本一致：优先「正在播放」的会话，其次第一个有歌名的（暂停时也能切）。
- 返回 `{"ok":true,"action":"next","result":"OK"}`；`result` 可能是 `NO_SESSION`（没有播放器）/ `REFUSED`（播放器拒绝，如直播流）/ `ERR ...`。
- 单次约 1~2 秒（每次起一个脚本进程 + 一次 WinRT 往返），手机端点击后短暂延迟属正常。

## License

MIT — see [LICENSE](LICENSE).
