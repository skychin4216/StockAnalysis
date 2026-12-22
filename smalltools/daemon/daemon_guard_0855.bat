@echo off
rem daemon guard 08:55 (scheduled task / double-click). ASCII only: cmd mangles UTF-8 comments.
chcp 65001 >nul
cd /d "%~dp0..\.."
python smalltools\daemon\daemon_guard.py >> smalltools\daemon\run\daemon_guard.log 2>&1
