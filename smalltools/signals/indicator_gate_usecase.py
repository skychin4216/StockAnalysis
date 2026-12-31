# -*- coding: utf-8 -*-
"""兼容包装：四周期指标闸统一委托 `signals/indicator_pipeline.py`（2026-12-31）。"""
from __future__ import annotations

from signals import indicator_pipeline as IP


def apply(groups, cache=None):
    return IP.apply(groups, cache=cache)
