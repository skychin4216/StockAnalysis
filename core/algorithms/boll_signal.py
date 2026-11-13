# -*- coding: utf-8 -*-
"""布林带 BB / 威廉指标 WR —— **只用本机行情本地计算**（2026-11-11 用户口径）。

用户明确：BB 布林带信号「自己读取 QMT 行情数据本地计算完全不受限制；
如果是调用外部第三方 BB 信号 API，受监管沙箱限制，外网接口无法放行，
只能本地自主计算指标」。

## 硬约束（本模块强制）
1. **零外部信号 API**：本文件不 import requests / urllib / httpx，
   不发任何网络请求，不读任何第三方 BB 指标服务。
   `EXTERNAL_SIGNAL_APIS = ()` 即契约，`security_scan()` 会自检源码。
2. 行情来源只有两处：QMT/xtquant 本地客户端读到的 K 线，
   或仓库 `data/kline_store.json`（离线兜底）。
3. 口径与 `smalltools/_indicators.boll` / `TradeTechExtras.kt` 一致：
   BOLL(20,2)、**总体标准差 ddof=0**、`%b=(C-lower)/(upper-lower)`；
   `WR(10)=(HHV10-C)/(HHV10-LLV10)*100`（越大越超跌）。
4. BB / WR **只定买卖点、不判方向**（5 日方向 AUC≈0.51），
   不进选股打分，只做位置/超买超卖标签。

用法：
    python -m core.algorithms.boll_signal --selftest
    python -m core.algorithms.boll_signal --code sh600000 --source qmt
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys

EXTERNAL_SIGNAL_APIS = ()          # 契约：永远为空
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _syspath():
    for p in (_ROOT, os.path.join(_ROOT, "smalltools")):
        if p not in sys.path:
            sys.path.insert(0, p)


def security_scan() -> dict:
    """自检：本模块源码里不得出现任何外部 BB 信号 API / 网络请求。"""
    src = open(os.path.abspath(__file__), encoding="utf-8").read()
    # 去掉注释/文档字符串里的说明文字，只看可执行代码
    code = "\n".join(ln for ln in src.splitlines()
                     if not ln.lstrip().startswith(("#", "*", '"""', "'''")))
    bad = []
    for pat in (r"\brequests\.", r"\burllib\.", r"\bhttpx\.",
                r"https?://[^\s\"']*boll", r"bb[-_]?signal[-_]?api",
                r"\bsocket\."):
        if re.search(pat, code, re.I):
            bad.append(pat)
    return {"external_apis": list(EXTERNAL_SIGNAL_APIS),
            "violations": bad, "ok": not bad,
            "note": "BB/WR 全部由本机 OHLC 现算，无外部指标服务"}


def boll(closes, n: int = 20, dev: float = 2.0):
    """BOLL(n, dev) → dict。数据不足返回 None。总体标准差 ddof=0。"""
    vals = [float(x) for x in closes if x is not None]
    if len(vals) < n or n < 2:
        return None
    w = vals[-n:]
    mid = sum(w) / n
    sd = math.sqrt(sum((x - mid) ** 2 for x in w) / n)
    up, low = mid + dev * sd, mid - dev * sd
    c = w[-1]
    pctb = (c - low) / (up - low) if up > low else 0.5
    return {
        "n": n, "dev": dev, "mid": round(mid, 4),
        "upper": round(up, 4), "lower": round(low, 4),
        "sd": round(sd, 4), "close": round(c, 4),
        "pctb": round(pctb, 4),
        "bandwidth_pct": round((up - low) / mid * 100, 4) if mid > 0 else 0.0,
    }


def williams_r(highs, lows, closes, n: int = 10):
    """WR(n) 0~100，越大越超跌。数据不足返回 None。"""
    if len(highs) < n or len(lows) < n or len(closes) < n or n < 2:
        return None
    hh = max(float(x) for x in highs[-n:])
    ll = min(float(x) for x in lows[-n:])
    c = float(closes[-1])
    v = (hh - c) / (hh - ll) * 100 if hh > ll else 50.0
    return round(v, 2)


def position_of(pctb: float) -> str:
    """BB 位置文字（与 APK `TradeTechExtras.kt` / `_useful_cols` 同口径）。"""
    if pctb is None:
        return "数据不足"
    if pctb < 0:
        return "跌破下轨"
    if pctb <= 0.2:
        return "下轨超跌区"
    if pctb <= 0.45:
        return "中轨下方"
    if pctb <= 0.55:
        return "中轨附近"
    if pctb < 0.8:
        return "中轨上方"
    if pctb <= 1.0:
        return "上轨强势区"
    return "突破上轨"


