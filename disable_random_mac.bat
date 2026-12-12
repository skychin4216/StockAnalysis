@echo off
chcp 65001 >nul
echo ============================================
echo   关闭 Windows 所有 WiFi 网络的随机硬件地址
echo   (让 QMT 机器码固定)
echo ============================================
echo.
echo 正在请求管理员权限...

:: 自我提权
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -Command "Start-Process '%~f0' -Verb RunAs"
    exit /b
)

echo 已获取管理员权限。
echo.

:: ── 1. 全局开关：关闭 WiFi 随机硬件地址 ──
echo [1/3] 关闭全局随机硬件地址...
reg add "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\NetworkList\Signatures\Unmanaged" /v MACRandomization /t REG_DWORD /d 0 /f >nul 2>&1
reg add "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\NetworkList\Signatures\Managed" /v MACRandomization /t REG_DWORD /d 0 /f >nul 2>&1
reg add "HKLM\SYSTEM\CurrentControlSet\Control\Network\NewNetworkWindowOff" /v MACRandomization /t REG_DWORD /d 0 /f >nul 2>&1

:: ── 2. 所有已保存的 WLAN Profile：删除随机MAC标志 ──
echo [2/3] 逐个清除已保存网络的随机MAC设置...
setlocal EnableDelayedExpansion
for /f "tokens=3 delims=: " %%a in ('netsh wlan show profiles ^| findstr /i "All User Profile"') do (
    set "prof=%%a"
    netsh wlan set profileparameter name="!prof!" randomMAC=off >nul 2>&1
    if !errorlevel! equ 0 (
        echo    OK: !prof!
    ) else (
        echo    跳过: !prof! ^(可能需要手动设置^)
    )
)
endlocal

:: ── 3. Intel 网卡高级属性固定 MAC（实测编号 0000）──
echo [3/3] 固定 Intel Wi-Fi 6 AX201 的 Network Address...
reg add "HKLM\SYSTEM\CurrentControlSet\Control\Class\{4d36e972-e325-11ce-bfc1-08002be10318}\0000" /v NetworkAddress /t REG_SZ /d D4F32D83EBD6 /f >nul 2>&1

echo.
echo ============================================
echo   完成！现在检查当前 MAC：
echo ============================================
echo.
ipconfig /all | findstr /i "Description Physical Address WLAN"
echo.
echo 如果 WLAN 的 Physical Address 不是 D4-F3-2D-83-EB-D6，
echo 请【重新连接 WiFi】（断开再连）或重启电脑一次。
echo.
pause
