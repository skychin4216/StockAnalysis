# -*- coding: utf-8 -*-
"""「生成做T计划」远程命令的封装：先做T计划，再顺带跑减仓/加仓决策。

2026-10-07 用户需求：在远程控制台点「生成做T计划」时，除了给每只持仓出次日
做T高低区间，也要同时评估是否需要加仓/减仓（与 relay 触发「减仓决策」同源）。
"""
import os
import subprocess
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

ROOT = TOOLS
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from util import bootstrap as _bs_path # noqa: E402

# 2026-12-16：Windows 下不给 CREATE_NO_WINDOW 会给子进程开控制台窗口 →
# GUI 里表现为「黑色 cmd 框一闪即逝」。守护内所有派生进程统一隐藏窗口。
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) \
    if os.name == "nt" else 0
_bs_path.ensure_path()


def main():
    # ① 做T计划（对全部持仓出次日做T高低区间并落盘 data/t_plans/）
    print("== 生成做T计划 ==")
    subprocess.run(
        [sys.executable, os.path.join(ROOT, "t/t_range.py"), "--batch", "--save"],
        creationflags=_NOWIN, check=False,
    )
    # ①-b 把今日做T计划区间推到 APK 持仓统一表（覆盖全部持仓，含微利票如兆易创新）
    try:
        from daemon import holdings_flow_daemon as _hfd 
        n = _hfd.push_tplan(dry=False)
        print("== 已推送今日做T计划 %d 只到 APK ==" % n)
    except Exception as e:  # noqa: BLE001
        print("做T计划推送失败（不阻塞）：", e)
    # ② 减仓/加仓决策（与 data_service._maybe_trigger_trim 触发的 --trim 同源）
    print("== 评估加仓/减仓决策 ==")
    subprocess.run(
        [sys.executable, os.path.join(ROOT, "daemon", "holdings_flow_daemon.py"), "--trim"],
        creationflags=_NOWIN, check=False,
    )


if __name__ == "__main__":
    main()
