#!/usr/bin/env bash
# StockAnalysis 环境一键安装脚本（Linux / macOS）
# 用法：  bash setup_env.sh
# 说明：把本仓库整体拷贝到新机器后，先跑本脚本即可自动装齐运行所需工具。
set -e
ROOT="$(cd "$(dirname "$0")" && pwd)"

echo "[1/4] 检查 Python 3.10+ ..."
if ! command -v python3 >/dev/null 2>&1; then
  echo "未检测到 python3，请先安装 Python 3.10+（apt/yum/brew）。"; exit 1
fi

echo "[2/4] 安装 pandoc（文档处理）..."
if ! command -v pandoc >/dev/null 2>&1; then
  if command -v apt-get >/dev/null 2>&1; then sudo apt-get update && sudo apt-get install -y pandoc
  elif command -v brew >/dev/null 2>&1; then brew install pandoc
  elif command -v dnf >/dev/null 2>&1; then sudo dnf install -y pandoc
  else echo "pandoc 自动安装失败，请手动装：https://pandoc.org/installing.html"; fi
fi

echo "[3/4] 安装 Python 依赖（requirements.txt）..."
python3 -m pip install --upgrade pip
if [ -f "$ROOT/requirements.txt" ]; then
  python3 -m pip install -r "$ROOT/requirements.txt"
else
  echo "未找到 requirements.txt（应在仓库根目录），跳过 pip 安装。"
fi

echo "[4/4] 校验 Android 构建环境（编译 APK 才需要）..."
if [ ! -f "$ROOT/gradlew" ]; then
  echo "未检测到 gradlew（可能不是 Android 工程根目录），跳过。"
elif ! command -v java >/dev/null 2>&1; then
  echo "未检测到 JDK，编译 APK 前请安装 JDK 17 与 Android SDK（Android Studio）。"
else
  echo "JDK 已存在，编译 APK 可执行：./gradlew :app:compileDebugKotlin"
fi

echo "环境安装完成。详见 TOOLS.md。"
