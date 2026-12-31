# -*- coding: utf-8 -*-
"""「共振伏击」（UI 统一称「埋伏」）扫描（PC 端，与 APK ResonanceAmbushKit 同口径；2026-11-16）。

代码层命名 = 共振伏击（Resonance Ambush）：买共振≥3 且 卖=0（或净买≥3）+ 信号日涨幅≤3%
+ 趋势闸 + 有效性过滤，收盘后确认（close_only），真实可执行日=次日开盘。
STRATEGY_NAME 供日志/台账统一标识；UI 文案仍用「埋伏」。

用户口径：找近 1~3 个交易日出现**强共振买入信号、但信号日股价没怎么涨**（≤3%，
含随大盘下跌）的票；当日刚出强共振信号的票无论涨幅都收。按信号交易日分组，
最新在前；供 PC 后台（publish）每轮产出 data/picks/resonance_ambush.json，
与股池/雷达 APK 埋伏页同一份算法（单一事实源 = smalltools/t/t_resonance.py）。

用法：
  python smalltools/resonance/resonance_ambush.py                 # 扫全池，落盘 + 打印摘要
  python smalltools/resonance/resonance_ambush.py --max-codes 50  # 小样本
  python smalltools/resonance/resonance_ambush.py --quiet         # 只落盘不打印

被 publish_candidates.py 每轮以 `scan_and_save()` 调用；失败不影响主推送。
"""
from __future__ import print_function

import argparse
import datetime as dt
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

ROOT = ROOT
sys.path.insert(0, os.path.join(ROOT, "smalltools"))

from kline.kline_store import load_store                 # noqa: E402
from t.t_resonance import WIN, MIN_STRONG              # noqa: E402
from resonance.resonance_signals import _signal_points      # noqa: E402
from screen import trend_gate as _trend_gate # noqa: E402  2026-11-17 趋势必要条件闸
from resonance import resonance_trade as _rt # noqa: E402  2026-11-18 共振买入有效性过滤
from collections import defaultdict                  # noqa: E402
from wave import wave_point6 as _P6                    # noqa: E402 四信号排序（2026-12-11）
from tools.turning_d import turning_d_signal as _turn_d  # noqa: E402
from phase import phase4_indicators as _PI             # noqa: E402

OUT = os.path.join(ROOT, "data", "picks", "resonance_ambush.json")
# 2026-11-18 同步 APK：埋伏从"只看当天"改为近5日持续展示（APK ResonanceAmbushKit.LOOKBACK_DAYS=5），
# 按日期分组展示；强共振票不再隔天消失。
STRATEGY_NAME = "共振伏击"
LOOKBACK_DAYS = 5
MAX_GAIN_PCT = 3.0
MIN_RESONANCE = 3   # ≥3 信号同日共振才显示（与 APK ResonanceAmbushKit 一致）
# 2026-12-25 用户口径：埋伏显示的共振信号必须「卖=0 且 买共振-卖共振 >= 3」
MIN_NET_RESONANCE = 3


def _bench_of(code):
    """与 APK PositionAdvice.boardIndex 同口径（只看代码）。"""
    c = str(code or "")
    if c.startswith(("sh688", "sz688", "sh689", "sz689")):
        return "sh000688"
    if c.startswith(("sz300", "sz301")):
        return "sz399006"
    return "sh000001"


def _bench_text(store, code):
    """大盘闸摘要（复用 _bench_gate；失败返回空串）。"""
    try:
        from screen.bench_gate import state_of_snaps, text_of
        bc = _bench_of(code)
        snaps = ((store.get(bc) or {}).get("snaps")) if isinstance(store.get(bc), dict) else None
        st = state_of_snaps(snaps or [])
        if not st:
            st = state_of_snaps((store.get("sh000001") or {}).get("snaps") or [])
        return text_of("", bc, st, MIN_STRONG) if st else ""
    except Exception:  # noqa: BLE001
        return ""


# 2026-11-19：ST 过滤统一走 _resonance_signals.is_tradeable（埋伏/执行器单一来源）
from resonance.resonance_signals import is_tradeable  # noqa: E402


