# 2026-11-05：给 AutoQuant exe 目录加 Windows Defender 排除项（需管理员）
#
# 为什么：onedir 产物 _internal 有 800MB+、上万个文件（PyQt5/pandas/numpy/scipy/matplotlib
# 各自的 .pyd/.dll）。Defender 实时保护会在每次启动时逐个扫描这些文件，
# 实测「双击 → 窗口出现」可达 20~125s，且日志显示连 run_gui 的 logger 初始化都没到 ——
# 说明时间全花在加载/扫描二进制上，跟 Python 代码无关。
#
# 用法（管理员 PowerShell）：
#   powershell -ExecutionPolicy Bypass -File smalltools\tasks\enable_defender_exclusion.ps1
# 撤销：
#   powershell -ExecutionPolicy Bypass -File smalltools\tasks\enable_defender_exclusion.ps1 -Remove

param(
    [switch]$Remove,
    [string]$Path = "E:\Android\StockAnalysis\AutoQuant\dist\AutoQuant-GUI"
)

$ErrorActionPreference = "Stop"

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "需要管理员权限：请右键 PowerShell -> 以管理员身份运行，再执行本脚本。" -ForegroundColor Yellow
    exit 1
}

if (-not (Get-Command Add-MpPreference -ErrorAction SilentlyContinue)) {
    Write-Host "未找到 Defender 模块（可能被第三方杀软接管），请在该杀软里手动把目录加入白名单：" -ForegroundColor Yellow
    Write-Host "  $Path"
    exit 0
}

if ($Remove) {
    Remove-MpPreference -ExclusionPath $Path
    Write-Host "已移除排除项: $Path" -ForegroundColor Green
} else {
    Add-MpPreference -ExclusionPath $Path
    Add-MpPreference -ExclusionProcess "AutoQuant-GUI.exe"
    Write-Host "已加入 Defender 排除:" -ForegroundColor Green
    Write-Host "  路径: $Path"
    Write-Host "  进程: AutoQuant-GUI.exe"
}

Write-Host ""
Write-Host "当前排除路径：" -ForegroundColor Cyan
(Get-MpPreference).ExclusionPath
