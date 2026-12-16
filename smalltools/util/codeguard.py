# -*- coding: utf-8 -*-
"""守护进程「代码新鲜度」守卫（2026-09-22 新增）。

## 为什么要有这个（起因是一次真实事故）

2026-09-22 12:56 我改了 `_publish_candidates._TABLE_HEAD`（推送表格列序），
但 13:05 / 13:38 / 17:29 三次推送**列序完全没变**。查下来：

    publish_candidates.py --daemon   pid=8480   启动 = 09-20 00:20
    改动时间                                        = 09-22 12:56
                                                   ↑ 差两天

**根因是 Python 的固有语义**：

    import m          # 首次：读磁盘 → 编译 → 放入 sys.modules
    import m          # 之后：直接返回 sys.modules 里的**旧对象**，不碰磁盘

守护进程 `while True` 长驻，**只在启动那一刻读一次磁盘**。之后改文件，
内存里还是旧代码。**这不是 bug，是必须靠流程解决的运维陷阱。**

危害远不止表头好看不好看：

> 如果改的是**风控 / 止损 / 仓位上限**而守护没重启 ——
> 跑的还是旧规则。真金白银的场景下这是**事故级**问题。

## 本模块提供

- `repo_py_files()`      列出仓库里"改了就该重启"的 Python 文件
- `newer_than(paths, ts)` 哪些文件比某时刻新
- `collect_deps()`       从 `sys.modules` 精确收集**本进程实际加载**的仓库内模块
- `snapshot(tag)`        进程启动时落盘依赖快照（精确模式，噪音最低）
- `stale(tag)`           对比快照 → 精确判断"我加载的代码被人改了吗"
- `maybe_restart(tag)`   守护循环里调用：陈旧就重启（**用 subprocess，非 os.execv**
                         —— 后者在 Windows 上遇到含空格的 `sys.executable` 会直接崩，
                         详见函数注释里的实测记录）

## 两种用法

**精确模式（推荐给守护进程）** —— 2 行接入：

    from util import codeguard as _codeguard 
    _codeguard.snapshot("publish")           # 启动时
    while True:
        ...
        _codeguard.maybe_restart("publish")  # 每轮

**粗粒度模式（`_daemon_ctl status` 用）** —— 覆盖所有守护，一行代码不用改：
    只要 `smalltools/*.py` 里有文件比进程启动时间新，就标 ⚠️「代码陈旧」。
    宁可误报（改了无关文件也提示），不可漏报（改了风控没重启）。
"""
from __future__ import annotations

import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import threading
import time
from typing import Dict, List, Optional, Tuple

# 2026-12-16：Windows 下不给 CREATE_NO_WINDOW 会给子进程开控制台窗口 →
# GUI 里表现为「黑色 cmd 框一闪即逝」。守护内所有派生进程统一隐藏窗口。
_NOWIN = (getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0x08000000)
          if os.name == "nt" else 0)   # 免依赖 import 顺序

# 控制层/自检脚本：只被 `_daemon_ctl` 与人工调用，守护进程**从不 import**，
# 改它们不需要重启守护。粗粒度告警必须排除，否则每次改控制脚本都会误报
# 「代码陈旧」（2026-10-28 实测：改了 daemon_ctl.py 后 8 个守护全部报 stale）。
CONTROL_ONLY_FILES = {"daemon_ctl.py", "util/codeguard.py"}

ROOT = os.path.dirname(HERE)

# 「改了就该重启」的目录（相对仓库根）。AutoQuant 是 exe 侧源码，一并纳入。
WATCH_DIRS = ("smalltools", os.path.join("AutoQuant", "ui"))
SKIP_PARTS = ("__pycache__", os.sep + "build" + os.sep, ".git", "node_modules")

_LOCK = threading.Lock()


def repo_py_files(dirs=WATCH_DIRS) -> List[str]:
    """列出监控范围内的 .py 绝对路径。"""
    out: List[str] = []
    for d in dirs:
        base = os.path.join(ROOT, d)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            if any(p in dirpath for p in SKIP_PARTS):
                continue
            dirnames[:] = [x for x in dirnames if x not in ("__pycache__", "build", ".git")]
            for fn in filenames:
                if fn.endswith(".py"):
                    out.append(os.path.join(dirpath, fn))
    return out