def scan(store=None, max_codes=0):
    store = store if store is not None else load_store()
    codes = [c for c in store.keys() if not str(c).startswith(("sh000", "sz399", "sh000688"))]
    if max_codes:
        codes = codes[:max_codes]
    hits = []
    bench_cache = {}
    scanned = 0
    for code in codes:
        item = store.get(code) or {}
        raw_snaps = (item.get("snaps") or []) if isinstance(item, dict) else (item or [])
        # 2026-11-19 审查修：ST 过滤多来源取值（item/snaps末根），脏数据加 isinstance 守卫，
        # 避免单点缺失导致 ST 漏检或 AttributeError 让整份 JSON 变空。
        if not is_tradeable(code, item=item, snaps=raw_snaps):
            continue
        snaps = [s for s in raw_snaps if s.get("close") and s.get("high") and s.get("low")]
        if len(snaps) < 40:
            continue
        scanned += 1
        n = len(snaps)
        # 2026-12-11 四信号预计算（data/stats/signal_combo_bt.json 排序口径）
        try:
            _p6ind = _P6.compute_all(snaps)
            _piind = _PI.compute(snaps)
        except Exception:
            _p6ind, _piind = None, None
        # 2026-11-16 用户最终口径（与 APK ResonanceAmbushKit 完全一致）：
        #   2026-12-26 细化：只看信号日当天（买>=3且卖=0；同日卖点失效；次日卖点+下跌失效）；
        #   逐日同日信号数（不 compress / 不 ±2 扩散）—— 避免簇代表日漂移误判窗口。
        win = snaps[-80:]
        sig = _signal_points(win)
        m = len(win)
        buy = defaultdict(set)
        sell = defaultdict(set)
        for name, (bs, ss2) in sig.items():
            for i in bs:
                buy[i].add(name)
            for i in ss2:
                sell[i].add(name)
        lowest = max(0, m - 1 - LOOKBACK_DAYS)
        # 2026-12-26 信号日口径（细化）：
        #   · 信号日当天：买信号>=3 且 当天无卖点（同日出现卖点→买点失效；日线无先后时刻，保守判失效）
        #   · 次日失效：d+1 出现卖点信号 且 次日收盘<信号日收盘 → d 日买点失效
        #   · 信号日之后不再做「其后无卖共振」后视过滤（之后的卖点由退出/反T处理）
        def _signal_day_ok(bn, sn):
            return int(sn or 0) == 0 and int(bn or 0) >= MIN_RESONANCE

        def _next_day_invalid(d):
            if d + 1 >= m:
                return False
            try:
                c0 = float(win[d].get("close") or 0)
                c1 = float(win[d + 1].get("close") or 0)
            except (TypeError, ValueError):
                return False
            return (len(sell.get(d + 1, ())) > 0) and c0 > 0 and c1 > 0 and c1 < c0

        last_buy = None
        for d in range(m - 1, lowest - 1, -1):
            if not _signal_day_ok(len(buy[d]), len(sell.get(d, ()))):
                continue
            if _next_day_invalid(d):
                continue
            last_buy = d
            break
        if last_buy is None:
            continue
        # 2026-11-17 趋势必要条件（与 APK TrendGate.kt 同口径）：共振≥3 还不够，
        # 趋势必须向上/有支撑；剑桥科技这类中枢持续下移的票即使最低位共振也不入选。
        trend_ok, trend_label, _, _ = _trend_gate.evaluate(win)
        if not trend_ok:
            continue
        # 2026-11-18 用户口径①：历史「买共振后均收益≤0」的票不能买（有效性过滤）。
        # 样本不足(<2笔)保守放行；与 APK ResonanceTradeAlgo.effectiveness 同口径。
        _avg, _wr, _en, _valid = _rt.eval_effectiveness(win, min_strong=MIN_RESONANCE,
                                                        max_hold=10, code=code)
        if _en >= 2 and not _valid:
            continue
        d = last_buy
        sig = win[d]
        sig_close = float(sig["close"])
        gain = 0.0
        if d >= 1 and sig_close > 0 and float(win[d - 1]["close"]) > 0:
            gain = (sig_close / float(win[d - 1]["close"]) - 1.0) * 100.0  # 仅展示，不筛选
        bc = _bench_of(code)
        if bc not in bench_cache:
            bench_cache[bc] = _bench_text(store, code)
        gi = len(snaps) - len(win) + d
        try:
            _six_ok = bool(_p6ind and _P6.buy_point(snaps, gi, ind=_p6ind).get("ok"))
        except Exception:
            _six_ok = False
        try:
            _d_ok = bool(_turn_d(snaps, gi, ind=_piind)[0])
        except Exception:
            _d_ok = False
        # 2026-12-31 指标硬闸（只用信号日及之前数据，无未来函数）：
        # KDJ K下穿D / MACD刚变绿直接剔除；OBV&BOLL 双均线上方与刚上穿额外加分
        # 通用指标 pipeline（与四周期选股同一事实源）
        try:
            from signals import indicator_pipeline as _IP
            _ig = _IP.run_one(snaps[:gi + 1])
            _ig_veto = bool(_IP.enabled() and _ig.get("hard_veto"))
        except Exception:  # noqa: BLE001
            _ig, _ig_veto = {}, False
        if _ig_veto:
            continue
        _ig_pri = int(_ig.get("priority") or 0)
        _ig_kdj = _ig.get("kdj_label") or ""
        _ig_macd = _ig.get("macd_label") or ""
        _ig_ob = _ig.get("obv_bb_label") or ""
        hits.append({
            "code": code,
            "name": sig.get("name") or item.get("name") or "",
            "price": round(float(win[-1]["close"]), 3),
            "signal_date": sig.get("date") or "",
            "signal_gain_pct": round(gain, 3),
            "buy_count": len(buy[d]),
            "sell_count": len(sell.get(d, ())),
            "net_buy": len(buy[d]) - len(sell.get(d, ())),
            "bench": bench_cache[bc],
            "trend_label": trend_label,
            "six_ok": _six_ok, "d_type": _d_ok,
            "strong": "MA20多头" in trend_label,
            "indicator_priority": _ig_pri,
            "kdj_label": _ig_kdj, "macd_label": _ig_macd, "obv_bb_label": _ig_ob,
            # 收盘后才确认的信号：不可在信号日收盘成交，真实可执行日为次日开盘
            "signal_timing": "close", "close_only": True,
            "executable_from": "next_open",
        })
        # 2026-12-31 五年回测（bt/ambush_multiyear_bt.py）：分板块基本面质量
        # quality_ok 94.7%/+7.30%/≥5% 46.7% 显著优于 fail 93.1%/+6.03%/37.6%，
        # 且双创(科创+7.49%/创业+7.72%)弹性高于主板(+5.47%)，故按板块分档 PE 容忍
        try:
            from resonance import board_quality_filter as _BQ
            _q = _BQ.judge(code)
            hits[-1]["board"] = _q["board"]
            hits[-1]["quality_ok"] = _q["ok"]
            hits[-1]["quality_why"] = _q["why"]
        except Exception:  # noqa: BLE001
            hits[-1]["board"], hits[-1]["quality_ok"] = "", None
    # 2026-11-18 同步 APK：删除"只留全市场最新交易日"的强制对齐——
    # APK 已改为近5日按日期分组持续展示，PC 不再剔除前几天信号。
    # 按信号交易日分组（最新在前），组内按涨幅升序
    groups_map = {}
    for h in hits:
        groups_map.setdefault(h["signal_date"], []).append(h)
    groups = []
    for date in sorted(groups_map.keys(), reverse=True):
        # 2026-12-11：D型为核心，共振+D 最优；六维+D 次之（统计见 §164.9）
        rows = sorted(groups_map[date], key=lambda x: (
            (100 if x.get("d_type") else 0)
            + (40 if int(x.get("buy_count") or 0) >= 3 else 0)
            + (20 if x.get("six_ok") else 0)
            + (20 if x.get("quality_ok") else 0)
            + 4 * int(x.get("indicator_priority") or 0)
            + (5 if x.get("strong") else 0)
            - float(x.get("signal_gain_pct") or 0) / 100.0), reverse=True)
        groups.append({"date": date, "count": len(rows), "hits": rows})
    # 2026-11-17 方案A：PC「观察中」区——观察池(watchlist.json)+持仓(_holdings.json)里
    # 当日无 ≥3 共振的票，单列展示（与 APK ResonanceAmbushKit.watching 一致）。已命中共振的不重复列。
    watching = _build_watching(store, {h["code"] for h in hits})
    return {
        "updated": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "lookback_days": LOOKBACK_DAYS,
        "max_gain_pct": MAX_GAIN_PCT,
        "min_resonance": MIN_RESONANCE,
        "min_net_resonance": MIN_NET_RESONANCE,
        "scanned": scanned,
        "hit_count": len(hits),
        "groups": groups,
        "watching": watching,
    }


