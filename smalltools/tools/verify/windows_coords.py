# -*- coding: utf-8 -*-
"""Windows 桌面坐标探针（pywinauto UIA + Win32，2026-12-14）。

## 为什么
exe（AutoQuant-GUI）的「按钮点不到 / 控件 0 高 / 弹窗错位」只有控件矩形能定量说明。
截图看不出是 padding 还是 layout 高度被压成 0；UIA 的 `rectangle` 直接给屏幕像素。

## 为什么不用「Layout Inspector / weditor」看 Windows
这两个都是 **Android 专用**（weditor 走 atx/uiautomator，Layout Inspector 在 Android Studio 内
读布局层级的 dp 值，且需要可调试进程）。Windows 侧唯一可靠通道是 **pywinauto(UIA) + Win32**。

## 用法
```
python smalltools/tools/verify/windows_coords.py dpi
python smalltools/tools/verify/windows_coords.py list  --title "AutoQuant"
python smalltools/tools/verify/windows_coords.py find  --title "AutoQuant" --text 选股
python smalltools/tools/verify/windows_coords.py find  --title "AutoQuant" --type Button --clickable
python smalltools/tools/verify/windows_coords.py rect  --title "AutoQuant"
python smalltools/tools/verify/windows_coords.py click --title "AutoQuant" --text 选股
```
`--json` 机器可读；所有坐标是**屏幕物理像素**（脚本先声明 DPI aware，避免 125%/150% 缩放偏差）。

## 坐标口径
- `rect=(L,T,R,B)`，中心 `((L+R)//2, (T+B)//2)`，可直接喂 `pywinauto.mouse.click`。
- 高 DPI 未声明感知时，Windows 会把坐标「虚拟化」到 96DPI，和实际像素差 1.25/1.5 倍 →
  本脚本启动即 `SetProcessDpiAwareness(2)`，与 exe 的真实像素一致。
- exe 用 PyQt，很多控件是自绘（QWidget 无 UIA 子节点）→ 抓不到时用 `--type` 收窄或退回
  `exe-uia-selftest` skill 里的 UIA 控件树导出（`pywinauto` 的 `print_control_identifiers`）。
"""
import argparse
import json
import re
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# 先声明 DPI 感知，否则 rect 与实际像素差缩放倍数（必须在导入 pywinauto 前）
try:
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)     # PER_MONITOR_AWARE_V2
    except Exception:                                          # noqa: BLE001
        ctypes.windll.user32.SetProcessDPIAware()
except Exception:                                              # noqa: BLE001
    pass


def _desktop():
    try:
        from pywinauto import Desktop
    except Exception as e:                                     # noqa: BLE001
        raise SystemExit("✗ 未装 pywinauto（pip install pywinauto）：%s" % e)
    return Desktop(backend="uia")


