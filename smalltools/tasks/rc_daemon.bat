@echo off
rem APK 指令消费守护（买 11 / 买 11 12 21）—— 常驻，5s 一轮
cd /d "%~dp0\.."
python _remote_cmd.py --daemon