def _full_code(code):
    """裸码 → sh/sz 前缀（与 store 键一致）。"""
    c = "".join(ch for ch in str(code or "") if ch.isdigit())
    if len(c) < 6:
        return ""
    c = c[-6:]
    if c[0] in ("6", "9"):
        return "sh" + c
    if c[0] in ("0", "3"):
        return "sz" + c
    if c[0] in ("4", "8"):
        return "bj" + c
    return "sh" + c


def _load_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return []


def _build_watching(store, hit_codes):
    """观察池+持仓中当日无共振的票 → 观察区行。"""
    root_dir = os.path.join(ROOT, "data")
    items = []
    seen = set()
    for fn in ("watchlist.json", "holdings.json"):
        raw = _load_json(os.path.join(root_dir, fn))
        if isinstance(raw, dict):
            raw = list(raw.values())
        for r in raw if isinstance(raw, list) else []:
            if not isinstance(r, dict):
                continue
            code = _full_code(r.get("code") or r.get("stockCode"))
            if not code or code in hit_codes or code in seen:
                continue
            seen.add(code)
            name = r.get("name") or r.get("stock_name") or code
            item = store.get(code) or {}
            snaps = item.get("snaps") if isinstance(item, dict) else item
            snaps = [s for s in (snaps or []) if s.get("close")]
            price = float(snaps[-1]["close"]) if snaps else 0.0
            gain = 0.0
            if len(snaps) >= 2 and float(snaps[-2]["close"]) > 0:
                gain = (price / float(snaps[-2]["close"]) - 1.0) * 100.0
            note = "本机无日线·可补数" if not snaps else "当日无≥%d买共振" % MIN_RESONANCE
            items.append({
                "code": code, "name": name, "price": round(price, 3),
                "signal_date": "观察中" if snaps else "缺日线",
                "signal_gain_pct": round(gain, 3),
                "buy_count": 0, "bench": note,
            })
    return items


