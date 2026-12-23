# -*- coding: utf-8 -*-
"""兼容垫片：统一滚动做T算法已更名 smalltools/t/rolling_t.py（2026-12-24）。

新代码请 `from t import rolling_t`；本文件仅转发旧导入，避免历史脚本/调用失效。
"""
from t.rolling_t import *  # noqa: F401,F403
from t.rolling_t import plan_t, plan_etf, make_plan, submit, main  # noqa: F401
