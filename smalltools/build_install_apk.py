# -*- coding: utf-8 -*-
"""编译 + 安装 APK 到手机（2026-12-17）。

命令表「编译安装 APK」一条命令完成两件事：
  1) gradlew :app:assembleDebug（仓库根，Windows 走 gradlew.bat）
  2) adb install -r app/build/outputs/apk/debug/app-debug.apk
任一步失败即中止并给出明确退出码，输出实时打印（供 exe 命令表日志区展示）。
"""
from __future__ import print_function
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APK = os.path.join(ROOT, "app", "build", "outputs", "apk", "debug", "app-debug.apk")
IS_WIN = os.name == "nt"
GRADLEW = "gradlew.bat" if IS_WIN else "./gradlew"


def _run(argv, cwd):
    print("$ " + " ".join(argv), flush=True)
    try:
        return subprocess.call(argv, cwd=cwd)
    except FileNotFoundError as e:
        print("命令不存在: %s" % e, flush=True)
        return 127


def main():
    # 1) 编译
    rc = _run([GRADLEW, ":app:assembleDebug", "--no-daemon"], ROOT)
    if rc != 0:
        print("❌ 编译失败（exit=%s），跳过安装" % rc, flush=True)
        return rc
    if not os.path.isfile(APK):
        print("❌ 编译声称成功但找不到 APK: %s" % APK, flush=True)
        return 2
    # 2) 安装
    rc = _run(["adb", "install", "-r", APK], ROOT)
    if rc != 0:
        print("❌ 安装失败（exit=%s）" % rc, flush=True)
        return rc
    print("✅ 编译安装完成: %s" % APK, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