def scan_and_save(store=None, max_codes=0, quiet=False):
    try:
        res = scan(store=store, max_codes=max_codes)
        # 2026-11-18 审查修：原子写（守护每轮 + GUI 重算可能并发），避免残缺 JSON
        import tempfile as _tf
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        fd, tmp = _tf.mkstemp(prefix="_ambush_", suffix=".json", dir=os.path.dirname(OUT))
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
        os.replace(tmp, OUT)
        if not quiet:
            print("共振埋伏：扫描 %d 只，命中 %d 只，%d 个交易日 → %s"
                  % (res["scanned"], res["hit_count"], len(res["groups"]), OUT))
            for g in res["groups"][:5]:
                lead = g["hits"][0] if g["hits"] else {}
                print("  %s · %d 只 · 领头 %s(%s) 买%d信号 涨幅%+.2f%%"
                      % (g["date"], g["count"], lead.get("name", ""), lead.get("code", ""),
                         lead.get("buy_count", 0), lead.get("signal_gain_pct", 0.0)))
        return res
    except Exception as e:  # noqa: BLE001
        if not quiet:
            print("共振埋伏扫描失败：%s: %s" % (type(e).__name__, e))
        return {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-codes", type=int, default=0)
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()
    scan_and_save(max_codes=a.max_codes, quiet=a.quiet)


if __name__ == "__main__":
    main()
