# -*- coding: utf-8 -*-
"""券商实时行情适配（core.broker_api.qmt_quote）。

把 QMT/xtquant 实时日K 接入 core.data_source 的 scenario2(b)「真实行情选股」分支。
置环境变量 REALTIME_BROKER=1 即让 auto_trader / 选股 DAG 吃真实 bars（而非离线 kline_store）。

依赖：pip install xtquant（券商 QMT 客户端目录内自带）。未安装/未登录 → realtime_bars 抛
NotReadyError，data_source 自动回退新浪实时日K / 离线 K线（绝不静默）。

用法：
  python -m core.broker_api.qmt_quote --selftest     # 依赖/连接/取数体检
  python -m core.broker_api.qmt_quote --graytest     # QMT 小资金 live 灰度检查清单
"""
from __future__ import annotations

import argparse
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_SMALL = os.path.join(_ROOT, "smalltools")
if _SMALL not in sys.path:
    sys.path.insert(0, _SMALL)

from securities import NotReadyError  # noqa: E402

_FIELDS = ["open", "high", "low", "close", "volume", "turnover"]
_PERIOD = "1d"


def _xt():
    try:
        from xtquant import xtdata
        return xtdata
    except Exception as e:  # noqa: BLE001
        raise NotReadyError(
            "xtquant 未安装/不可用（pip install xtquant 或复制券商 QMT 目录内的包）: %s" % e)


def _to_xt_code(secid):
    """sh600000 / sz000001 -> 600000.SH / 000001.SZ。"""
    pre, num = secid[:2], secid[2:]
    suf = {"sh": "SH", "sz": "SZ", "bj": "BJ"}.get(pre, "SH")
    return "%s.%s" % (num, suf)


def realtime_bars(secid, n=120):
    """返回 secid 近 n 根日线 [{date,open,high,low,close,volume,turnover,changePct}]，升序。
    失败→抛 NotReadyError（由 data_source 回退）。"""
    xt = _xt()
    code = _to_xt_code(secid)
    try:
        data = xt.get_market_data_ex(_FIELDS, [code], period=_PERIOD, count=n)
    except Exception as e:  # noqa: BLE001
        raise NotReadyError("xtdata 取数失败（未登录 QMT 客户端？）: %s" % e)
    if not data or code not in data or not data[code]:
        raise NotReadyError("xtdata 无 %s 数据（未登录/未订阅？）" % secid)
    rows = data[code]
    out, prev = [], None
    for r in rows:
        o = float(r.get("open") or 0)
        h = float(r.get("high") or 0)
        l = float(r.get("low") or 0)
        c = float(r.get("close") or 0)
        v = float(r.get("volume") or 0)
        chg = (c / prev - 1) * 100 if (prev and prev > 0) else 0.0
        out.append({
            "date": str(r.get("time") or r.get("date") or ""),
            "open": o, "high": h, "low": l, "close": c,
            "volume": v, "turnover": float(r.get("turnover") or 0),
            "changePct": round(chg, 2),
        })
        prev = c
    return out[-n:]


def gray_checklist():
    """QMT 小资金 live 灰度前置检查（不实际下单）。"""
    print("[QMT 灰度清单]")
    ok = True
    for var in ("QMT_PATH", "QMT_ACCOUNT", "TRADE_LIVE"):
        v = os.environ.get(var, "")
        if not v:
            ok = False
        print("  %s=%s %s" % (var, v or "(空)", "✓" if v else "✗ 未设置"))
    gpath = os.path.join(_ROOT, "data", "trade_guard.json")
    if os.path.exists(gpath):
        print("  trade_guard.json 存在 ✓")
        try:
            g = json.load(open(gpath, encoding="utf-8"))
            print("    风控: enabled=%s maxOrderQty=%s dailyMaxOrders=%s" % (
                g.get("enabled"), g.get("maxOrderQty"), g.get("dailyMaxOrders")))
        except Exception:
            print("    trade_guard.json 解析失败 ✗")
            ok = False
    else:
        print("  trade_guard.json 缺失 ✗（先建风控闸门：data/trade_guard.json）")
        ok = False
    print("  结论: %s" % ("可灰度（TRADE_LIVE=1 后跑 auto_trader --live 小资金）"
                         if ok else "未就绪——按 qmt.py 文档准备 QMT 后重跑 --selftest"))
    return ok


def main():
    ap = argparse.ArgumentParser(description="QMT 实时行情/灰度自检")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--graytest", action="store_true")
    args = ap.parse_args()
    if args.graytest:
        return 0 if gray_checklist() else 1
    # 默认 selftest
    try:
        bars = realtime_bars("sh600000", 5)
        print("selftest OK，取到 %d 根: %s" % (len(bars), bars[-1]))
        return 0
    except NotReadyError as e:
        print("selftest 未就绪（预期，未连券商）: %s" % e)
        return 2


if __name__ == "__main__":
    sys.exit(main())
