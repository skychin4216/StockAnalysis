# -*- coding: utf-8 -*-
"""编译 + 安装 APK 到手机（2026-12-17；2026-12-20 新增 --install-only）。

命令表两条命令共用本脚本：
  · 「编译安装 APK」：gradlew :app:assembleDebug → adb install -r
  · 「安装 APK」：--install-only，只装已编译的 app-debug.apk（CodeBuddy 已编译好时用）
任一步失败即中止并给出明确退出码，输出实时打印（供 exe 命令表日志区展示）。
"""
from __future__ import print_function
import argparse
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
    ap = argparse.ArgumentParser(description="编译 / 安装 APK 到手机")
    ap.add_argument("--install-only", action="store_true",
                    help="只安装已编译的 app-debug.apk，不重新编译")
    args = ap.parse_args()

    if not args.install_only:
        # 1) 编译
        rc = _run([GRADLEW, ":app:assembleDebug", "--no-daemon"], ROOT)
        if rc != 0:
            if rc == 5:
                print("❌ 子进程被环境拦截（rc=5 / Windows ERROR_ACCESS_DENIED）："
                      "常见于 exe 从 IDE/沙箱启动，或杀软瞬时拦截。"
                      "请从桌面/系统终端重新启动 exe，或直接在系统终端跑本脚本。", flush=True)
            print("❌ 编译失败（exit=%s），跳过安装" % rc, flush=True)
            return rc
        if not os.path.isfile(APK):
            print("❌ 编译声称成功但找不到 APK: %s" % APK, flush=True)
            return 2
    elif not os.path.isfile(APK):
        print("❌ 找不到已编译 APK: %s（先点「编译 APK」）" % APK, flush=True)
        return 2

    # 2) 安装
    rc = _run(["adb", "install", "-r", APK], ROOT)
    if rc != 0:
        print("❌ 安装失败（exit=%s）" % rc, flush=True)
        return rc
    print("✅ %s完成: %s" % ("安装" if args.install_only else "编译安装", APK), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
