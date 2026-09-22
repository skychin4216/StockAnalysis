# -*- coding: utf-8 -*-
"""守护进程「代码新鲜度」守卫（2026-09-22 新增）。

## 为什么要有这个（起因是一次真实事故）

2026-09-22 12:56 我改了 `_publish_candidates._TABLE_HEAD`（推送表格列序），
但 13:05 / 13:38 / 17:29 三次推送**列序完全没变**。查下来：

    _publish_candidates.py --daemon   pid=8480   启动 = 09-20 00:20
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
- `maybe_restart(tag)`   守护循环里调用：陈旧就 `os.execv` **自重启**（PID 不变）

## 两种用法

**精确模式（推荐给守护进程）** —— 2 行接入：

    import _codeguard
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
import threading
import time
from typing import Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# 「改了就该重启」的目录（相对仓库根）。AutoQuant 是 exe 侧源码，一并纳入。
WATCH_DIRS = ("smalltools", os.path.join("AutoQuant", "autoquant"))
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
    return os.path.join(HERE, "_daemon_%s.deps.json" % tag)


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
    out: List[Tuple[str, float]] = []
    for path, old_m in (d.get("deps") or {}).items():
        try:
            new_m = os.path.getmtime(path)
        except OSError:
            continue
        if new_m > float(old_m) + 0.5:      # 0.5s 容差：躲开文件系统时间精度抖动
            out.append((path, new_m))
    out.sort(key=lambda x: -x[1])
    return out


def maybe_restart(tag: str, log=print, enabled: bool = True) -> bool:
    """守护循环里调用：加载过的代码被改了就**自重启**（`os.execv`，PID 不变）。

    为什么用自重启而不是 `importlib.reload`：
    reload 对**跨模块的类身份/单例/线程**极易出诡异问题（`isinstance` 失效、
    旧线程仍持有旧函数引用）。重启是把整个解释器状态重建一遍，
    **确定性远高于 reload**，代价只是几百毫秒。
    """
    if not enabled:
        return False
    changed = stale(tag)
    if not changed:
        return False
    names = ", ".join(os.path.basename(p) for p, _ in changed[:3])
    more = (" 等 %d 个" % len(changed)) if len(changed) > 3 else ""
    log("⏰ 检测到所加载的代码已更新（%s%s）→ 自重启以生效" % (names, more))
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:                                            # noqa: BLE001
        pass
    try:
        # 用 execv 原地替换进程镜像：PID 不变（外部 pid 文件/看护逻辑无需改动）
        os.execv(sys.executable, [sys.executable] + sys.argv)
    except Exception as e:                                       # noqa: BLE001
        log("自重启失败（%s），请手动 `python _daemon_ctl.py restart`" % e)
        return False
    return True


def describe(tag: str, started_at: Optional[float] = None) -> Dict:
    """给 `_daemon_ctl status` 用的可读摘要。"""
    changed = stale(tag)
    if changed:
        return {"stale": True, "n": len(changed),
                "files": [os.path.basename(p) for p, _ in changed[:3]]}
    # 无快照（未接入的守护）→ 退化用启动时间粗判
    if started_at:
        rough = newer_than(repo_py_files(), started_at)
        if rough:
            return {"stale": True, "n": len(rough), "rough": True,
                    "files": [os.path.basename(p) for p, _ in rough[:3]]}
    return {"stale": False, "n": 0, "files": []}
