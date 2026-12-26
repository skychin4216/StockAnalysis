@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

REM ============================================================
REM   一键打包脚本：AutoQuant EXE + Android APK（含各阶段耗时）
REM   用法：
REM     build_all.bat            编译 AutoQuant-GUI(onedir) + APK
REM     build_all.bat all        额外编译 Screen/Qlib/VNPY 三个 EXE + APK
REM   注：仅改 smalltools/ 或 AutoQuant/ui/ Python 源码无需重打包 exe
REM       （外置源码模式：重启 exe 自动加载仓库源码）；只有改 run_gui.py /
REM       依赖库 / 打包数据 / 新增 hidden-import 时才需要本脚本。
REM       单独最快重打 EXE：python AutoQuant\build.py --mode 1 --no-pause --kill
REM ============================================================

set "ROOT=%~dp0"
set "AUTODIR=%ROOT%AutoQuant"
set "APK_OUT=%ROOT%app\build\outputs\apk\release\app-release.apk"
set "BUILD_ALL=%1"

set "EL_EXE=0"
set "EL_APK=0"
set "EL_SCREEN=0"
set "EL_QLIB=0"
set "EL_VNPY=0"
call :now T_ALL0
echo ============================================
echo   一键打包 AutoQuant EXE + Android APK
echo ============================================
echo.

REM ---------- 1/2 编译 EXE ----------
echo [1/2] 编译 EXE（onedir 完整版，调用 AutoQuant\build.py --mode 1 --kill）...
cd /d "%AUTODIR%"
call :now T_EXE0
python build.py --mode 1 --no-pause --kill
set "EXE_RC=%ERRORLEVEL%"
call :since %T_EXE0% EL_EXE
if not "%EXE_RC%"=="0" (
    echo   [FAIL] EXE 编译失败 rc=%EXE_RC% ^(耗时 %EL_EXE% 秒^)
    exit /b 1
)
echo   [耗时] EXE 编译 %EL_EXE% 秒

REM ---- 可选：其余 EXE（build_all.bat all 时启用）----
if /i "%BUILD_ALL%"=="all" (
    echo.
    echo   -- 构建 AutoQuant-Screen.exe ...
    cd /d "%AUTODIR%"
    call :now T_SCREEN0
    python -m PyInstaller --onefile --noconfirm --exclude-module PySide6 --collect-data akshare --add-data "data;data" --name "AutoQuant-Screen" run_screen_simple.py
    call :since !T_SCREEN0! EL_SCREEN
    if exist "dist\AutoQuant-Screen.exe" (echo   [OK] AutoQuant-Screen.exe 编译成功 ^(耗时 !EL_SCREEN! 秒^)) else (echo   [FAIL] AutoQuant-Screen.exe 编译失败 ^(耗时 !EL_SCREEN! 秒^))

    echo.
    echo   -- 构建 AutoQuant-Qlib.exe ...
    call :now T_QLIB0
    python -m PyInstaller --onefile --noconfirm --exclude-module PySide6 --name "AutoQuant-Qlib" run_qlib_simple.py
    call :since !T_QLIB0! EL_QLIB
    if exist "dist\AutoQuant-Qlib.exe" (echo   [OK] AutoQuant-Qlib.exe 编译成功 ^(耗时 !EL_QLIB! 秒^)) else (echo   [FAIL] AutoQuant-Qlib.exe 编译失败 ^(耗时 !EL_QLIB! 秒^))

    echo.
    echo   -- 构建 AutoQuant-VNPY.exe ...
    call :now T_VNPY0
    python -m PyInstaller --onefile --noconfirm --exclude-module PySide6 --name "AutoQuant-VNPY" run_vnpy_simple.py
    call :since !T_VNPY0! EL_VNPY
    if exist "dist\AutoQuant-VNPY.exe" (echo   [OK] AutoQuant-VNPY.exe 编译成功 ^(耗时 !EL_VNPY! 秒^)) else (echo   [FAIL] AutoQuant-VNPY.exe 编译失败 ^(耗时 !EL_VNPY! 秒^))
)

REM ---------- 2/2 编译 APK ----------
echo.
echo [2/2] 编译 Android APK (assembleRelease) ...
cd /d "%ROOT%"
call :now T_APK0
REM 无 keystore.properties 时自动回退 debug 签名，仍可出包
call gradlew.bat :app:assembleRelease
set "APK_RC=%ERRORLEVEL%"
call :since %T_APK0% EL_APK
if not "%APK_RC%"=="0" (
    echo   [FAIL] APK 编译失败 ^(耗时 %EL_APK% 秒，查看上方 Gradle 报错^)
    exit /b 1
)

if exist "%APK_OUT%" (
    echo   [OK] APK 编译成功: %APK_OUT%  ^(耗时 %EL_APK% 秒^)
) else (
    echo   [WARN] 未找到 %APK_OUT% ，请检查 app\build\outputs\apk\release\ 目录 ^(耗时 %EL_APK% 秒^)
)

call :since %T_ALL0% EL_ALL
call :since_min %T_ALL0% EL_MIN
echo.
echo ============================================
echo   打包完成！总耗时 %EL_ALL% 秒（约 %EL_MIN% 分钟）
echo     EXE 阶段: %EL_EXE% 秒
if /i "%BUILD_ALL%"=="all" echo     Screen: %EL_SCREEN% 秒  Qlib: %EL_QLIB% 秒  VNPY: %EL_VNPY% 秒
echo     APK 阶段: %EL_APK% 秒
echo.
echo   EXE:
for %%f in ("%AUTODIR%dist\*.exe") do echo     %%~nxf  -^>  %%f
echo.
echo   APK:
if exist "%APK_OUT%" echo     app-release.apk  -^>  %APK_OUT%
echo ============================================
echo.
pause
exit /b 0

REM ---- 计时辅助（Python time.time，跨午夜也安全）----
:now
for /f "usebackq delims=" %%t in (`python -c "import time;print(round(time.time(),2))"`) do set "%~1=%%t"
goto :eof

:since
set "QT0=%~1"
for /f "usebackq delims=" %%t in (`python -c "import os,time;print(round(time.time()-float(os.environ['QT0']),1))"`) do set "%~2=%%t"
set "QT0="
goto :eof

:since_min
set "QT0=%~1"
for /f "usebackq delims=" %%t in (`python -c "import os,time;print(round((time.time()-float(os.environ['QT0']))/60.0,1))"`) do set "%~2=%%t"
set "QT0="
goto :eof
