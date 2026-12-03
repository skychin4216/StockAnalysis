# -*- coding: utf-8 -*-
"""兼容 shim（2026-11-28 重命名）：阳包阴 → 看涨吞没 engulf_bull。

新模块 = smalltools/engulf_bull.py（engulf_detect / scan_today / backtest）。
本文件仅转发，旧 import 不会断；新代码请直接用 _engulf_bull。
"""
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
if _HERE not in _sys.path:
    _sys.path.insert(0, _HERE)
from engulf_bull import engulf_detect, scan_today, backtest


def detect(snaps, i, vol_ratio=1.0):
    return engulf_detect(snaps, i, vol_ratio)


if __name__ == '__main__':
    import engulf_bull as _engulf_bull
    _engulf_bull.main()
