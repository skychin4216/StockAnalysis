# -*- coding: utf-8 -*-
"""exe 实机 UIA 全控件冒烟（逐页签 + 安全按钮点击，动态控件树）。

用法：python smalltools/tools/exe_ui_smoke_sweep.py
输出：output/exe_ui_smoke_sweep.json
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, "output", "exe_ui_smoke_sweep.json")
LOG = os.path.join(ROOT, "AutoQuant", "dist", "AutoQuant-GUI", "output", "gui_stderr.log")
sys.path.insert(0, os.path.join(ROOT, "smalltools", "tools"))
from exe_ui_click_probe import start_dialog_watcher, stop_dialog_watcher  # noqa: E402

SAFE = ("刷新", "重载", "复制", "自检", "查询", "查看", "检测", "扫描", "搜索",
        "全选", "反选", "展开", "折叠", "计算", "重算", "统计", "载入", "读取",
        "打开文件夹", "预览", "校验", "检查", "导出", "分析", "对照", "筛选", "切换")
DANGER = ("下单", "买入", "卖出", "撤单", "改单", "推送", "上传", "删除", "清空",
          "停止", "终止", "重启", "强制", "运行策略", "实盘", "开启", "关闭", "启用",
          "禁用", "保存", "写入", "恢复", "还原", "执行", "提交", "确认", "下载",
          "拟合", "同步", "清仓", "平仓", "挂单", "发单", "模拟", "重置", "换鸟",
          "切实盘", "锁定", "埋伏", "新增", "编辑", "参数")
# 重算/全池扫描类按钮会让冒烟测试本身吃 GB 级内存甚至崩，UI 冒烟只验控件可达性
HEAVY = ("刷新市场图", "刷新热力图", "扫描", "重算", "全量", "一键", "生成")


def find_win():
    from pywinauto import Desktop
    for w in Desktop(backend="uia").windows():
        try:
            t = w.window_text()
            cl = w.class_name()
            if ("智能量化交易系统" in t or (cl == "MainWindow" and "AutoQuant" in t)):
                if w.is_visible():
                    return w
        except Exception:
            pass
    return None


def pid_of(win):
    try:
        return win.process_id()
    except Exception:
        return 0


def ws_kb(pid):
    if not pid:
        return 0
    try:
        out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, timeout=8).stdout
        for line in out.splitlines():
            p = re.findall(r'"([^"]*)"', line)
            if len(p) >= 5 and p[1] == str(pid):
                return int(p[4].replace(",", "").replace(" K", "").strip() or 0)
    except Exception:
        pass
    return 0


def click(win, r, times=2, gap=0.14):
    from pywinauto import mouse
    if hasattr(r, "mid_point"):
        p = r.mid_point()
        x, y = p.x, p.y
    else:
        x, y = (r[0] + r[2]) // 2, (r[1] + r[3]) // 2
    try:
        win.set_focus()
        time.sleep(0.12)
    except Exception:
        pass
    for _ in range(times):
        mouse.click(coords=(x, y))
        time.sleep(gap)


def visible_controls(win):
    out = []
    for c in win.descendants():
        try:
            cl = c.friendly_class_name()
            t = c.window_text().strip()
            r = c.rectangle()
            if not c.is_visible() or r.width() < 5 or r.height() < 5:
                continue
            # TabItem 只从可见 TabControl 取（见 tab_rows），避免混入非当前页残留页签
            if cl in ("Button", "Static", "StatusBar", "CheckBox",
                      "Edit", "ComboBox", "GroupBox") and t:
                out.append({"cls": cl, "text": t[:160],
                            "rect": (r.left, r.top, r.right, r.bottom)})
        except Exception:
            pass
    return out


def tab_controls(win):
    """当前可见的 TabControl，按 top 从上到下（一级页签 → 二级 → 三级）。

    2026-12-27：此前按全树 TabItem 的 y//10 分组，会把构造过的非当前页
    残留页签混进当前层级；Qt UIA 隐藏页的 TabControl 不在 descendants() 中，
    且 TabControl.window_text() 即当前选中页签名，可用来确认切换是否生效。
    """
    out = []
    for tc in win.descendants():
        try:
            if tc.friendly_class_name() != "TabControl" or not tc.is_visible():
                continue
            items = []
            for c in tc.descendants():
                if c.friendly_class_name() != "TabItem":
                    continue
                t = c.window_text().strip()
                r = c.rectangle()
                if t and r.width() >= 5 and r.height() >= 5:
                    items.append({"cls": "TabItem", "text": t[:160],
                                  "rect": (r.left, r.top, r.right, r.bottom)})
            if items:
                out.append((tc.rectangle().top, tc, sorted(items, key=lambda x: x["rect"][0])))
        except Exception:
            pass
    return sorted(out, key=lambda x: x[0])


def tab_rows(win):
    return [items for _, _, items in tab_controls(win)]


def tab_selected(win, row_idx):
    tcs = tab_controls(win)
    return tcs[row_idx][1].window_text().strip() if row_idx < len(tcs) else ""


def log_tail():
    try:
        if os.path.exists(LOG):
            return open(LOG, "r", encoding="utf-8", errors="ignore").read()[-6000:]
    except Exception:
        pass
    return ""


def dialogs():
    from pywinauto import Desktop
    out = []
    for w in Desktop(backend="uia").windows():
        try:
            t = w.window_text().strip()
            if t and w.is_visible() and any(k in t for k in ("错误", "异常", "崩溃", "Traceback", "Warning", "警告")):
                out.append(t[:120])
        except Exception:
            pass
    return out


def main():
    win = find_win()
    proc = None
    if win is None:
        exe = os.path.join(ROOT, "AutoQuant", "dist", "AutoQuant-GUI", "AutoQuant-GUI.exe")
        print("[sweep] 启动 exe: %s" % exe)
        proc = subprocess.Popen([exe], cwd=os.path.dirname(exe))
        for _ in range(60):
            time.sleep(1)
            win = find_win()
            if win is not None:
                break
        if win is None:
            print("[sweep] exe 启动后未出现主窗口")
            return 2
        time.sleep(10)   # 等首屏稳定
        win = find_win() or win
    pid = pid_of(win)
    start_dialog_watcher(win)
    base_log = log_tail()
    base_mem = ws_kb(pid)
    t0 = time.time()
    print("[sweep] pid=%d base_mem=%.0fMB title=%r" % (pid, base_mem / 1024, win.window_text()))
    results = []

    def alive_check(tag):
        nonlocal win
        w = find_win()
        ok = w is not None and pid_of(w) == pid
        if ok:
            win = w
        return ok

    def walk(row_idx, path):
        cur = visible_controls(win)
        rows = tab_rows(win)
        if row_idx >= len(rows):
            return
        for tab in rows[row_idx]:
            name = tab["text"]
            if name in ("最小化", "最大化", "关闭", "还原"):
                continue
            statics_before = [c["text"] for c in cur if c["cls"] in ("Static", "StatusBar")]
            before = time.time()
            try:
                # 页签切换后 UIA 树更新有延迟：确认 TabControl.window_text() 真的变成目标页，
                # 最多重试 3 次；未切换成功就不采控件、不下钻，避免把旧页内容记成新页路径。
                selected = False
                for _try in range(3):
                    click(win, tab["rect"], times=2)
                    for _wait in range(5):
                        time.sleep(0.25)
                        if tab_selected(win, row_idx) == name:
                            selected = True
                            break
                    if selected:
                        break
                ok = alive_check("/".join(path + [name]))
                if not selected or not ok:
                    results.append({"path": "/".join(path + [name]), "row": row_idx,
                                    "alive": ok, "selected": False})
                    print("  %-32s NOT_SELECTED (skip)" % "/".join(path + [name]))
                    continue
                after = visible_controls(win)
                statics = [c["text"] for c in after if c["cls"] in ("Static", "StatusBar")]
                btns = [c["text"] for c in after if c["cls"] == "Button"
                        and c["rect"][0] > 0 and c["rect"][2] - c["rect"][0] < 400]
                changed = (statics != statics_before)
                entry = {
                    "path": "/".join(path + [name]), "row": row_idx, "tab": name,
                    "alive": ok, "changed": changed,
                    "ms": int((time.time() - before) * 1000),
                    "mem_mb": round(ws_kb(pid) / 1024, 1),
                    "statics": statics[:10], "buttons": btns[:30],
                    "safe_clicked": [],                     "skipped_buttons": [
                        b for b in btns if not (any(k in b for k in SAFE)
                                                and not any(k in b for k in DANGER + HEAVY))][:30],
                }
                # 点当前页的安全按钮（最多 5 个）
                cur_map = {}
                for c in after:
                    if c["cls"] == "Button":
                        cur_map.setdefault(c["text"], c["rect"])
                for b in btns:
                    if len(entry["safe_clicked"]) >= 5:
                        break
                    if not (any(k in b for k in SAFE)
                            and not any(k in b for k in DANGER + HEAVY)):
                        continue
                    try:
                        click(win, cur_map[b], times=2, gap=0.12)
                        time.sleep(0.3)
                        ok2 = alive_check(b)
                        now = visible_controls(win)
                        st2 = [c["text"] for c in now if c["cls"] in ("Static", "StatusBar")]
                        entry["safe_clicked"].append({
                            "text": b, "alive": ok2,
                            "status": (st2[0][:80] if st2 else "")})
                    except Exception as e:
                        entry["safe_clicked"].append({"text": b, "error": str(e)[:120]})
                results.append(entry)
                print("  %-32s alive=%s chg=%s mem=%.0fMB btn=%d safe=%d | %s" % (
                    entry["path"], ok, changed, entry["mem_mb"], len(btns),
                    len(entry["safe_clicked"]), (statics[0][:40] if statics else "—")))
                # 下钻：只走当前可见 TabControl 提供的下一层（不再按全树 y 坐标拼伪路径）
                if row_idx + 1 < len(tab_rows(win)):
                    walk(row_idx + 1, path + [name])
            except Exception as e:  # noqa: BLE001
                results.append({"path": "/".join(path + [name]), "error": traceback.format_exc(limit=2)[:300]})
                print("  %-32s ERROR %s" % (name, str(e)[:80]))

    walk(0, [])
    after_log = log_tail()
    new_err = [l for l in after_log.splitlines()
               if l not in base_log.splitlines()
               and any(k in l for k in ("Traceback", "Error", "Exception", "CRITICAL"))]
    crash = not alive_check("final")
    dlgs = dialogs()
    dismissed = stop_dialog_watcher()
    summary = {
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "pid": pid, "title": win.window_text(),
        "auto_dismissed_dialogs": dismissed,
        "base_mem_mb": round(base_mem / 1024, 1),
        "end_mem_mb": round(ws_kb(pid) / 1024, 1),
        "tabs_clicked": len(results),
        "tabs_alive": sum(1 for r in results if r.get("alive")),
        "tabs_changed": sum(1 for r in results if r.get("changed")),
        "safe_buttons_clicked": sum(len(r.get("safe_clicked", [])) for r in results),
        "crashed": crash, "error_dialogs": dlgs,
        "new_stderr_errors": new_err[-15:],
        "duration_s": round(time.time() - t0, 1),
        "results": results,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    print("\n=== 页签 %d/%d 存活 / %d 内容变化 | 安全按钮 %d 次 | 自动确认弹窗 %d | 崩溃=%s | 残留弹窗=%d | stderr新错误=%d | %.1fs ===" % (
        summary["tabs_alive"], summary["tabs_clicked"], summary["tabs_changed"],
        summary["safe_buttons_clicked"], len(dismissed), crash, len(dlgs),
        len(new_err), summary["duration_s"]))
    for e in new_err[-8:]:
        print("  ERR", e[:180])
    print("报告 ->", OUT)
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
        except Exception:
            pass
    return 0 if (not crash and not new_err and not dlgs) else 1


if __name__ == "__main__":
    sys.exit(main())
