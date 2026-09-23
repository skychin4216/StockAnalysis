"""数据源适配层（core.data_source）——场景1 K线 / 场景2 券商实时。

选股引擎与 auto_trader 统一从这里取 bars，不要再到处直接 load_store()，
这样切换数据源只需改本文件一处。

- scenario1(kline)：读 data/kline_store.json（日 K），离线可用。
- scenario2(broker)：券商实时行情（待接入）。接入后 get_quote_source("live_broker")
  返回实时 QuoteSource，本层即可产出与 load_store() 同形的 {secid:{snaps:[...]}}。

两分支返回**同形结构**，喂给 XML DAG / 算法完全一致（这是适配层的核心约束）。
"""
from __future__ import annotations

import os
import sys

_SMALL = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "smalltools")
if _SMALL not in sys.path:
    sys.path.insert(0, _SMALL)


def scenario():
    """当前生效的数据场景：broker 实时源可用返回 'broker'，否则回退 'kline'。"""
    from core.broker_api import get_quote_source, NotReadyError
    try:
        get_quote_source("live_broker")   # 真实券商实时源未接入 → NotReadyError
        return "broker"
    except NotReadyError:
        return "kline"


def get_bars(secid, n=120, scenario=None):
    """返回 secid 近 n 根日线 [{date,open,high,low,close,volume,changePct,...}]，升序。

    scenario=None 时按 scenario() 自动选择。场景2 待接入，当前恒回退 K线。
    两分支返回同形结构，直接喂给选股 DAG / 算法。
    """
    sc = scenario or scenario()
    if sc == "broker":
        from core.broker_api import NotReadyError
        raise NotReadyError("场景2 券商实时 bars 尚未接入；当前回退 K线")
    from _kline_store import load_store
    ent = load_store().get(secid)
    if not ent:
        return []
    return (ent.get("snaps") or [])[-n:]


def list_secids():
    from _kline_store import load_store
    return list(load_store().keys())
