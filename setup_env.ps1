# StockAnalysis 环境一键安装脚本（Windows PowerShell）
# 用法：
#   右键本文件 → "使用 PowerShell 运行"
#   或  powershell -ExecutionPolicy Bypass -File setup_env.ps1
# 说明：把本仓库整体拷贝到新机器后，先跑本脚本即可自动装齐运行所需工具。
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Definition

function Need($cmd) {
    try { Get-Command $cmd -ErrorAction Stop | Out-Null; return $false }
    catch { return $true }
}
function Have-Winget { return (Get-Command winget -ErrorAction SilentlyContinue) -ne $null }
function Have-Choco  { return (Get-Command choco  -ErrorAction SilentlyContinue) -ne $null }

# 1) Python 3.10+
if (Need python) {
    Write-Host "[1/4] 未检测到 Python，尝试安装 Python 3.11 ..." -ForegroundColor Yellow
    if (Have-Winget) {
        winget install --accept-package-agreements --accept-source-agreements Python.Python.3.11
    } elseif (Have-Choco) {
        choco install python -y
    } else {
        Write-Host "请手动安装 Python 3.10+ 并勾选 'Add to PATH'：https://www.python.org/downloads/" -ForegroundColor Red
        exit 1
    }
}

# 2) pandoc（docx / markdown 互转，文档处理兜底）
if (Need pandoc) {
    Write-Host "[2/4] 安装 pandoc ..." -ForegroundColor Cyan
    if (Have-Winget) {
        winget install --accept-package-agreements --accept-source-agreements Pandoc.Pandoc
    } elseif (Have-Choco) {
        choco install pandoc -y
    } else {
        Write-Host "pandoc 自动安装失败，请手动装：https://pandoc.org/installing.html" -ForegroundColor Yellow
    }
}

# 3) pip 依赖
Write-Host "[3/4] 安装 Python 依赖（requirements.txt）..." -ForegroundColor Cyan
python -m pip install --upgrade pip
if (Test-Path "$root/requirements.txt") {
    python -m pip install -r "$root/requirements.txt"
} else {
    Write-Host "未找到 requirements.txt（应在仓库根目录），跳过 pip 安装。" -ForegroundColor Yellow
}

# 4) Android 构建（仅在本机编译 APK 时需要；Gradle 已用仓库内 gradlew 包装，无需单独装）
Write-Host "[4/4] 校验 Android 构建环境（编译 APK 才需要）..." -ForegroundColor Cyan
if (-not (Test-Path "$root/gradlew.bat")) {
    Write-Host "未检测到 gradlew（可能不是 Android 工程根目录），跳过。" -ForegroundColor Yellow
} else {
    if (Need java) {
        Write-Host "未检测到 JDK，请安装 JDK 17 与 Android SDK（通过 Android Studio）。" -ForegroundColor Yellow
    } else {
        Write-Host "JDK 已存在，编译 APK 可执行：gradlew :app:compileDebugKotlin" -ForegroundColor Green
    }
}

Write-Host "环境安装完成。详见 TOOLS.md。" -ForegroundColor Green
