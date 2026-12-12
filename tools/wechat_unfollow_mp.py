#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""微信「公众号」批量取消关注 —— ADB UI 自动化脚本

微信没有公开的「取消关注」接口，只能用 adb 模拟点击。工作路径：
    通讯录 -> 公众号 -> 逐个进入 -> 右上角「…」-> 设置 -> 不再关注 -> 返回

用法（PowerShell / cmd）：
    python tools/wechat_unfollow_mp.py --list        # 只列出公众号名字，不做任何改动
    python tools/wechat_unfollow_mp.py --limit 20    # 最多取消 20 个
    python tools/wechat_unfollow_mp.py --dry-run     # 走到「不再关注」前停手（先验证路径是否通）
    python tools/wechat_unfollow_mp.py --verbose     # 打印每屏的文本节点，界面改版时用它适配
    python tools/wechat_unfollow_mp.py --serial 192.168.1.9:5555

前提：
    * 手机已 USB 调试或无线调试连上（adb devices 能看到设备）；
    * 微信已登录且停在主界面，屏幕解锁；
    * adb 路径写在下面 ADB 常量，或把 platform-tools 加进 PATH。

风险与限制（务必先看）：
    * 微信 UI 文案/层级随版本变化，找不到按钮会跳过该公众号，不会乱点；
      把 --verbose 的输出发出来才能针对你的版本改适配；
    * 高频自动化可能触发微信风控，建议 --delay 1.5 秒以上、单次不超过 50 个，
      并且先跑 --dry-run 看前 2~3 个是否走对；
    * 本脚本只做「取消关注」，不读取、不保存、不上传任何聊天内容。
