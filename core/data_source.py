"""数据源适配层（core.data_source）——场景1 K线 / 场景2 券商实时。

选股引擎与 auto_trader 统一从这里取 bars，不要再到处直接 load_store()，
这样切换数据源只需改本文件一处。

- scenario1(kline)：读 data/kline_store.json（日 K），离线可用。
- scenario2(broker)：实时行情。两种来源：
  (a) LIVE_QUOTE=1 时，走 smalltools.review.review_tools._Bars（kline_store 离线底 + 新浪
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

# 注入 smalltools 一级代码子目录（目录搬迁后裸名/包名均可解析），失败不阻断主链
try:
    from util import bootstrap as _bootstrap 
    _bootstrap.ensure_path()
except Exception:  # noqa: BLE001
    pass

# 置 LIVE_QUOTE=1 启用「真实行情选股」分支（新浪实时日K 兜底，无需券商账户）
LIVE_QUOTE = os.environ.get("LIVE_QUOTE") == "1"
# 置 REALTIME_BROKER=1 启用「券商实时行情」分支（QMT/xtquant 真实 bars，需券商账户+SDK）
REALTIME_BROKER = os.environ.get("REALTIME_BROKER") == "1"


def _live_snaps(secid):
    """实时行情分支：kline_store 离线底 + 新浪实时日K 合并（同形结构）。"""
    from review.review_tools import _Bars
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
    from kline.kline_store import load_store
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
    回测/实盘统一从此取分钟数据，让 smalltools/t/t_intraday_bt.py 等消费方免改。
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

# ── 2026-11-20：QMT 内置策略导出的实时快照（外部 xtquant 连不上时的间接通道）──
def qmt_index_state():
    """返回 QMT 快照的指数实时状态 {fresh, line, last000001,...}；无数据返回 fresh=False。

    QMT 内置策略把指数实时价写到 data/qmt_bridge/market_snapshot.json，
    外部 Python 读该文件即可拿到「接近实时」的指数状态（不是完整K线，仅供状态/闸门用）。
    完整K线仍走 get_bars（kline_store / LIVE_QUOTE / REALTIME_BROKER）。
    """
    try:
        sys.path.insert(0, _SMALL)
        from qmt.qmt_snapshot import is_fresh, index_line, last_of
        return {
            "fresh": is_fresh(),
            "line": index_line(),
            "sh": last_of("000001"),
            "sz": last_of("399001"),
            "hs300": last_of("000300"),
            "source": "QMT",
        }
    except Exception as e:  # noqa: BLE001
        return {"fresh": False, "error": str(e), "source": "QMT"}




# ── 2026-11-22 任务4：统一数据源开关 DATA_SOURCE=QMT|OFFLINE|AUTO ──
# QMT=强制内置策略桥接数据(K线+快照)，OFFLINE=只用kline_store/新浪，AUTO=QMT新鲜优先否则回退
def _effective_data_source(default="AUTO"):
    """数据源档位优先级：显式环境变量 > exe 运维「强制选择」落盘档位 > AUTO。

    落盘档位由 `smalltools/qmt/qmt_force_select.py --source QMT|OFFLINE|AUTO` 写，
    只存模式字符串，不含任何敏感信息。环境变量存在时永远优先（便于单次覆盖）。
    """
    env = os.environ.get("DATA_SOURCE")
    if env:
        return env.strip().upper()
    try:
        import json as _json
        p = os.path.normpath(os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", "data",
            "qmt_bridge", "data_source.flag"))
        return str(_json.load(open(p, encoding="utf-8")).get("mode") or default).strip().upper()
    except Exception:
        return default


DATA_SOURCE = _effective_data_source()


def data_source_status():
    """返回当前数据源状态（供GUI/日志显示）。"""
    qmt_fresh=False
    try:
        from qmt.qmt_data_source import is_fresh
        qmt_fresh=is_fresh()
    except Exception:
        pass
    return {'DATA_SOURCE':DATA_SOURCE,'qmt_fresh':qmt_fresh,
            'active': 'QMT' if (DATA_SOURCE=='QMT' or (DATA_SOURCE=='AUTO' and qmt_fresh))
                      else ('OFFLINE' if DATA_SOURCE=='OFFLINE' else 'FALLBACK')}


def get_bars_auto(secid, n=120, force_sc=None):
    """统一入口：DATA_SOURCE=QMT 强制桥接(fail-closed不回退)；AUTO新鲜优先否则回退；OFFLINE只用离线。"""
    if DATA_SOURCE in ('QMT','AUTO'):
        try:
            sys.path.insert(0,_SMALL)
            from qmt.qmt_data_source import is_fresh, bars
            fresh=is_fresh()
            if DATA_SOURCE=='QMT' and not fresh:
                raise RuntimeError('DATA_SOURCE=QMT 但 QMT桥接数据不新鲜/缺失，拒绝静默回退离线')
            if fresh:
                result=bars(secid,n)
                if result and len(result)>=20:
                    return result
                if DATA_SOURCE=='QMT':
                    raise RuntimeError('DATA_SOURCE=QMT 但 %s 无QMT K线，拒绝回退'%secid)
        except RuntimeError:
            raise   # QMT强制模式：断链必须暴露，不静默降级
        except Exception:
            pass    # AUTO模式：桥接异常静默回退
    return get_bars(secid,n,force_sc)
