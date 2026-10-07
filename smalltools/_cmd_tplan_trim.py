# -*- coding: utf-8 -*-
"""「生成做T计划」远程命令的封装：先做T计划，再顺带跑减仓/加仓决策。

2026-10-07 用户需求：在远程控制台点「生成做T计划」时，除了给每只持仓出次日
做T高低区间，也要同时评估是否需要加仓/减仓（与 relay 触发「减仓决策」同源）。
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))


def main():
    # ① 做T计划（对全部持仓出次日做T高低区间并落盘 data/t_plans/）
    print("== 生成做T计划 ==")
    subprocess.run(
        [sys.executable, os.path.join(ROOT, "_t_range.py"), "--batch", "--save"],
        check=False,
    )
    # ② 减仓/加仓决策（与 data_service._maybe_trigger_trim 触发的 --trim 同源）
    print("== 评估加仓/减仓决策 ==")
    subprocess.run(
        [sys.executable, os.path.join(ROOT, "_holdings_flow_daemon.py"), "--trim"],
        check=False,
    )


if __name__ == "__main__":
    main()
