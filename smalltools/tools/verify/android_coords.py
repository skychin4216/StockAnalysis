# -*- coding: utf-8 -*-
"""Android 屏幕坐标探针（uiautomator / uiautomator2，2026-12-14）。

## 为什么
UI 验证只有坐标是硬指标：截图能看出「偏了」，但说不出「偏了几 dp / 点不到是因为控件 0 高」。
本脚本把「控件 → 屏幕像素矩形 → 中心点」直接打出来，配合 `adb shell input tap` 就能闭环。

## 两个通道（同源同坐标：屏幕物理像素，含状态栏）
1. **uiautomator2**（pip install uiautomator2）：`dump_hierarchy()` 直出 XML，免 pull；
2. **原生 adb**（零依赖兜底）：`adb shell uiautomator dump` + `adb pull`，
   用于 u2 装不上 / atx-agent 部署失败的机器。

## 用法
```
python smalltools/tools/verify/android_coords.py info                 # 屏幕尺寸/密度
python smalltools/tools/verify/android_coords.py tree                 # 控件树摘要（默认前 80 个）
python smalltools/tools/verify/android_coords.py find --text 选股     # 按文字找坐标
python smalltools/tools/verify/android_coords.py find --id ".*search.*" --clickable
python smalltools/tools/verify/android_coords.py tap --x 540 --y 1200 # 按坐标点一下
python smalltools/tools/verify/android_coords.py tap --text 选股      # 找到再点（先校验落点）
```
`--serial` 指定设备；`--json` 机器可读；`--raw` 走原生 adb（默认优先 u2）。

## 坐标口径（踩过的坑都在这里）
- bounds 是 `[x1,y1][x2,y2]`，左上含状态栏 → **与 `input tap` 完全同一坐标系**，不需要再减状态栏高度。
- 同一控件被多帧/多 Fragment 重复时会出现多条同名 bounds，`--unique` 只保留去重后的。
- Compose / Flutter / 游戏 Unity / WebView 内部内容 **dump 不到**（整块只有一个 View）→ 用 weditor 目测
  或改用 WebView 调试；本项目 APK 是传统 View，能 dump 到。
- 设备必须**解锁 + 亮屏**，否则 dump 到的是锁屏层级（常见「找不到控件」）。
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ADB = shutil.which("adb") or "adb"
XML_REMOTE = "/sdcard/window_dump.xml"
XML_LOCAL = os.path.join(os.environ.get("TEMP", "."), "sa_window_dump.xml")


def _run(cmd, timeout=60):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)


def _adb(serial, *args, timeout=60):
    cmd = [ADB] + (["-s", serial] if serial else []) + list(args)
    return _run(cmd, timeout=timeout)


def _device(serial=None):
    """返回可用 serial；多设备且未指定时报错列出。"""
    r = _adb(None, "devices")
    devs = [ln.split("\t")[0] for ln in (r.stdout or "").splitlines()[1:]
            if "\tdevice" in ln]
    if serial:
        return serial
    if not devs:
        raise SystemExit("✗ 没有在线设备（adb devices 为空）。插上 USB / 开无线调试后重试。")
    if len(devs) > 1:
        raise SystemExit("✗ 多台设备在线，请用 --serial 指定：%s" % ", ".join(devs))
    return devs[0]


def dump_u2(serial=None):
    """uiautomator2 通道；不可用时返回 None。"""
    try:
        import uiautomator2 as u2  # noqa: F401
    except Exception:                                             # noqa: BLE001
        return None
    try:
        import uiautomator2 as u2
        d = u2.connect(serial) if serial else u2.connect()
        return d.dump_hierarchy()
    except Exception as e:                                        # noqa: BLE001
        print("! uiautomator2 通道失败(%s)，回落原生 adb dump" % type(e).__name__)
        return None


def dump_adb(serial):
    r = _adb(serial, "shell", "uiautomator", "dump", "--compressed", XML_REMOTE)
    if "dumped to" not in (r.stdout or "") and r.returncode != 0:
        raise SystemExit("✗ uiautomator dump 失败：%s %s" % (r.stdout, r.stderr))
    p = _adb(serial, "pull", XML_REMOTE, XML_LOCAL)
    if p.returncode != 0 or not os.path.exists(XML_LOCAL):
        raise SystemExit("✗ adb pull 失败：%s" % (p.stderr or p.stdout))
    with open(XML_LOCAL, encoding="utf-8", errors="replace") as f:
        return f.read()


def bounds_of(node):
    m = re.findall(r"-?\d+", node.get("bounds") or "")
    return tuple(int(x) for x in m[:4]) if len(m) >= 4 else None


def center_of(b):
    return ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)


def walk(xml_text):
    """扁平化所有有 bounds 的节点。"""
    root = ET.fromstring(xml_text)
    out = []

    def rec(n):
        b = bounds_of(n)
        if b:
            out.append({
                "text": n.get("text") or "",
                "id": n.get("resource-id") or "",
                "cls": n.get("class") or "",
                "desc": n.get("content-desc") or "",
                "clickable": n.get("clickable") == "true",
                "enabled": n.get("enabled") != "false",
                "bounds": b,
                "center": center_of(b),
                "size": (b[2] - b[0], b[3] - b[1]),
            })
        for c in list(n):
            rec(c)

    rec(root)
    return out


def _match(node, args):
    if args.text and args.text not in node["text"]:
        return False
    if args.id and not re.search(args.id, node["id"]):
        return False
    if args.cls and not re.search(args.cls, node["cls"]):
        return False
    if args.desc and args.desc not in node["desc"]:
        return False
    if args.clickable and not node["clickable"]:
        return False
    if args.min_w and node["size"][0] < args.min_w:
        return False
    if args.min_h and node["size"][1] < args.min_h:
        return False
    return bool(args.text or args.id or args.cls or args.desc or args.clickable)


def cmd_info(args):
    serial = _device(args.serial)
    size = _adb(serial, "shell", "wm", "size").stdout.strip()
    dens = _adb(serial, "shell", "wm", "density").stdout.strip()
    wm = _adb(serial, "shell", "dumpsys", "window").stdout or ""
    m = re.search(r"mCurrentFocus=(\S+)", wm)
    print("serial      :", serial)
    print("screen      :", size.split(":", 1)[-1].strip())
    print("density     :", dens.split(":", 1)[-1].strip())
    print("focus       :", m.group(1) if m else "?")
    return 0


def cmd_dump(args):
    serial = _device(args.serial)
    xml = dump_adb(serial) if args.raw else (dump_u2(serial) or dump_adb(serial))
    nodes = walk(xml)
    if args.json:
        print(json.dumps(nodes[: args.limit], ensure_ascii=False, indent=1))
        return 0
    print("控件 %d 个（显示前 %d）" % (len(nodes), min(args.limit, len(nodes))))
    print("%-4s %-3s %-14s %-28s %-22s %s" % ("#", "可点", "class", "text/desc", "id", "bounds→center"))
    for i, n in enumerate(nodes[: args.limit]):
        label = (n["text"] or n["desc"])[:24]
        print("%-4d %-3s %-14s %-28s %-22s %s→%s" % (
            i, "●" if n["clickable"] else "", n["cls"].split(".")[-1][:14], label,
            n["id"].split("/")[-1][:22] if n["id"] else "",
            n["bounds"], n["center"]))
    return 0


def _find(args, xml):
    nodes = [n for n in walk(xml) if _match(n, args)]
    if args.unique:
        seen, uniq = set(), []
        for n in nodes:
            key = (n["bounds"], n["text"], n["id"])
            if key in seen:
                continue
            seen.add(key)
            uniq.append(n)
        nodes = uniq
    return nodes


def cmd_find(args):
    serial = _device(args.serial)
    xml = dump_adb(serial) if args.raw else (dump_u2(serial) or dump_adb(serial))
    nodes = _find(args, xml)
    if args.json:
        print(json.dumps(nodes, ensure_ascii=False, indent=1))
        return 0 if nodes else 3
    if not nodes:
        print("✗ 未命中（条件是 AND；可先跑 tree 看实际文字）")
        return 3
    for n in nodes:
        print("%-14s %-22s %s %s  size=%dx%d" % (
            n["cls"].split(".")[-1][:14], (n["text"] or n["desc"])[:20],
            n["bounds"], n["center"], n["size"][0], n["size"][1]))
    if args.tap:
        n = nodes[0]
        x, y = n["center"]
        r = _adb(serial, "shell", "input", "tap", str(x), str(y))
        print("→ tap %d,%d rc=%d" % (x, y, r.returncode))
    return 0


def cmd_tap(args):
    serial = _device(args.serial)
    if args.x is not None and args.y is not None:
        x, y = args.x, args.y
    else:
        xml = dump_adb(serial) if args.raw else (dump_u2(serial) or dump_adb(serial))
        nodes = _find(args, xml)
        if not nodes:
            print("✗ 找不到目标控件，未点击")
            return 3
        x, y = nodes[0]["center"]
        print("目标 %s → %s" % (nodes[0]["text"] or nodes[0]["id"], (x, y)))
    r = _adb(serial, "shell", "input", "tap", str(x), str(y))
    print("tap %d,%d rc=%d" % (x, y, r.returncode))
    return 0 if r.returncode == 0 else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="Android 屏幕坐标探针（uiautomator/u2）")
    ap.add_argument("cmd", choices=["info", "tree", "find", "tap"])
    ap.add_argument("--serial", default=None)
    ap.add_argument("--raw", action="store_true", help="强制原生 adb dump（不用 u2）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--limit", type=int, default=80)
    ap.add_argument("--text", default=None)
    ap.add_argument("--id", default=None, help="resource-id 正则")
    ap.add_argument("--cls", default=None, help="class 正则")
    ap.add_argument("--desc", default=None)
    ap.add_argument("--clickable", action="store_true")
    ap.add_argument("--min-w", type=int, default=0, help="最小宽度（抓 0 高/0 宽的坏控件）")
    ap.add_argument("--min-h", type=int, default=0)
    ap.add_argument("--unique", action="store_true")
    ap.add_argument("--tap", action="store_true", help="find 命中后点第一个")
    ap.add_argument("--x", type=int, default=None)
    ap.add_argument("--y", type=int, default=None)
    a = ap.parse_args(argv)

    if a.cmd == "info":
        return cmd_info(a)
    if a.cmd == "tree":
        return cmd_dump(a)
    if a.cmd == "find":
        return cmd_find(a)
    return cmd_tap(a)


if __name__ == "__main__":
    sys.exit(main())
