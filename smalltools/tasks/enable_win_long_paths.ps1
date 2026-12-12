<#
.SYNOPSIS
  开启 Windows 长路径支持（LongPathsEnabled=1）—— 修复 Android Studio Gradle Sync 报错：
  "Failed to transform gradle-8.13-src.zip (gradle:gradle:8.13) to match attributes
   {artifactType=src-directory, org.gradle.status=integration}"

.DESCRIPTION
  根因：Windows 默认 MAX_PATH=260。gradle-8.13-src.zip 里有条目长达 ~212 字符，
  例如 gradle-8.13/platforms/core-configuration/configuration-cache/src/integTest/
  groovy/org/gradle/internal/cc/impl/inputs/process/instrument/
  Execute1InstanceInstrumentationInDynamicGroovyWithoutIndyIntegrationTest.groovy
  叠加 Gradle 解压目录前缀（约 89 字符）后总长 ~301 > 260，解压必然失败。
  实测：同一目录用 subst 缩短成 X:\src 后立刻能删掉 —— 直接印证是路径长度问题，不是网络问题。
  注意：缩短 GRADLE_USER_HOME 也救不了（1 字符根目录仍需 ~284 字符），只能开长路径。

  本脚本自动申请管理员权限改 HKLM，改完需重启（或至少注销重登）才对所有进程生效。
#>
$ErrorActionPreference = "Stop"

# 自提升管理员
if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
        ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "请求管理员权限..." -ForegroundColor Yellow
    Start-Process powershell -Verb RunAs -ArgumentList (
        "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`"")
    exit 0
}

$path = "HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem"
$cur = (Get-ItemProperty -Path $path -Name "LongPathsEnabled" -ErrorAction SilentlyContinue).LongPathsEnabled
Write-Host "当前 LongPathsEnabled = $(if ($null -eq $cur) { '<未设置>' } else { $cur })"

if ($cur -eq 1) {
    Write-Host "已开启，无需修改。" -ForegroundColor Green
} else {
    New-ItemProperty -Path $path -Name "LongPathsEnabled" -Value 1 `
        -PropertyType DWORD -Force | Out-Null
    Write-Host "已设置 LongPathsEnabled = 1" -ForegroundColor Green
}

# 顺带确认同组策略项（部分环境用 Group Policy 的 Win32LongPaths）
Write-Host ""
Write-Host "==========================================="
Write-Host " 完成。请【重启电脑】（或至少注销重登）后重新用 Android Studio Sync。"
Write-Host " 验证：重启后在新 PowerShell 里执行"
Write-Host "   (Get-ItemProperty HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem).LongPathsEnabled"
Write-Host " 应返回 1"
Write-Host "==========================================="
