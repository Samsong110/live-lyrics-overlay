@echo off
setlocal
set "BASE=%~dp0"
set "PY=%LOCALAPPDATA%\Programs\Python\Python310\python.exe"
if not exist "%PY%" set "PY=python"

start "media_watch" /min powershell -NoProfile -ExecutionPolicy Bypass -File "%BASE%tools\media_watch.ps1" -OutFile "%BASE%_now_playing.txt" -LogFile "%BASE%_ps_watch.log"

start "" "http://127.0.0.1:8770/"

"%PY%" "%BASE%lyrics_server.py"
