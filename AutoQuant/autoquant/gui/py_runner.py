# -*- coding: utf-8 -*-
"""exe 侧调用 smalltools 脚本的工具（2026-10-26）

原则（与 AGENTS.md 一致）：exe 只做编排 + 展示，算法全部在 `smalltools/`，
不在 exe 里重写。frozen(onefile) 下 `sys.executable` 是 exe 本身，不能拿来跑 .py，
所以要另外定位一个 python 解释器。
"""
import os
import shutil
import sys

try:
    from autoquant.paths import resource_path
except Exception:  # pragma: no cover
    def resource_path(rel=""):
        return os.path.dirname(os.path.abspath(__file__))


def smalltools_dir() -> str:
    """定位仓库里的 smalltools/（源码：AutoQuant/../smalltools；exe：dist/../../smalltools）。"""
    here = os.path.dirname(os.path.abspath(__file__))
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    cands = [
        os.path.abspath(os.path.join(here, "..", "..", "..", "smalltools")),
        os.path.abspath(os.path.join(exe_dir, "..", "..", "smalltools")),
        os.path.abspath(os.path.join(exe_dir, "..", "smalltools")),
        os.path.abspath(os.path.join(exe_dir, "smalltools")),
        os.path.join(resource_path(), "smalltools"),
    ]
    for c in cands:
        if os.path.isdir(c) and os.path.isfile(os.path.join(c, "_quad_refresh.py")):
            return c
    return ""


def repo_root() -> str:
    st = smalltools_dir()
    return os.path.dirname(st) if st else ""


def data_dir() -> str:
    r = repo_root()
    return os.path.join(r, "data") if r else ""


def python_exe() -> str:
    """跑脚本用的解释器：源码模式用当前解释器；exe 模式找系统 python。"""
    if not getattr(sys, "frozen", False):
        return sys.executable
    for name in ("python", "python3", "py"):
        p = shutil.which(name)
        if p:
            return p
    return ""


def make_env() -> dict:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("PYTHONUTF8", "1")
    return env