def _center(r):
    try:
        return ((r.left + r.right) // 2, (r.top + r.bottom) // 2)
    except Exception:                                          # noqa: BLE001
        return (None, None)


def cmd_dpi(_a):
    import ctypes
    user32 = ctypes.windll.user32
    try:
        w, h = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    except Exception:                                          # noqa: BLE001
        w = h = -1
    try:
        dpi = user32.GetDpiForSystem()
    except Exception:                                          # noqa: BLE001
        dpi = 96
    print("screen      : %dx%d" % (w, h))
    print("dpi         : %d (scale %.0f%%)" % (dpi, dpi / 96.0 * 100))
    print("note        : 脚本已 DPI-aware，rect 与物理像素一致")
    return 0


def _match_window(win, a):
    title = win.window_text() or ""
    if a.title and not re.search(a.title, title):
        return False
    return True


def cmd_list(a):
    d = _desktop()
    rows = []
    for w in d.windows():
        if not _match_window(w, a):
            continue
        try:
            r = w.rectangle()
        except Exception:                                      # noqa: BLE001
            continue
        rows.append({"title": (w.window_text() or "")[:60],
                     "cls": w.class_name(), "rect": (r.left, r.top, r.right, r.bottom),
                     "size": (r.width(), r.height()), "center": _center(r)})
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0
    for r in rows:
        print("%-58s %-16s %s size=%dx%d center=%s" % (
            r["title"], r["cls"][:16], r["rect"], r["size"][0], r["size"][1], r["center"]))
    if not rows:
        print("✗ 无匹配窗口（--title 是正则，可先不加参数看全部）")
        return 3
    return 0


def _find_window(a):
    d = _desktop()
    cands = [w for w in d.windows() if _match_window(w, a)]
    if not cands:
        raise SystemExit("✗ 无匹配窗口：--title %r" % (a.title or ""))
    return cands[0]


def cmd_rect(a):
    w = _find_window(a)
    try:
        r = w.rectangle()
    except Exception as e:                                     # noqa: BLE001
        raise SystemExit("✗ 取窗口矩形失败：%s" % e)
    info = {"title": w.window_text(), "cls": w.class_name(),
            "rect": (r.left, r.top, r.right, r.bottom),
            "size": (r.width(), r.height()), "center": _center(r)}
    print(json.dumps(info, ensure_ascii=False, indent=1) if a.json else
          "%s\n rect=%s size=%dx%d center=%s" % (
              info["title"], info["rect"], info["size"][0], info["size"][1], info["center"]))
    return 0


def _descendants(w):
    try:
        return w.descendants()
    except Exception as e:                                     # noqa: BLE001
        raise SystemExit("✗ 遍历控件失败（部分纯自绘窗口无 UIA 树）：%s" % e)


def _match_ctrl(c, a):
    try:
        name = c.window_text() or ""
        if a.text and a.text not in name:
            return False
        if a.type:
            ct = getattr(c.element_info, "control_type", "") or ""
            if a.type.lower() not in ct.lower():
                return False
        if a.clickable and not c.is_enabled():
            return False
    except Exception:                                          # noqa: BLE001
        return False
    return bool(a.text or a.type or a.clickable)


def cmd_find(a):
    w = _find_window(a)
    rows = []
    for c in _descendants(w):
        if not _match_ctrl(c, a):
            continue
        try:
            r = c.rectangle()
            ct = getattr(c.element_info, "control_type", "") or ""
        except Exception:                                      # noqa: BLE001
            continue
        rows.append({"text": (c.window_text() or "")[:40], "type": ct,
                     "auto_id": getattr(c.element_info, "automation_id", "") or "",
                     "rect": (r.left, r.top, r.right, r.bottom),
                     "size": (r.width(), r.height()), "center": _center(r)})
    if a.json:
        print(json.dumps(rows[: a.limit], ensure_ascii=False, indent=1))
        return 0 if rows else 3
    if not rows:
        print("✗ 未命中（text 是包含匹配；PyQt 自绘控件可能不在 UIA 树里）")
        return 3
    for i, r in enumerate(rows[: a.limit]):
        print("%-3d %-14s %-28s %s size=%dx%d center=%s" % (
            i, r["type"][:14], r["text"][:28], r["rect"], r["size"][0], r["size"][1], r["center"]))
    if a.click:
        x, y = rows[0]["center"]
        from pywinauto import mouse
        mouse.click(coords=(x, y))
        print("→ click %s" % ((x, y),))
    return 0


def cmd_click(a):
    w = _find_window(a)
    if a.x is not None and a.y is not None:
        x, y = a.x, a.y
    else:
        target = None
        for c in _descendants(w):
            if _match_ctrl(c, a):
                target = c
                break
        if target is None:
            print("✗ 找不到目标控件，未点击")
            return 3
        r = target.rectangle()
        x, y = _center(r)
        print("目标 %s → %s" % ((target.window_text() or "")[:20], (x, y)))
    from pywinauto import mouse
    mouse.click(coords=(x, y))
    print("click %s" % ((x, y),))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Windows 桌面坐标探针（pywinauto UIA）")
    ap.add_argument("cmd", choices=["dpi", "list", "find", "rect", "click"])
    ap.add_argument("--title", default=None, help="窗口标题正则")
    ap.add_argument("--text", default=None, help="控件文字（包含匹配）")
    ap.add_argument("--type", default=None, help="UIA control_type（Button/Edit/...）")
    ap.add_argument("--clickable", action="store_true", help="只列 enabled 控件")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--limit", type=int, default=60)
    ap.add_argument("--click", action="store_true", help="find 命中后点第一个")
    ap.add_argument("--x", type=int, default=None)
    ap.add_argument("--y", type=int, default=None)
    a = ap.parse_args(argv)
    return {"dpi": cmd_dpi, "list": cmd_list, "find": cmd_find,
            "rect": cmd_rect, "click": cmd_click}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
