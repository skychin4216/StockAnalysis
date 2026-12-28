# -*- coding: utf-8 -*-
"""bridge 守护（2026-09-19）：把「本机 API」+「COS 中继轮询」合成**一个**守护进程。

背景：APK 走 COS 中继提交任务（如 push.round），链路需要两个常驻进程：
    data_service.py  本机 HTTP API（127.0.0.1:8888，仅回环，不暴露局域网）
    relay_worker.py  轮询 COS stockanalysis/bridge/pc/inbox → 调本机 API → 写应答
两者是强依赖（relay 没有本机 API 就空转），却要分别启动/分别看日志，容易漏启
（本次 APK 推送失败的真正原因就是没人启动它们）。故合并为一个守护：

    python smalltools/daemon/bridge_daemon.py   # 常驻：拉起两个子进程并监管（崩溃自动重启）

子进程 stdout/stderr 继承本进程（由 daemon_start.ps1 重定向到 _daemon_bridge.log）。
停止时 daemon_stop.ps1 用 Stop-Tree 杀进程树，子进程一起退出。
"""
import os
import shutil
import subprocess
import sys
import time

# 2026-12-16：Windows 下不给 CREATE_NO_WINDOW 会给子进程开控制台窗口 →
# GUI 里表现为「黑色 cmd 框一闪即逝」。守护内所有派生进程统一隐藏窗口。
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) \
    if os.name == "nt" else 0

# 2026-12-02：搬到 daemon/ 后按两级目录重新定位仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _HERE
ROOT = _ROOT
AUTO = os.path.join(ROOT, "AutoQuant")
PY = sys.executable

CHILDREN = (
    ("datasvc", ["-u", "-m", "ui.data_service"]),
    ("relay", ["-u", "-m", "ui.relay_worker"]),
)
CHECK_INTERVAL = 10

# 2026-10-07：CodeBuddy OpenAI 兼容桥（原 E:\Android\codebuddy_bridge，已迁移到 external/）
# 一并纳入本守护监管，崩溃自动拉起；监听 127.0.0.1:8787，被 ai_config(codebuddy provider) /
# refine_picks.py --codebuddy 消费。
NODE = shutil.which("node") or "node"
BRIDGE_DIR = os.path.join(ROOT, "external", "codebuddy_bridge")
CHILDREN_NODE = (
    ("cbbridge", ["openai_bridge.mjs"]),
)

# 2026-09-22：周期心跳（秒）。
# 原先本守护**只在子进程崩溃/重启时**写日志 —— 手机端不轮询时长时间无输出，
# `daemon_ctl.py status` 便按日志心跳误判为 stale（实测进程完全健康：
# PID 存活、CPU 正常、两个子进程都在）。故补一条周期心跳，
# 让健康探测以「进程真实活性 + 子进程存活」为准，而不是「最近有没有业务日志」。
HEARTBEAT = 600


def _spawn(tag, args):
    p = subprocess.Popen([PY] + args, creationflags=_NOWIN, cwd=AUTO,
                         env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    print("[bridge] 子进程 %s 已启动 pid=%d" % (tag, p.pid), flush=True)
    return p


def _spawn_node(tag, args):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    # 2026-12-28：从 ~/.codebuddy/accounts.json 自动注入当前账户的 CodeBuddy 环境变量，
    # 不再依赖 Windows 用户环境变量是否已刷新到守护进程。
    try:
        from util import codebuddy_accounts as _CA
        if _CA.load_config().get("accounts"):
            env.update(_CA.env_for())
    except Exception as e:  # noqa: BLE001
        print("[bridge] 账户JSON读取失败，沿用进程环境: %s" % str(e)[:80], flush=True)
    p = subprocess.Popen([NODE] + args, creationflags=_NOWIN, cwd=BRIDGE_DIR,
                         env=env)
    print("[bridge] 子进程 %s 已启动 pid=%d (cwd=%s｜账户=%s)" % (
        tag, p.pid, BRIDGE_DIR, env.get("CODEBUDDY_ACCOUNT") or "(env)"), flush=True)
    return p


def main():
    if not os.path.isdir(AUTO):
        print("[bridge] 找不到 AutoQuant 目录：%s" % AUTO, flush=True)
        return 2
    procs = {tag: _spawn(tag, args) for tag, args in CHILDREN}
    procs_node = {tag: _spawn_node(tag, args) for tag, args in CHILDREN_NODE}
    print("[bridge] 监管中（%s 秒一轮，子进程崩溃自动拉起；心跳 %s 秒）"
          % (CHECK_INTERVAL, HEARTBEAT), flush=True)
    last_hb = time.time()
    while True:
        time.sleep(CHECK_INTERVAL)
        # 2026-12-16：写**独立心跳文件**（不依赖日志 mtime）→ watchdog 能区分
        # 「进程活着但没干活」与「日志刚好没写」。这是「心脏停止」可观测的地基。
        try:
            from daemon import daemon_health as _DH
            _DH.write_heartbeat("bridge", children=len(CHILDREN) + len(CHILDREN_NODE))
        except Exception:  # noqa: BLE001
            pass
        for tag, args in CHILDREN:
            p = procs.get(tag)
            if p is None or p.poll() is not None:
                code = p.poll() if p else None
                print("[bridge] 子进程 %s 退出(code=%s)，重新拉起" % (tag, code), flush=True)
                procs[tag] = _spawn(tag, args)
        for tag, args in CHILDREN_NODE:
            p = procs_node.get(tag)
            if p is None or p.poll() is not None:
                code = p.poll() if p else None
                print("[bridge] 子进程 %s 退出(code=%s)，重新拉起" % (tag, code), flush=True)
                procs_node[tag] = _spawn_node(tag, args)
        now = time.time()
        if now - last_hb >= HEARTBEAT:
            all_children = list(CHILDREN) + list(CHILDREN_NODE)
            parts = []
            for t, _ in all_children:
                d = procs if t in procs else procs_node
                up = bool(d.get(t) and d[t].poll() is None)
                pid = d[t].pid if up else "-"
                parts.append("%s=%s(pid=%s)" % (t, "UP" if up else "DOWN", pid))
            state = ", ".join(parts)
            print("[bridge][心跳] 监管中 · %s" % state, flush=True)
            last_hb = now


if __name__ == "__main__":
    # ★ 2026-09-23：接入代码守卫（见 _msg_responder 注释）。
    try:
        from util import codeguard as _codeguard 
        _codeguard.snapshot("bridge")
    except Exception:  # noqa: BLE001
        pass
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("[bridge] 已停止", flush=True)
