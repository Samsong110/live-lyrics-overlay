# 小智歌词桥

把电脑汽水音乐的歌词实时推送到小智设备屏幕（128x64 OLED），语音对话期间自动暂停推送。

## 工作方式

- 优先走歌词库：读取系统当前播放歌曲的歌名、歌手和播放进度，从 LRCLIB 匹配同步歌词，按秒逐句推送。
- 匹配不到时自动退回抓屏识别：抓取汽水音乐桌面歌词窗口，用 Windows 自带 OCR 识别后推送。
- 设备离线或对话中不推送歌词。

## 文件

- `lyrics_bridge.py`：主程序，负责媒体信息、歌词库、抓屏兜底和推送。
- `media_status.ps1`：通过系统媒体会话读取歌名、歌手、播放状态和进度。
- `ocr_live.ps1`：Windows 自带 OCR 识别脚本。
- `install_lyrics_task.ps1`：安装开机自启计划任务（管理员权限）。

## 依赖

- Python 3.13（Microsoft Store 版本）+ Pillow + pywin32
- Windows OCR 中文语言包（系统设置中开启中文 OCR）
- 小智服务端已在本机运行，HTTP 地址 `127.0.0.1:8003`
- 汽水音乐正在播放，且需要时打开“桌面歌词”供兜底识别

## 安装与运行

```powershell
.\install_lyrics_task.ps1
```

日志写入本目录 `lyrics_bridge.log`。
