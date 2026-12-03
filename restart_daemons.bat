@echo off
chcp 65001 >nul 2>&1
setlocal
set "PYTHONIOENCODING=utf-8"
cd /d "%~dp0"

echo ==========================================================
echo   StockAnalysis 后台守护一键重启
echo   目录: %CD%
echo ==========================================================
echo.

set "CTL=%~dp0smalltools\daemon\daemon_ctl.py"
if not exist "%CTL%" (
    echo [错误] 未找到 %CTL%
    echo        请把本脚本放在 StockAnalysis 项目根目录下运行。
    goto :fail
)

where python >nul 2>&1
if errorlevel 1 (
    echo [错误] 未找到 python，请先安装并加入 PATH。
    goto :fail
)

echo [1/3] 停止并重启全部守护 ...
python "%CTL%" restart all
echo.
echo [2/3] 兜底补启（修正 pid 文件 / 拉起遗漏进程）...
python "%CTL%" start all
echo.
echo [3/3] 当前状态 ...
echo.
python "%CTL%" status

echo.
echo ----------------------------------------------------------
echo 说明：data_api / relay 的日志实际写入 AutoQuant\logs\autoquant.log，
echo       状态里显示 stale 属正常现象（心跳按 smalltools 日志 mtime 判断）。
echo ----------------------------------------------------------
echo.
echo 重启完成。
pause
exit /b 0

:fail
echo.
pause
exit /b 1
