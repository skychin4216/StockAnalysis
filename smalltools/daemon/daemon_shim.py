# -*- coding: utf-8 -*-
"""守护协作式监督进程（2026-12-28）。

由 daemon_ctl.start_one() 拉起，负责派生真正的守护子进程并轮询
`run/stop/stop_<tag>.flag`。收到停止标记后只终止**自己派生的子进程**，
不调用 taskkill、不触碰外部进程 —— 解决 IDE 安全沙箱禁止跨进程
taskkill 后 `daemon_ctl.py restart` 失效的问题。

用法（仅 daemon_ctl 内部调用）：
    python -u daemon_shim.py <tag> --module <mod> [args...]
    python -u daemon_shim.py <tag> --script <path.py> [args...]
"""
from __future__ import annotations

import os
import subprocess
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)
from daemon import daemon_health as DH  # noqa: E402


def main():
    if len(sys.argv) < 4 or sys.argv[2] not in ("--module", "--script"):
        print("usage: daemon_shim.py <tag> --module|--script <target> [args...]", flush=True)
        return 2
    tag, kind, target = sys.argv[1], sys.argv[2], sys.argv[3]
    args = sys.argv[4:]
    DH.clear_stop(tag)
    if kind == "--module":
        cmd = [sys.executable, "-u", "-m", target] + args
        cwd = os.path.join(_ROOT, "AutoQuant")
    else:
        # 2026-12-28 修：daemon_ctl 传的是相对 _HERE 的 script（如 publish_candidates.py /
        # daemon/holdings_flow_daemon.py）；旧版直接把相对路径交给 cwd=_HERE 的 Popen，
        # 解析成 smalltools/daemon/publish_candidates.py 而不存在 → 子进程秒退、
        # watchdog 每 3 分钟「25s 未建立心跳」反复杀。统一先拼成绝对路径。
        script = target if os.path.isabs(target) else os.path.join(_HERE, target)
        if not os.path.isfile(script):
            print("[shim:%s] 脚本不存在: %s" % (tag, script), flush=True)
            return 2
        cmd = [sys.executable, "-u", script] + args
        cwd = _HERE
    env = {**os.environ}
    env.setdefault("COS_INSECURE_TLS", "1")
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    child = subprocess.Popen(cmd, cwd=cwd, env=env, creationflags=flags)
    print("[shim:%s] child pid=%d cmd=%s" % (tag, child.pid, " ".join(cmd[:4])), flush=True)
    try:
        while True:
            if DH.stop_requested(tag, child.pid):
                print("[shim:%s] 收到协作停止标记，终止子进程 %d" % (tag, child.pid), flush=True)
                child.terminate()
                try:
                    child.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=5)
                break
            if child.poll() is not None:
                print("[shim:%s] 子进程退出 rc=%s" % (tag, child.returncode), flush=True)
                break
            time.sleep(0.5)
    finally:
        DH.clear_stop(tag)
        try:
            os.remove(DH._read_pid_path(tag) if hasattr(DH, "_read_pid_path")
                      else os.path.join(DH.RUN, "_daemon_%s.pid" % tag))
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
