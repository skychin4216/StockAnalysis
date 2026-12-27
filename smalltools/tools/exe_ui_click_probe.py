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
import threading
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
        # 只匹配真主窗口；frozen exe 的 UIA 标题可能为 "AutoQuant-GUI"（非源码里的
        # "AutoQuant - 智能量化交易系统"），需同时按 MainWindow 类名匹配。
        if "智能量化交易系统" in t or (w.class_name() == "MainWindow" and "AutoQuant" in t):
            return w
    return None


# ── 模态弹窗自动确认看门狗（冒烟时点按钮常弹「提示/确认」框，不点 OK 会卡死）──
OK_LABELS = ("确定", "确认", "OK", "Ok", "ok", "是(&Y)", "是", "Yes", "知道了", "关闭")
DISMISSED = []          # [(title, button_or_action)]
_WATCH_STOP = threading.Event()
_WATCH_THREAD = None


def _dismiss_one(dlg):
    """点击该弹窗的 OK/确定按钮；找不到则按 Enter/Esc。"""
    import pywinauto
    title = dlg.window_text().strip()[:100]
    try:
        dlg.set_focus()
    except Exception:
        pass
    btns = []
    for c in dlg.descendants():
        try:
            if c.friendly_class_name() == "Button":
                btns.append((c.window_text().strip(), c))
        except Exception:
            pass
    # 按优先级匹配（先 OK/确定，最后才是「关闭」），避免误点标题栏关闭钮
    for key in OK_LABELS:
        for t, c in btns:
            if t == key or (key != "关闭" and key in t):
                try:
                    c.invoke()
                except Exception:
                    r = c.rectangle()
                    p = r.mid_point()
                    pywinauto.mouse.click(coords=(p.x, p.y))
                    time.sleep(0.1)
                    pywinauto.mouse.click(coords=(p.x, p.y))
                DISMISSED.append((title, t))
                return True
    try:
        dlg.type_keys("{ENTER}")
        DISMISSED.append((title, "ENTER"))
        return True
    except Exception:
        pass
    try:
        dlg.type_keys("{ESC}")
        DISMISSED.append((title, "ESC"))
        return True
    except Exception:
        return False


DIALOG_CLASSES = ("QMessageBox", "QDialog", "QFileDialog", "QInputDialog", "QProgressDialog")


def _nested_dialogs(main_win, main_handle):
    """Qt 的 QMessageBox/QDialog 可能不是顶层窗口，而是主窗口 UIA 树里的嵌套 Dialog。

    只认明确的 Qt 对话框类且含 OK/确定类按钮，避免把 tooltip 气泡误判成弹窗按 ENTER。
    """
    out = []
    try:
        for c in main_win.descendants():
            try:
                if c.friendly_class_name() != "Dialog":
                    continue
                cls = c.class_name()
                handle = getattr(c, "handle", None)
                if cls == "MainWindow" or handle == main_handle or cls not in DIALOG_CLASSES:
                    continue
                if any(x.friendly_class_name() == "Button"
                       and any(k in x.window_text().strip() for k in OK_LABELS)
                       for x in c.descendants()):
                    out.append(c)
            except Exception:
                continue
    except Exception:
        pass
    return out


def _watch_loop(main_pid, main_handle, interval, main_win=None):
    from pywinauto import Desktop
    while not _WATCH_STOP.is_set():
        try:
            # ① 顶层同 PID 弹窗
            for w in Desktop(backend="uia").windows():
                try:
                    if w.process_id() != main_pid or w.handle == main_handle:
                        continue
                    if not w.is_visible():
                        continue
                    t = w.window_text().strip()
                    cls = w.class_name()
                    if not t and cls not in ("#32770", "Qt5QDialog"):
                        continue
                    # 只处理本 exe 进程的弹窗，不碰 IDE / QMT / 资源管理器
                    _dismiss_one(w)
                except Exception:
                    continue
            # ② 嵌套在主窗口树里的 Qt QMessageBox/QDialog（实测「预览订单」即此类）
            if main_win is not None:
                for dlg in _nested_dialogs(main_win, main_handle):
                    try:
                        _dismiss_one(dlg)
                    except Exception:
                        continue
        except Exception:
            pass
        _WATCH_STOP.wait(interval)


def start_dialog_watcher(main_win, interval=0.35):
    """启动同 PID 模态弹窗自动点 OK 看门狗；返回线程。"""
    global _WATCH_THREAD
    stop_dialog_watcher()
    _WATCH_STOP.clear()
    DISMISSED.clear()
    try:
        pid, handle = main_win.process_id(), main_win.handle
    except Exception:
        return None
    _WATCH_THREAD = threading.Thread(target=_watch_loop,
                                     args=(pid, handle, interval, main_win), daemon=True)
    _WATCH_THREAD.start()
    return _WATCH_THREAD


def stop_dialog_watcher():
    _WATCH_STOP.set()
    t = _WATCH_THREAD
    if t is not None and t.is_alive():
        t.join(timeout=2)
    return list(DISMISSED)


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
    start_dialog_watcher(win)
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
    dismissed = stop_dialog_watcher()
    if dismissed:
        print("[probe] 自动确认弹窗 %d 个: %s" % (len(dismissed), dismissed[:5]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