def newer_than(paths: List[str], ts: float) -> List[Tuple[str, float]]:
    """哪些文件 mtime > ts。返回 [(path, mtime), ...] 按 mtime 降序。"""
    out: List[Tuple[str, float]] = []
    for p in paths:
        try:
            m = os.path.getmtime(p)
        except OSError:
            continue
        if m > ts:
            out.append((p, m))
    out.sort(key=lambda x: -x[1])
    return out


def _deps_file(tag: str) -> str:
    return os.path.join(HERE, "daemon", "run", "_daemon_%s.deps.json" % tag)


def _meta_started_at(tag: str) -> float:
    """守护真实启动时间（restart 一定会刷新 meta.json，比 deps 快照可靠）。

    用此值而非 deps 快照里的 started_at：历史快照可能多日未重写，
    其 started_at 远早于当前文件，会把「启动前就改好的文件」误判为陈旧。
    """
    try:
        with open(os.path.join(HERE, "_daemon_%s.meta.json" % tag),
                  encoding="utf-8") as f:
            return float(json.load(f).get("started_at") or 0)
    except Exception:                                            # noqa: BLE001
        return 0.0


def collect_deps() -> Dict[str, float]:
    """从 `sys.modules` 精确收集**本进程实际加载过**的仓库内模块 → {path: mtime}。"""
    out: Dict[str, float] = {}
    for name, mod in list(sys.modules.items()):
        f = getattr(mod, "__file__", None)
        if not f:
            continue
        try:
            ap = os.path.abspath(f)
        except Exception:                                        # noqa: BLE001
            continue
        if not ap.endswith(".py") or not ap.startswith(ROOT):
            continue
        if any(p in ap for p in SKIP_PARTS):
            continue
        try:
            out[ap] = os.path.getmtime(ap)
        except OSError:
            pass
    return out


def snapshot(tag: str) -> int:
    """进程启动时调用：落盘「我加载了哪些文件、当时它们的 mtime」。

    ★ 只记**本进程真实加载**的模块 —— 比"扫全目录"精确得多，
    不会因为改了一个无关脚本就误触发重启。
    """
    deps = collect_deps()
    try:
        with _LOCK:
            with open(_deps_file(tag), "w", encoding="utf-8") as f:
                json.dump({"tag": tag, "pid": os.getpid(),
                           "started_at": time.time(),
                           "started_str": time.strftime("%Y-%m-%d %H:%M:%S"),
                           "deps": deps}, f, ensure_ascii=False)
    except Exception:                                            # noqa: BLE001
        pass
    return len(deps)


def stale(tag: str) -> List[Tuple[str, float]]:
    """对比快照，返回**本进程加载过、但磁盘上已被改动**的文件（按 mtime 降序）。

    没有快照（未接入的新守护）→ 返回空列表（不误报）。
    """
    try:
        with open(_deps_file(tag), encoding="utf-8") as f:
            d = json.load(f)
    except Exception:                                            # noqa: BLE001
        return []
    # 进程启动时间：守护只在启动那一刻读一次磁盘，故「文件被改动」应相对于
    # 进程启动时间判断，而非快照里记录的 mtime。快照 mtime 可能因历史快照未刷新
    # （restart 只更新 meta.started_at、未重写 deps 快照）而远早于当前文件，
    # 导致把「进程启动前就改好的文件」误判为陈旧。
    started_at = _meta_started_at(tag) or float(d.get("started_at") or 0)
    out: List[Tuple[str, float]] = []
    for path, old_m in (d.get("deps") or {}).items():
        try:
            new_m = os.path.getmtime(path)
        except OSError:
            continue
        # 文件 mtime 不晚于进程启动时间 → 进程启动时已加载最新版，跳过（消除误报）
        if started_at and new_m <= started_at + 0.5:
            continue
        if new_m > float(old_m) + 0.5:      # 0.5s 容差：躲开文件系统时间精度抖动
            out.append((path, new_m))
    out.sort(key=lambda x: -x[1])
    return out