"""

import argparse
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

ADB = r"E:\Android\Sdk\platform-tools\adb.exe"
BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")

# 列表页里不当作公众号名的文本
SKIP_TEXT = {
    "公众号", "通讯录", "微信", "搜索", "全部", "置顶", "星标",
    "发现", "我", "聊天", "返回", "更多",
}


def adb(serial, args, timeout=25):
    cmd = [ADB]
    if serial:
        cmd += ["-s", serial]
    cmd += args
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        print("  ⚠ adb 超时：", " ".join(args))
        return None


def sh(serial, *args, timeout=25):
    r = adb(serial, ["shell"] + [str(a) for a in args], timeout)
    return r.stdout if r else ""


def tap(serial, x, y):
    sh(serial, "input", "tap", x, y)


def back(serial):
    sh(serial, "input", "keyevent", "4")


def nodes(serial):
    """dump 当前界面，返回 [(text, desc, cx, cy)]。"""
    sh(serial, "uiautomator", "dump", "/sdcard/ui_mp.xml", timeout=30)
    xml = sh(serial, "cat", "/sdcard/ui_mp.xml", timeout=30)
    out = []
    i = xml.find("<")
    if i < 0:
        return out
    try:
        root = ET.fromstring(xml[i:])
    except Exception:
        return out
    for n in root.iter("node"):
        t = (n.get("text") or "").strip()
        d = (n.get("content-desc") or "").strip()
        b = BOUNDS_RE.search(n.get("bounds") or "")
        if not b:
            continue
        x1, y1, x2, y2 = (int(v) for v in b.groups())
        out.append((t, d, (x1 + x2) // 2, (y1 + y2) // 2))
    return out


def find(ns, keywords):
    """按 text/content-desc 包含关键字找可点中心点，返回 (x, y, label) 或 None。"""
    for (t, d, cx, cy) in ns:
        blob = t + " " + d
        for k in keywords:
            if k and k in blob:
                return (cx, cy, t or d)
    return None


def print_texts(ns):
    seen = []
    for (t, d, cx, cy) in ns:
        label = (t or d).strip()
        if label and label not in seen:
            seen.append(label)
    print("    屏幕文本:", " / ".join(seen[:40]))


def list_accounts(serial):
    """当前列表页的公众号（名字, x, y）。"""
    out = []
    for (t, d, cx, cy) in nodes(serial):
        name = t.strip()
        if not name or name in SKIP_TEXT:
            continue
        if len(name) > 24:
            continue
        out.append((name, cx, cy))
    return out


def unsubscribe_one(serial, delay, dry_run, verbose):
    """进入公众号后的「设置 -> 不再关注」。成功返回 True。"""
    ns = nodes(serial)
    if verbose:
        print_texts(ns)
    p = find(ns, ["更多功能按钮", "更多", "…", "···"])
    if not p:
        print("  ⚠ 聊天页找不到右上角「更多」")
        return False
    tap(serial, p[0], p[1])
    time.sleep(delay)

    ns = nodes(serial)
    if verbose:
        print_texts(ns)
    p = find(ns, ["设置"])
    if not p:
        p = find(ns, ["不再关注"])          # 旧版菜单里直接有
        if not p:
            print("  ⚠ 菜单里找不到「设置」")
            return False
    tap(serial, p[0], p[1])
    time.sleep(delay)

    ns = nodes(serial)
    if verbose:
        print_texts(ns)
    p = find(ns, ["不再关注"])
    if not p:
        print("  ⚠ 设置页找不到「不再关注」")
        return False

    if dry_run:
        print("  [dry-run] 已定位「不再关注」，未点击")
        back(serial)
        time.sleep(0.4)
        back(serial)
        return True

    tap(serial, p[0], p[1])
    time.sleep(delay)

    # 可能弹确认框
    ns = nodes(serial)
    p = find(ns, ["确定", "确认", "不再关注"])
    if p:
        tap(serial, p[0], p[1])
        time.sleep(delay)

    back(serial)          # 设置页 -> 聊天
    time.sleep(0.4)
    back(serial)          # 聊天 -> 列表
    time.sleep(0.4)
    return True


def main():
    ap = argparse.ArgumentParser(description="微信公众号批量取消关注（ADB UI 自动化）")
    ap.add_argument("--serial", default="", help="多设备时指定序列号")
    ap.add_argument("--limit", type=int, default=30, help="本次最多取消多少个（默认 30）")
    ap.add_argument("--delay", type=float, default=1.5, help="每步等待秒数（默认 1.5，不建议低于 1.0）")
    ap.add_argument("--dry-run", action="store_true", help="走到「不再关注」前停手")
    ap.add_argument("--list", action="store_true", help="只列出公众号名字")
    ap.add_argument("--verbose", action="store_true", help="打印每屏文本，便于适配界面改版")
    a = ap.parse_args()

    dev = adb(a.serial, ["devices"])
    text = dev.stdout if dev else ""
    if "device" not in text.replace("List of devices attached", ""):
        print("没有检测到设备：先打开手机开发者选项的 USB 调试并授权，或 adb connect 无线调试。")
        print(text.strip())
        return 1

    sh(a.serial, "svc", "power", "stayon", "true")
    sh(a.serial, "am", "start", "-n", "com.tencent.mm/.ui.LauncherUI")
    time.sleep(2.0)

    ns = nodes(a.serial)
    if a.verbose:
        print_texts(ns)
    p = find(ns, ["通讯录"])
    if not p:
        print("找不到底部「通讯录」：确认微信已登录、停在主界面。")
        return 1
    tap(a.serial, p[0], p[1])
    time.sleep(a.delay)

    ns = nodes(a.serial)
    if a.verbose:
        print_texts(ns)
    p = find(ns, ["公众号"])
    if not p:
        print("通讯录里找不到「公众号」入口（可能在下方，需要先下滑）。")
        return 1
    tap(a.serial, p[0], p[1])
    time.sleep(a.delay)

    if a.list:
        items = list_accounts(a.serial)
        print(f"当前列表可见 {len(items)} 个：")
        for name, _x, _y in items:
            print("  -", name)
        return 0

    done = set()
    ok_count = 0
    while ok_count < a.limit:
        items = [x for x in list_accounts(a.serial) if x[0] not in done]
        if not items:
            print("列表里已经没有未处理的公众号，结束。")
            break
        name, x, y = items[0]
        print(f"[{ok_count + 1}] 处理：{name}")
        tap(a.serial, x, y)
        time.sleep(a.delay)
        if unsubscribe_one(a.serial, a.delay, a.dry_run, a.verbose):
            ok_count += 1
        else:
            print(f"  ⚠ {name} 跳过（界面没找到按钮，可加 --verbose 看屏幕文本）")
            back(a.serial)
            time.sleep(0.5)
        done.add(name)

    print(f"完成：本次处理 {ok_count} 个（--limit {a.limit}）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
