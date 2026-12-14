' StockAnalysis 守护开机自启（登录时由启动文件夹/计划任务触发，无窗口）
' 幂等：daemon_start.ps1 → daemon_ctl.py start all，已在跑的自动跳过
'
' 2026-12-14 修两处（当天 14:29 Windows 更新重启后守护全没起，停了 7.4 小时）：
'   ① 本文件在 <仓库根>\smalltools\daemon\ 下，旧代码只上溯 2 层 → root 算成
'      smalltools，ps1 路径不存在 → 静默失败。改为上溯 3 层 + 存在性校验。
'   ② 启动文件夹里那份 StockAnalysis守护.vbs 硬编码了旧仓库
'      E:\Android\work\dev\StockAnalysis（已不存在）→ 同样静默失败。
'      启动项应转发到本文件，或直接复制本文件到 Startup（本文件自适应仓库位置）。
Dim fso, sh, root, ps1
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
' <repo>\smalltools\daemon\daemon_autostart.vbs → 上溯 3 层 = <repo>
root = fso.GetParentFolderName(fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName)))
ps1 = root & "\.codebuddy\skills\stock-daemon\daemon_start.ps1"
If Not fso.FileExists(ps1) Then
    sh.LogEvent 1, "StockAnalysis autostart: ps1 not found under " & root
    WScript.Quit 1
End If
' 延时 30 秒等网络/磁盘就绪（首次开机日历刷新需要网络）
WScript.Sleep 30000
sh.Run "powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & _
    ps1 & """ -Daemon all", 0, False