def maybe_restart(tag: str, log=print, enabled: bool = True) -> bool:
    """守护循环里调用：加载过的代码被改了就**重启自己**。

    ## 为什么不用 `importlib.reload`
    reload 对**跨模块的类身份 / 单例 / 已启动的线程**极易出诡异问题
    （`isinstance` 失效、旧线程仍持有旧函数引用）。重启是把解释器状态整个重建，
    确定性远高于 reload，代价只是几百毫秒。

    ## ⚠️ 为什么不用 `os.execv`（第一版踩过坑）

    `os.execv(sys.executable, ...)` 在 Windows 上会把 argv **重新拼成命令行且不加引号**。
    `sys.executable` 常见为 `C:\\Program Files\\Python313\\python.exe`（**含空格**）→
    实际执行变成「程序 = `C:\\Program`、脚本 = `Files\\...`」：
    ```
    C:\\Program: can't open file '...\\smalltools\\Files\\Python313\\python.exe'
    ```
    **结果不是重启失败日志，而是守护直接没了**（2026-09-22 实测，publish 因此连死两次）。
    故改用 `subprocess.Popen` 拉起新进程（它自己会正确加引号），旧进程随即退出。

    代价：PID 会变 → 因此这里**顺手更新 pid 文件**，
    否则 `_daemon_ctl status` 会一直显示那个已经死掉的旧 pid。
    """
    if not enabled:
        return False
    changed = stale(tag)
    if not changed:
        return False
    names = ", ".join(os.path.basename(p) for p, _ in changed[:3])
    more = (" 等 %d 个" % len(changed)) if len(changed) > 3 else ""
    log("⏰ 检测到所加载的代码已更新（%s%s）→ 重启以生效" % (names, more))
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:                                            # noqa: BLE001
        pass
    try:
        import subprocess
        p = subprocess.Popen([sys.executable, "-u"] + list(sys.argv),
                             creationflags=_NOWIN, cwd=HERE, env=dict(os.environ))
        # PID 变了 → 必须更新 pid 文件，否则 _daemon_ctl status 仍指向旧进程
        try:
            with open(os.path.join(HERE, "_daemon_%s.pid" % tag), "w",
                      encoding="utf-8") as f:
                f.write(str(p.pid))
        except Exception:                                        # noqa: BLE001
            pass
        # 同时更新 meta 的 started_at —— 否则 _daemon_ctl 的**粗判**
        # 还会拿旧启动时间去比，重启完了仍报「代码陈旧」（已实测）。
        try:
            mp = os.path.join(HERE, "_daemon_%s.meta.json" % tag)
            meta = {}
            if os.path.exists(mp):
                with open(mp, encoding="utf-8") as f:
                    meta = json.load(f) or {}
            meta.update({"pid": p.pid, "started_at": time.time(),
                         "started_str": time.strftime("%Y-%m-%d %H:%M:%S"),
                         "restarted_by": "codeguard"})
            with open(mp, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False)
        except Exception:                                        # noqa: BLE001
            pass
        log("   ↳ 新进程 pid=%d，旧进程退出" % p.pid)
        os._exit(0)          # 立刻结束旧进程（不跑 finally / atexit，避免双跑）
    except Exception as e:                                       # noqa: BLE001
        log("自重启失败（%s），请手动 `python daemon_ctl.py restart`" % e)
        return False


def describe(tag: str, started_at: Optional[float] = None) -> Dict:
    """给 `_daemon_ctl status` 用的可读摘要。"""
    changed = stale(tag)
    if changed:
        return {"stale": True, "n": len(changed),
                "files": [os.path.basename(p) for p, _ in changed[:3]]}
    # 无快照（未接入的守护）→ 退化用启动时间粗判
    if started_at:
        rough = [(p, t) for p, t in newer_than(repo_py_files(), started_at)
                 if os.path.basename(p) not in CONTROL_ONLY_FILES]
        if rough:
            return {"stale": True, "n": len(rough), "rough": True,
                    "files": [os.path.basename(p) for p, _ in rough[:3]]}
    return {"stale": False, "n": 0, "files": []}
