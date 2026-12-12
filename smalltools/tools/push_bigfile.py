# -*- coding: utf-8 -*-
"""命名 push：USB 直连把 >1MB 大文件 adb push 到 APK 固定目录，免走 COS 流量。

用法（在 E:\\Android\\StockAnalysis 下）：
  python smalltools/push_bigfile.py db        # push 行情库 data/market_data.db（170MB）
  python smalltools/push_bigfile.py db path   # 指定源文件
  python smalltools/push_bigfile.py list      # 列出可 push 项 / 当前设备 / 目标目录
  python smalltools/push_bigfile.py clear     # 清掉手机上已 push 的文件（让下载页回落 COS）

目录约定（与 APK CloudSyncManager.PUSH_DIR_REL 一致）：
  手机目标 = /sdcard/Android/data/com.chin.stockanalysis/files/push/
  APK「远程 → 下载 → 行情库」点击时优先读该目录的 market_data.db 导入。
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import os, sys, subprocess

ROOT = _ROOT
PKG = "com.chin.stockanalysis"
REMOTE_DIR = "/sdcard/Android/data/%s/files/push" % PKG

# 命名 push 项：名字 -> (PC 源文件相对路径, 手机目标文件名)
ITEMS = {
    "db": (os.path.join("data", "market_data.db"), "market_data.db"),
}


def adb(*args):
    cmd = ["adb"] + list(args)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except FileNotFoundError:
        return 127, "", "adb 不在 PATH（装 Android SDK platform-tools 并加 PATH）"


def devices():
    rc, out, err = adb("devices")
    devs = [ln.split("\t")[0] for ln in out.splitlines() if "\tdevice" in ln]
    return devs, out, err


def do_list():
    devs, out, err = adb("devices")
    print("设备:", ", ".join(devs) if devs else "无（请 USB 连接手机并开 USB 调试）")
    print("目标目录:", REMOTE_DIR)
    print("可 push 项:")
    for k, (src_rel, dst) in ITEMS.items():
        src = os.path.join(ROOT, src_rel)
        size = os.path.getsize(src) / 1048576.0 if os.path.exists(src) else 0
        print("  %-4s  %-28s %8.1f MB  ->  %s/%s" % (k, src_rel, size, REMOTE_DIR, dst))
    if devs:
        rc, o, e = adb("-s", devs[0], "shell", "ls", "-lh", REMOTE_DIR)
        print("手机已 push 文件:", (o or "(空)"))


def do_push(key, src_override=None):
    if key not in ITEMS:
        print("未知 push 项: %s（可用: %s）" % (key, ", ".join(ITEMS)))
        return 1
    src_rel, dst = ITEMS[key]
    src = os.path.abspath(src_override) if src_override else os.path.join(ROOT, src_rel)
    if not os.path.exists(src):
        print("源文件不存在: %s" % src)
        return 1
    devs, out, err = devices()
    if not devs:
        print("无 adb 设备：请 USB 连接手机、开 USB 调试，再跑 `adb devices` 确认")
        return 2
    dev = devs[0]
    print("设备:", dev, " 源: %.1f MB  %s" % (os.path.getsize(src) / 1048576.0, src))
    rc, o, e = adb("-s", dev, "shell", "mkdir", "-p", REMOTE_DIR)
    if rc != 0 and "File exists" not in (o + e):
        print("建目录失败:", o, e)
    rc, o, e = adb("-s", dev, "push", src, REMOTE_DIR + "/" + dst)
    if rc != 0:
        print("push 失败:", o, e)
        return rc
    sz = os.path.getsize(src)
    print("✅ 已 push: %s/%s (%.1f MB)" % (REMOTE_DIR, dst, sz / 1048576.0))
    print("下一步：APK → 远程 → 下载 → 行情库 → 点「下载」，即从此文件导入（不走 COS）。")
    return 0


def do_clear():
    devs, out, err = devices()
    if not devs:
        print("无 adb 设备")
        return 2
    rc, o, e = adb("-s", devs[0], "shell", "rm", "-f", REMOTE_DIR + "/*.db")
    print("已清 push 目录 .db（下载页将回落 COS）:", o, e)
    return 0


def main():
    if len(sys.argv) < 2:
        do_list()
        return 0
    cmd = sys.argv[1].lower()
    if cmd == "list":
        do_list(); return 0
    if cmd == "clear":
        return do_clear()
    return do_push(cmd, sys.argv[2] if len(sys.argv) > 2 else None)


if __name__ == "__main__":
    sys.exit(main())
