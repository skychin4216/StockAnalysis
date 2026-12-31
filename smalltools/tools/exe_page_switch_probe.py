# -*- coding: utf-8 -*-
"""exe 任意页面切换 UIA 自测工具（2026-12-30，可自己命令运行）。

用法：
  python smalltools/tools/exe_page_switch_probe.py
  python smalltools/tools/exe_page_switch_probe.py --tabs "股池,自动交易,命令表" --out output/my_probe.json

判据：每页点击是否生效、是否出现「加载中/加载失败/Traceback」、内存 Δ 是否 >100MB；
输出可见标题/状态文案作为「点了确实渲染」证据，不靠截图。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_EXE = os.path.join(ROOT, "AutoQuant", "dist", "AutoQuant-GUI", "AutoQuant-GUI.exe")
ERROR_KEYS = ("加载中", "加载失败", "Traceback", "UnboundLocalError", "AttributeError")
PRIMARY = ("工作台", "股池", "持仓", "远程", "自动交易", "命令表", "我的")


def rss_mb(pid):
    try:
        import psutil
        return round(psutil.Process(pid).memory_info().rss / 1024 / 1024, 1)
    except Exception:  # noqa: BLE001
        return -1.0


def find_window():
    from pywinauto import Desktop
    for _ in range(60):
        for x in Desktop(backend="uia").windows():
            try:
                if "智能量化交易系统" in x.window_text():
                    return x
            except Exception:
                pass
        time.sleep(0.5)
    return None


def click_item(win, cls, txt, double=False, retries=3):
    from pywinauto import mouse
    for attempt in range(retries):
        for c in win.descendants():
            try:
                if c.friendly_class_name() == cls and c.window_text().strip() == txt:
                    p = c.rectangle().mid_point()
                    if double:
                        mouse.double_click(coords=(p.x, p.y))
                    else:
                        mouse.click(coords=(p.x, p.y))
                        mouse.click(coords=(p.x, p.y))
                    return True
            except Exception:  # noqa: BLE001
                pass
        try:
            win.set_focus()
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.2)
    return False


def snapshot_texts(win, limit=5):
    out = []
    for c in win.descendants():
        try:
            if c.friendly_class_name() in ("Static", "Header"):
                s = c.window_text().strip()
                if s and s not in out and len(s) < 160:
                    out.append(s)
                    if len(out) >= limit:
                        break
        except Exception:  # noqa: BLE001
            pass
    return out


def debug_cmd(port, cmd, timeout=15):
    import socket
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    try:
        s.sendall(cmd.encode("utf-8"))
        return json.loads(s.recv(8192).decode("utf-8", "ignore") or "{}")
    finally:
        s.close()


def run(exe, tabs, out_path=None, wait=0.7, mode="auto"):
    import socket
    env = os.environ.copy()
    port = 17890
    if mode in ("auto", "debug"):
        # 找空闲本地端口，启用 exe 进程内切页调试通道（无交互桌面也能测）
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
        env["AQ_DEBUG_PORT"] = str(port)
    p = subprocess.Popen([exe], env=env)
    report = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "exe": exe, "mode": mode,
              "base_mb": None, "pages": [], "errors": [], "memory_spikes": []}
    try:
        win = find_window()
        if win is None:
            report["errors"].append("主窗口未出现")
            return report
        win.set_focus(); time.sleep(0.8)
        report["base_mb"] = rss_mb(p.pid)
        mode_used = "debug"
        if mode == "uia":
            mode_used = "uia"
        elif mode == "auto":
            try:
                debug_cmd(port, "list", timeout=3)
            except Exception:  # noqa: BLE001
                mode_used = "uia"
        report["mode_used"] = mode_used
        for tab in tabs:
            t0 = time.time()
            extra = {}
            if mode_used == "debug":
                try:
                    ans = debug_cmd(port, "goto " + tab)
                    ok = bool(ans.get("ok"))
                    extra = {"goto_ms": ans.get("ms"), "top": ans.get("top")}
                except Exception as e:  # noqa: BLE001
                    ok, extra = False, {"err": str(e)[:120]}
            else:
                ok = click_item(win, "TabItem", tab)
            time.sleep(wait)
            mb = rss_mb(p.pid)
            prev = report["pages"][-1]["mb"] if report["pages"] else report["base_mb"]
            delta = round(mb - prev, 1) if mb > 0 and prev > 0 else 0.0
            txts = snapshot_texts(win)
            bad = [s for s in txts if any(k in s for k in ERROR_KEYS)]
            rec = {"tab": tab, "clicked": ok, "sec": round(time.time() - t0, 2),
                   "mb": mb, "delta_mb": delta, "head": txts[:3], "bad": bad}
            rec.update(extra)
            report["pages"].append(rec)
            if not ok or bad:
                report["errors"].append(tab + (":未点中" if not ok else ":" + "/".join(bad)))
            if delta > 100:
                report["memory_spikes"].append({"tab": tab, "delta_mb": delta})
            print("  %-14s ok=%-5s %5.2fs %7.1fMB Δ%+6.1fMB %s"
                  % (tab, ok, rec["sec"], mb, delta, ("⛔" + bad[0][:40]) if bad else (txts[0][:40] if txts else "")))
        report["peak_mb"] = max([x["mb"] for x in report["pages"]] + [report["base_mb"]])
    finally:
        p.terminate()
        try:
            p.wait(timeout=8)
        except Exception:  # noqa: BLE001
            p.kill()
    if out_path:
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=1)
    print("汇总：%d 页，异常 %d，内存跳升 %d，峰值 %.1fMB"
          % (len(report["pages"]), len(report["errors"]),
             len(report["memory_spikes"]), report.get("peak_mb", -1)))
    return report


def main():
    ap = argparse.ArgumentParser(description="exe 页面切换 UIA 自测")
    ap.add_argument("exe", nargs="?", default=DEFAULT_EXE)
    ap.add_argument("--tabs", default=",".join(PRIMARY), help="逗号分隔 TabItem 标题")
    ap.add_argument("--out", default="", help="报告 JSON 路径")
    ap.add_argument("--wait", type=float, default=0.7)
    ap.add_argument("--mode", choices=("auto", "debug", "uia"), default="auto",
                    help="auto=优先进程内调试通道，无交互桌面可用；uia=鼠标点击")
    a = ap.parse_args()
    rep = run(a.exe, [x.strip() for x in a.tabs.split(",") if x.strip()],
              a.out or None, wait=a.wait, mode=a.mode)
    sys.exit(0 if not rep["errors"] and not rep["memory_spikes"] else 1)


if __name__ == "__main__":
    main()