def signal_from_bars(bars, n: int = 20, dev: float = 2.0, wr_n: int = 10) -> dict:
    """从 OHLC bars 本地算 BB/WR 信号（零网络）。"""
    rows = [b for b in (bars or []) if isinstance(b, dict)
            and float(b.get("close") or 0) > 0]
    if len(rows) < n:
        return {"ok": False, "error": "K线不足 %d 根（需 ≥%d）" % (len(rows), n)}
    closes = [float(b["close"]) for b in rows]
    highs = [float(b.get("high") or b["close"]) for b in rows]
    lows = [float(b.get("low") or b["close"]) for b in rows]
    bb = boll(closes, n, dev)
    wr = williams_r(highs, lows, closes, wr_n)
    pctb = bb["pctb"]
    # 只给「位置/买卖点参考」，不给涨跌方向预测
    hint = []
    if pctb <= 0.2:
        hint.append("贴近下轨：低吸档参考 %.2f" % bb["lower"])
    elif pctb >= 0.8:
        hint.append("贴近上轨：高抛档参考 %.2f" % bb["upper"])
    else:
        hint.append("带内震荡：以中轨 %.2f 为枢轴" % bb["mid"])
    if wr is not None and wr >= 80:
        hint.append("WR%.0f 超跌" % wr)
    elif wr is not None and wr <= 20:
        hint.append("WR%.0f 超买" % wr)
    if bb["bandwidth_pct"] < 4.0:
        hint.append("带宽 %.1f%% 收敛（变盘前兆，不判方向）" % bb["bandwidth_pct"])
    return {
        "ok": True, "source": "local_compute", "external_api": False,
        "date": str(rows[-1].get("date") or ""),
        "boll": bb, "wr": wr, "position": position_of(pctb),
        "hint": " ｜ ".join(hint),
        "disclaimer": "BB/WR 只定买卖点不判方向（5日方向 AUC≈0.51），不进选股打分",
    }


def _bars_from_qmt(code, count):
    """QMT/xtquant 本地客户端行情；未就绪抛异常由调用方回退。"""
    _syspath()
    from core.trading.instrument import normalize
    ins = normalize(code)
    if not ins.xt:
        raise ValueError("无法识别证券代码: %s" % code)
    try:
        from core.broker_api.qmt_quote import realtime_bars
        return realtime_bars(ins.secid, max(count, 60))
    except Exception:
        from core.broker_api.xtquant_full import XtquantFull
        return XtquantFull().kline(ins.xt, count=max(count, 60))


def _bars_from_store(code, count):
    """离线兜底：data/kline_store.json（唯一本地 K 线源）。"""
    _syspath()
    from core.trading.instrument import normalize
    ins = normalize(code)
    import _kline_store as ks
    store = ks.load_store() or {}
    for key in (ins.secid, ins.xt, ins.bare):
        snaps = (store.get(key) or {}).get("snaps") or []
        # 池外/次新股可能不足 count，但只要 ≥20 根就够算 BOLL(20)，
        # 不应因为「不足 120」直接返回空（旧实现就这样漏掉了全部短历史票）。
        if len(snaps) >= 20:
            return snaps[-max(count, 60):]
    return []


def compute(code: str, count: int = 120, source: str = "auto",
            n: int = 20, dev: float = 2.0, wr_n: int = 10) -> dict:
    """对外入口：source=auto → QMT 优先，失败回落 kline_store。"""
    bars, used, err = [], "", ""
    if source in ("auto", "qmt"):
        try:
            bars = _bars_from_qmt(code, count)
            used = "qmt_local"
        except Exception as e:                                  # noqa: BLE001
            err = "%s: %s" % (type(e).__name__, e)
    if not bars:
        try:
            bars = _bars_from_store(code, count)
            used = "kline_store"
        except Exception as e:                                  # noqa: BLE001
            err += " | store: %s" % e
    out = signal_from_bars(bars, n=n, dev=dev, wr_n=wr_n)
    out.update({"code": code, "source": used or "none",
                "n_bars": len(bars), "fallback_error": err})
    return out


def selftest() -> dict:
    # 构造 20 根等差收盘，人工核对 mid / sd
    closes = [10.0 + i * 0.5 for i in range(20)]
    bb = boll(closes, 20, 2.0)
    exp_mid = sum(closes) / 20
    exp_sd = math.sqrt(sum((x - exp_mid) ** 2 for x in closes) / 20)
    ok_num = (abs(bb["mid"] - round(exp_mid, 4)) < 1e-9
              and abs(bb["sd"] - round(exp_sd, 4)) < 1e-9)
    highs = [c + 1 for c in closes]
    lows = [c - 1 for c in closes]
    wr = williams_r(highs, lows, closes, 10)
    sig = signal_from_bars(
        [{"date": "2026-01-%02d" % (i + 1), "open": c, "high": c + 1,
          "low": c - 1, "close": c} for i, c in enumerate(closes)])
    return {
        "boll": bb, "expected_mid": round(exp_mid, 4),
        "expected_sd": round(exp_sd, 4), "numeric_ok": ok_num,
        "wr": wr, "signal": sig, "security": security_scan(),
        "all_ok": ok_num and sig.get("ok") and security_scan()["ok"],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="本地 BOLL/WR 信号（零外部 API）")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--code", default="sh600000")
    ap.add_argument("--source", default="auto", choices=["auto", "qmt", "store"])
    ap.add_argument("--scan", action="store_true", help="安全自检：确认无外部 BB API")
    a = ap.parse_args()
    if a.scan:
        print(json.dumps(security_scan(), ensure_ascii=False, indent=2))
        return 0
    if a.selftest:
        print(json.dumps(selftest(), ensure_ascii=False, indent=2))
        return 0
    print(json.dumps(compute(a.code, source=a.source), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
