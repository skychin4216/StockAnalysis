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
    from ui.paths import resource_path
except Exception:  # pragma: no cover
    def resource_path(rel=""):
        return os.path.dirname(os.path.abspath(__file__))


def smalltools_dir() -> str:
    """定位仓库里的 smalltools/（源码：AutoQuant/../smalltools；exe：dist 向上找仓库根）。

    2026-12-01 修：onedir 打包后 exe 在 `AutoQuant/dist/AutoQuant-GUI/`，
    **仓库根要往上 3 层**（dist/AutoQuant-GUI → dist → AutoQuant → StockAnalysis），
    原候选只到 dist 相邻层 → 打包版一律返回 ""，所有「跑脚本」按钮失效。
    """
    here = os.path.dirname(os.path.abspath(__file__))
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    cands = []
    try:
        from ui.paths import _find_repo_root
        _rr = _find_repo_root()
        if _rr:
            cands.append(os.path.join(_rr, "smalltools"))
    except Exception:  # noqa: BLE001
        pass
    cands += [
        os.path.abspath(os.path.join(here, "..", "..", "..", "smalltools")),
        os.path.abspath(os.path.join(exe_dir, "..", "..", "..", "smalltools")),   # dist/<app>/../../.. = 仓库根
        os.path.abspath(os.path.join(exe_dir, "..", "..", "..", "..", "smalltools")),
        os.path.abspath(os.path.join(exe_dir, "..", "..", "smalltools")),
        os.path.abspath(os.path.join(exe_dir, "..", "smalltools")),
        os.path.abspath(os.path.join(exe_dir, "smalltools")),
        os.path.join(resource_path(), "smalltools"),
    ]
    for c in cands:
        if os.path.isdir(c) and os.path.isfile(os.path.join(c, "workbench/quad_refresh.py")):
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
    # 2026-12-06：运维页「强制选择」的数据源档位要传给它派发的所有命令。
    # 落盘档位由 smalltools/qmt/qmt_force_select.py --source 写；
    # 调用方显式设过 DATA_SOURCE 时保留调用方的值（单次覆盖优先）。
    if "DATA_SOURCE" not in os.environ:
        d = data_dir()
        p = os.path.join(d, "qmt_bridge", "data_source.flag") if d else ""
        if p:
            try:
                import json
                mode = str(json.load(open(p, encoding="utf-8")).get("mode") or "").strip().upper()
                if mode in ("AUTO", "QMT", "OFFLINE"):
                    env["DATA_SOURCE"] = mode
            except Exception:
                pass
    return env

# ── 子进程隐藏控制台窗口（exe --noconsole 后子进程 python.exe 仍会弹黑窗）──
def popen_kwargs() -> dict:
    """subprocess.Popen(...) 展开此字典即可隐藏 Windows 控制台窗口。"""
    if os.name == "nt":
        import subprocess
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def hide_qprocess_window(proc):
    """给 QProcess 安装 Windows 启动参数修饰器，禁止子进程弹黑窗。"""
    if os.name != "nt":
        return proc
    try:
        def _modifier(proc_args):
            si = proc_args.startupInfo()
            si.dwFlags |= 0x00000001   # STARTF_USESHOWWINDOW
            si.wShowWindow = 0         # SW_HIDE
            proc_args.setStartupInfo(si)
        proc.setCreateProcessArgumentsModifier(_modifier)
    except Exception:  # noqa: BLE001
        pass
    return proc

