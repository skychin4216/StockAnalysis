# -*- coding: utf-8 -*-
"""exe 启动内存/耗时基线测量（2026-12-12 转正）。

用途：量化 exe 启动期的工作集峰值与事件循环阻塞时长（`alive 3s` → `alive 10s` 间隔）。
2026-12-12 那轮用它定位并验证了「合并持仓页回退全量 413MB 行情库」问题：
峰值 1,102,260 KB（~1.1GB）→ 修复后 27,443 KB（26.8MB），间隔 33s → 7s。

用法：
    python smalltools/tools/exe_startup_mem.py <exe路径> [秒数]

输出 JSON 到 stdout，同时落 output/exe_startup_mem_<ts>.json。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))   # smalltools/tools → 仓库根


def work_set_kb(pid):
    """读进程工作集（KB）。用 tasklist 的 CSV 输出，跨平台简单。"""
    try:
        out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, timeout=20).stdout
        m = re.search(r'"(\d+)"', out)
        return int(m.group(1)) if m else 0
    except Exception:
        return 0


def main():
    exe = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        ROOT, "AutoQuant", "dist", "AutoQuant-GUI", "AutoQuant-GUI.exe")
    dur = int(sys.argv[2]) if len(sys.argv) > 2 else 60
    if not os.path.isfile(exe):
        print(json.dumps({"error": "exe 不存在", "exe": exe}, ensure_ascii=False))
        return 1

    log_dir = os.path.join(os.path.dirname(os.path.abspath(exe)), "output")
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "gui_stderr.log")
    before = os.path.getsize(log_path) if os.path.isfile(log_path) else 0

    proc = subprocess.Popen([exe], cwd=os.path.dirname(os.path.abspath(exe)))
    pid = proc.pid
    samples = []
    t0 = time.time()
    peak = 0
    while time.time() - t0 < dur:
        try:
            w = work_set_kb(pid)
        except Exception:
            w = 0
        if w:
            peak = max(peak, w)
            samples.append({"t": round(time.time() - t0, 1), "ws_kb": w})
        if proc.poll() is not None:
            break
        time.sleep(1.0)

    # 读日志尾部的 alive 标记
    marks = {}
    tail = ""
    if os.path.isfile(log_path):
        with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
            f.seek(before)
            tail = f.read()
        for m in re.finditer(r"alive (\d+)s", tail):
            marks.setdefault("alive", []).append(m.group(1))

    try:
        proc.terminate()
    except Exception:
        pass

    res = {
        "exe": exe,
        "pid": pid,
        "duration_s": dur,
        "peak_ws_kb": peak,
        "peak_ws_mb": round(peak / 1024.0, 1),
        "samples": samples[-90:],
        "alive_marks": marks,
        "log_tail": tail[-4000:],
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    out_dir = os.path.join(ROOT, "output")
    os.makedirs(out_dir, exist_ok=True)
    fp = os.path.join(out_dir, "exe_startup_mem_%s.json"
                      % time.strftime("%Y%m%d_%H%M%S"))
    with open(fp, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    print("[probe] 落盘: %s" % fp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
