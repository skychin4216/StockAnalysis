"""复盘回溯层（core.review）：命中率 / 亏损诊断 / 归因。

现有脚本（统一收口到本层，供 exe/守护 调用）：
  - self_review.py    每日选股记忆+自检（命中率 vs walk-forward 基线，出收紧/放松建议）
  - loss/loss_diagnose.py  亏损诊断（为什么亏）
  - pick_attribution.py 选股归因（为什么选到/没选到）
  - review_backtest.py / six_month_review.py 区间复盘
"""
from __future__ import annotations

# 2026-12-16：Windows 下不给 CREATE_NO_WINDOW 会给子进程开控制台窗口 →
# GUI 里表现为「黑色 cmd 框一闪即逝」。守护内所有派生进程统一隐藏窗口。
_NOWIN = (getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0x08000000)
          if os.name == "nt" else 0)   # 免依赖 import 顺序


def _smalltools() -> str:
    import os
    return os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "smalltools")


def run_daily_review(asof=None):
    """跑当日复盘并刷新 selfreview_report.json（委托 _self_review）。"""
    import subprocess
    import sys

    _small = _smalltools()
    if _small not in sys.path:
        sys.path.insert(0, _small)
    cmd = [sys.executable, os.path.join(_small, "workbench/self_review.py")]
    if asof:
        cmd += ["--asof", asof]
    cmd += ["--record", "--evaluate", "--report"]
    return subprocess.run(cmd, creationflags=_NOWIN, capture_output=True, text=True)


def diagnose_losses(**kw):
    """亏损诊断（委托 loss/loss_diagnose）。"""
    import subprocess
    import sys

    _small = _smalltools()
    if _small not in sys.path:
        sys.path.insert(0, _small)
    return subprocess.run(
        [sys.executable, os.path.join(_small, "loss", "loss_diagnose.py")] + ["--help"],
        creationflags=_NOWIN, capture_output=True, text=True)


def attribution(asof=None):
    """选股归因（委托 _pick_attribution）。"""
    _small = _smalltools()
    if _small not in sys.path:
        sys.path.insert(0, _small)
    cmd = [sys.executable, os.path.join(_small, "pick_attribution.py")]
    if asof:
        cmd += ["--asof", asof]
    return subprocess.run(cmd, creationflags=_NOWIN, capture_output=True, text=True)


def six_month(asof=None):
    """区间复盘（委托 _six_month_review）。"""
    _small = _smalltools()
    if _small not in sys.path:
        sys.path.insert(0, _small)
    cmd = [sys.executable, os.path.join(_small, "report/six_month_review.py")]
    if asof:
        cmd += ["--asof", asof]
    return subprocess.run(cmd, creationflags=_NOWIN, capture_output=True, text=True)
