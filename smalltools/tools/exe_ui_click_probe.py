# -*- coding: utf-8 -*-
"""exe 界面实机点击探针（2026-12-12 转正）。

用途：用 pywinauto UIA **实机点一遍** exe 界面，验证按钮存在、点击生效、状态文案变化。
承接手册 §165.5「exe 的 UI 改动必须实机点一遍」的纪律（读码看不出「点了没反应」的类型）。
2026-12-12 用它验证了「自动交易 → 交易与运维 → ☁ 下载 7 包 → 拟合 → 上传参数」按钮。

用法：
    python smalltools/tools/exe_ui_click_probe.py <exe路径> [reuse]
    # reuse = 复用已运行的实例（不重启 exe）

注意：第一次 mouse.click 常被窗口激活吃掉，需点第二次才生效。
"""

from __future__ import annotations

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # 仓库根
OUT = os.path.join(ROOT, "output", "diagrams")
os.makedirs(OUT, exist_ok=True)


def find_window():
    from pywinauto import Desktop
    for w in Desktop(backend="uia").windows():
        try:
            t = w.window_text()
        except Exception:
            continue
        if "智能量化交易系统" in t:   # 只匹配真主窗口，排除资源管理器标题里的 "AutoQuant-GUI_old"
            return w
    return None


def dump_controls(win, keys):
    """列出控件树里含指定关键词的控件。"""
    out = []
    for c in win.descendants():
        try:
            cls = c.friendly_class_name()
            txt = c.window_text()
        except Exception:
            continue
        if txt and any(k in txt for k in keys):
            out.append((cls, txt, c.rectangle()))
    return out


def click_rect(r, times=2):
    from pywinauto import mouse
    pt = r.mid_point()
    for _ in range(times):
        mouse.click(coords=(pt.x, pt.y))
        time.sleep(0.4)


def main():
    exe = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        ROOT, "AutoQuant", "dist", "AutoQuant-GUI", "AutoQuant-GUI.exe")
    reuse = len(sys.argv) > 2 and sys.argv[2] == "reuse"

    win = find_window()
    if win is None:
        if reuse:
            print("[probe] 无实例可复用")
            return 2
        print("[probe] 启动 exe: %s" % exe)
        os.startfile(exe)
        for _ in range(30):
            time.sleep(1)
            win = find_window()
            if win is not None:
                break
        time.sleep(8)
    if win is None:
        print("[probe] 未找到主窗口")
        return 2
    print("[probe] 主窗口: %r" % win.window_text())
    try:
        win.set_focus()
    except Exception:
        pass
    time.sleep(1.5)

    # ① 点「自动交易」
    hits = dump_controls(win, ("自动交易",))
    for cls, txt, r in hits:
        print("[probe] 点击一级页 %r [%s] @ %s" % (txt, cls, r))
        click_rect(r)
        time.sleep(3.0)
        break
    win = find_window() or win

    # ② 点「交易与运维」
    hits = dump_controls(win, ("交易与运维",))
    if not hits:
        print("[probe] 未找到「交易与运维」；当前可见控件：")
        for cls, txt, r in dump_controls(win, ("交易", "运维", "QMT", "持仓", "委托")):
            print("    [%s] %r %s" % (cls, txt, r))
        shot = os.path.join(OUT, "exe_ops_%s.png" % time.strftime("%Y%m%d_%H%M%S"))
        try:
            win.capture_as_image().save(shot)
            print("[probe] 截图: %s" % shot)
        except Exception as e:
            print("[probe] 截图失败: %s" % e)
        return 3
    for cls, txt, r in hits:
        print("[probe] 点击二级页 %r [%s] @ %s" % (txt, cls, r))
        click_rect(r)
        time.sleep(3.0)
        break
    win = find_window() or win

    shot = os.path.join(OUT, "exe_ops_page_%s.png" % time.strftime("%Y%m%d_%H%M%S"))
    try:
        win.capture_as_image().save(shot)
        print("[probe] 截图: %s" % shot)
    except Exception as e:
        print("[probe] 截图失败: %s" % e)

    # ③ 找云端同步按钮
    hits = dump_controls(win, ("下载 7 包", "云端同步", "拟合"))
    if not hits:
        print("[probe] 未找到云端同步按钮")
        return 4
    for cls, txt, r in hits:
        print("[probe] 找到按钮 %r [%s] @ %s" % (txt, cls, r))
    btn = [h for h in hits if "下载 7 包" in h[1]] or hits
    cls, txt, r = btn[0]
    print("[probe] 点击按钮 %r" % txt)
    click_rect(r)
    time.sleep(4.0)

    # ④ 看状态文本
    win = find_window() or win
    for cls, t2, r2 in dump_controls(win, ("云端同步进行中", "已结束", "就绪", "下载新数据")):
        print("[probe] 状态: [%s] %r" % (cls, t2))
    shot = os.path.join(OUT, "exe_cloud_clicked_%s.png" % time.strftime("%Y%m%d_%H%M%S"))
    try:
        win.capture_as_image().save(shot)
        print("[probe] 点击后截图: %s" % shot)
    except Exception as e:
        print("[probe] 截图失败: %s" % e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
