"""数据源适配层（core.data_source）——场景1 K线 / 场景2 券商实时。

选股引擎与 auto_trader 统一从这里取 bars，不要再到处直接 load_store()，
这样切换数据源只需改本文件一处。

- scenario1(kline)：读 data/kline_store.json（日 K），离线可用。
- scenario2(broker)：实时行情。两种来源：
  (a) LIVE_QUOTE=1 时，走 smalltools._review_tools._Bars（kline_store 离线底 + 新浪
      CN_MarketDataService 实时日K 兜底合并），无需券商账户即可拿到真实行情；
  (b) 否则尝试 core.broker_api.get_quote_source("live_broker")（真实券商，需账户+SDK），
      未接入→NotReadyError。

两分支返回**同形结构**，喂给 XML DAG / 算法完全一致（这是适配层的核心约束）。
"""
from __future__ import annotations

import os
import sys

_SMALL = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "smalltools")
if _SMALL not in sys.path:
    sys.path.insert(0, _SMALL)

# 置 LIVE_QUOTE=1 启用「真实行情选股」分支（新浪实时日K 兜底，无需券商账户）
LIVE_QUOTE = os.environ.get("LIVE_QUOTE") == "1"
# 置 REALTIME_BROKER=1 启用「券商实时行情」分支（QMT/xtquant 真实 bars，需券商账户+SDK）
REALTIME_BROKER = os.environ.get("REALTIME_BROKER") == "1"


def _live_snaps(secid):
    """实时行情分支：kline_store 离线底 + 新浪实时日K 合并（同形结构）。"""
    from _review_tools import _Bars
    return _Bars().snaps(secid)


def scenario():
    """当前生效的数据场景：broker 实时源可用返回 broker，否则回退 kline。"""
    if REALTIME_BROKER:
        try:
            from core.broker_api.qmt_quote import realtime_bars
            if realtime_bars("sh600000", 5):
                return "broker"
        except Exception as e:  # noqa: BLE001
            print("REALTIME_BROKER 实时行情探活失败，回退: %s" % e)
    if LIVE_QUOTE:
        try:
            _live_snaps("sh600000")
            return "broker"
        except Exception as e:  # noqa: BLE001
            print("LIVE_QUOTE 实时行情探活失败，回退离线K线: %s" % e)
            return "kline"
    from core.broker_api import get_quote_source, NotReadyError
    try:
        get_quote_source("live_broker")
        return "broker"
    except NotReadyError:
        return "kline"


def get_bars(secid, n=120, force_sc=None):
    """返回 secid 近 n 根日线 [{date,open,high,low,close,volume,changePct,...}]，升序。

    force_sc=None 时按 scenario() 自动选择。broker 场景返回真实行情（LIVE_QUOTE=1 走新浪，
    否则真实券商）；两分支返回同形结构，直接喂给选股 DAG / 算法。
    """
    sc = force_sc or scenario()
    if sc == "broker":
        if REALTIME_BROKER:
            try:
                from core.broker_api.qmt_quote import realtime_bars
                rb = realtime_bars(secid, n)
                if rb:
                    return rb
            except Exception as e:  # noqa: BLE001
                print("REALTIME_BROKER 实时行情失败，回退新浪/离线: %s" % e)
        try:
            snaps = _live_snaps(secid)
            if snaps:
                return snaps[-n:]
        except Exception as e:  # noqa: BLE001
            print("实时行情分支失败，回退离线K线: %s" % e)
    from _kline_store import load_store
    ent = load_store().get(secid)
    if not ent:
        return []
    return (ent.get("snaps") or [])[-n:]


def get_intraday_bars(secid, date, n=240):
    """返回 secid 在 date 的 n 根分钟 bars [{t, price, high, low, vol}] 升序。

    当前未接入历史分钟数据源 → 抛 NotReadyError（与 live_broker 同模式）。
    接入方式（二选一，切换只改本函数一处）：
      (a) REALTIME_BROKER=1 且券商 SDK 支持：core.broker_api.qmt_quote.intraday_bars(...)
      (b) 自建 data/minute_store.json（code+date -> [minute...]），参考 kline_store 模式。
    回测/实盘统一从此取分钟数据，让 smalltools/_t_intraday_bt.py 等消费方免改。
    """
    if REALTIME_BROKER:
        try:
            from core.broker_api.qmt_quote import intraday_bars
            rb = intraday_bars(secid, date, n)
            if rb:
                return rb
        except Exception as e:  # noqa: BLE001
            print("REALTIME_BROKER 分钟数据失败，回退: %s" % e)
    from core.broker_api import NotReadyError
    raise NotReadyError(
        "历史分钟数据未接入：设置 REALTIME_BROKER=1 走券商分钟源，"
        "或建 data/minute_store.json 后在此加载。")
