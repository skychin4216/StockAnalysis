' StockAnalysis daemon autostart (login trigger / scheduled task trigger), no window.
' Runs daemon_start.ps1 -> daemon_ctl.py start all (already running instances are skipped).
'
' 2026-12-14 two root causes of the failure (auto-restart after a Windows update, all 5
'   daemons stopped for 7.4 hours):
'   (a) The Startup-folder copy hard-coded the old repo E:\Android\work\dev\StockAnalysis
'       (no longer exists) -> ps1 not found -> hidden window fails silently;
'   (b) The copy inside the repo (smalltools\daemon\) only walked up 2 levels, so root
'       was computed as "smalltools" and the ps1 path did not exist either.
' Fix: 3 levels up (the repo copy resolves to <repo>) + FileExists check + event log on
'   failure; GBK encoding (WScript reads ANSI, UTF-8 Chinese comments garble).
' 2026-12-15: the Startup-folder copy lives OUTSIDE the repo, so "3 levels up" resolves to
'   the Startup folder ancestors (always wrong) -> add a candidate-path list (relative
'   resolution first, then known absolute repo paths) and pick the first ps1 that exists.
Option Explicit
Dim fso, sh, ps1, cands, i, p
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")

cands = Array( _
  fso.GetParentFolderName(fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName))), _
  "E:\Android\StockAnalysis", _
  "E:\Android\work\dev\StockAnalysis", _
  "E:\Android\AlphaQuantSystem")
ps1 = ""
For i = 0 To UBound(cands)
  If Len(cands(i)) > 0 Then
    p = cands(i) & "\.codebuddy\skills\stock-daemon\daemon_start.ps1"
    If fso.FileExists(p) Then
      ps1 = p
      Exit For
    End If
  End If
Next
If ps1 = "" Then
  sh.LogEvent 1, "StockAnalysis autostart: daemon_start.ps1 not found (candidates checked)"
  WScript.Quit 1
End If
' Wait 30s (right after login you need network / disk ready)
WScript.Sleep 30000
sh.Run "powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & _
    ps1 & """ -Daemon all", 0, False
