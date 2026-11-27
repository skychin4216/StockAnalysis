# -*- coding: utf-8 -*-
"""兼容 shim（2026-11-28 重命名）：阳包阴 → 看涨吞没 engulf_bull。

新模块 = smalltools/_engulf_bull.py（engulf_detect / scan_today / backtest）。
本文件仅转发，旧 import 不会断；新代码请直接用 _engulf_bull。
"""
from _engulf_bull import engulf_detect, scan_today, backtest


def detect(snaps, i, vol_ratio=1.0):
    return engulf_detect(snaps, i, vol_ratio)


if __name__ == '__main__':
    import _engulf_bull
    _engulf_bull.main()
