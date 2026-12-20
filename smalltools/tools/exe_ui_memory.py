# -*- coding: utf-8 -*-
"""exe UI 逐页内存 profiling（2026-12-13 转正）。

用途：逐页点击 exe 的一级/二级页，每页后采进程工作集（tasklist），定位
      「只有点开某页才触发的全量 load_store()」——启动 profiling 抓不到这类问题
      （页面是 LazyTab，不点就不加载）。

2026-12-13 用它抓出两处残留全量加载：
    · 「巡诊」页 +807MB（ambush_patrol_tab → patrol_fwd.load_store 全量）
    · 「技术扫描」页 +707MB（indicator_tab.compute_indicators 全量）
  两处均已改按票分片（详见手册 §166.7）。

用法：
    python smalltools/tools/exe_ui_memory.py <exe路径>
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # 仓库根
PYSPY = r"C:\Users\sky1c\AppData\Roaming\Python\Python313\Scripts\py-spy.exe"


def ws_kb(pid):
    out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/FO", "CSV", "/NH"],
                         capture_output=True, text=True, timeout=10).stdout
    for line in out.splitlines():
        if not line.strip():
            continue
        # CSV: "映像名称","PID","会话名","会话#","内存使用"
        parts = re.findall(r'"([^"]*)"', line)
        if len(parts) >= 5 and parts[1] == str(pid):
            return int(parts[4].replace(",", "").replace(" K", "").strip() or 0)
    return 0


def find_win():
    from pywinauto import Desktop
    for w in Desktop(backend="uia").windows():
        try:
            if "智能量化交易系统" in w.window_text():
                return w
        except Exception:
            pass
    return None


def click_tab(win, name):
    from pywinauto import mouse
    for c in win.descendants():
        try:
            if c.friendly_class_name() == "TabItem" and c.window_text().strip() == name:
                r = c.rectangle()
                p = r.mid_point()
                mouse.click(coords=(p.x, p.y))
                time.sleep(0.12)
                mouse.click(coords=(p.x, p.y))
                return True
        except Exception:
            pass
    return False


def main():
    exe = sys.argv[1]
    proc = subprocess.Popen([exe], cwd=os.path.dirname(os.path.abspath(exe)))
    pid = proc.pid
    print("[probe] pid=%d" % pid)
    for _ in range(45):
        time.sleep(1)
        win = find_win()
        if win and ws_kb(pid) > 50000:
            break
    if not win:
        print("[probe] 窗口未出现")
        return 2
    time.sleep(5)   # 等启动稳定
    base = ws_kb(pid)
    print("[probe] 启动稳定后: %d KB (%.0f MB)" % (base, base / 1024))

    # 先点「量化选股」展开二级页（第一次点击常被激活吃掉，多点几次）
    for _ in range(3):
        click_tab(win, "量化选股")
        time.sleep(1.2)
        win = find_win() or win
    # 列出实际可见的二级页
    visible = []
    for c in win.descendants():
        try:
            if c.friendly_class_name() == "TabItem":
                t = c.window_text().strip()
                if t:
                    visible.append(t)
        except Exception:
            pass
    print("[probe] 可见页: %s" % visible)

    pages = ["持仓", "回溯", "统计", "雷达", "巡诊", "技术扫描", "策略", "四周期刷新"]
    prev = ws_kb(pid)
    print("[probe] 展开量化选股后: %.0f MB" % (prev / 1024))
    for page in pages:
        ok = click_tab(win, page)
        if not ok:
            print("[probe] %-12s 找不到" % page)
            continue
        time.sleep(2.0)   # 给懒加载足够时间
        cur = ws_kb(pid)
        delta = (cur - prev) / 1024
        print("[probe] %-12s %8.0f MB  Δ%+.0f MB" % (page, cur / 1024, delta))
        prev = cur
        win = find_win() or win
    try:
        proc.terminate()
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
