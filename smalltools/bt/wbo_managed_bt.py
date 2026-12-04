# -*- coding: utf-8 -*-
"""生产短线链（WBO）事件驱动回测：每日盯盘卖出 + 大盘/个股强度入场闸（2008 起）。

## 用户口径（2026-11-29）
1. 卖出不能死拿 N 日收盘：见机行事——BB/OBV 波峰拐（主战场卖点）+ MACD/KDJ/RSI/量能
   + 个股对应大盘状态，逐日判定。
2. 入场结合大盘：大盘下跌且个股/板块不强 → 没必要选（不是砍亏损段，是不开仓）。

## 模拟规则（无未来函数）
- 锚点 = 每月最后交易日；锚点收盘后跑 `scan_short(asof)`（裁剪 140 根，结果缓存复用）。
- 买入 = 锚点次日开盘，每份 20% 仓位，单边成本 0.2%。
- 卖出信号（每日收盘判定 → 次日开盘执行；买入后持有≥2日才检查技术信号）：
  ① 主战场卖点 `_wave_main_battle.is_sell`（波峰+BB/OBV峰拐下）
  ② MACD 死叉（DIF 下穿 DEA）
  ③ KDJ：J>90 后回落且 K<D
  ④ RSI6>80 后回落 >5
  ⑤ 放量大跌：单日 ≤-5% 且量 ≥1.8×20日均量
  ⑥ 破位：收盘 < MA10 且 MA10 下行
  ⑦ 大盘急跌保护：上证当日 ≤-3% 或 state3=跌透 → 全部清仓
  ⑧ 兜底：持有 ≥30 交易日
- A/B 闸（仅 B 组）：
  大盘闸 = 上证 chg5≤-4 或 (chg20≤-5 且收盘<MA20) → 本轮不开仓；
  个股闸 = 个股 20 日涨幅 − 大盘 20 日涨幅 <0（个股/板块跑输大盘）→ 跳过该票。

## 输出
`data/stats/_wbo_managed_bt.json`（A/B 汇总+逐笔） + `data/stats/_wbo_managed_bt.jsonl`
用法：python smalltools/bt/wbo_managed_bt.py
"""
from __future__ import print_function
import argparse
import io
import json
import os
import statistics
import sys
import time

import os as _os, sys as _sys
import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)      # smalltools/
_ROOT = _os.path.dirname(_TOOLS)      # 仓库根
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
ROOT = _ROOT  # 兼容正文原变量名（搬迁到子目录后 HERE 层级+1，产物仍落仓库根 data/）
from kline import kline_store as K 
from kline import kline_clean as KC
from wbo import wbo_short as _wbo_short 
from wave.wave_main_battle import is_sell as wbo_sell
from wave.wave_main_battle import shapes as _wbo_shapes
from wave.wave_system_bt import build_turn_maps as _wbo_turns
from market.market_env import state3

# ---------- 波峰卖点加速（2026-11-30）----------
# `is_sell()` 每次调用都对**整条序列**重算 chan3 分型 + BB/OBV 谷峰拐（实测 1.1ms/次，
# 且 build_turn_maps 占 80%+：单次回测 400 天就要 110 秒）。
# 但它们只依赖 snaps 本身、与 i 无关 → 按 (序列对象, 长度) 记忆化，
# i 的判定逐字复刻 is_sell 的写法（scheme='A', require_turn=True）。
_TURN_MEMO = {}


def _turn_of(snaps):
    key = id(snaps)
    ent = _TURN_MEMO.get(key)
    if ent is not None and ent[0] is snaps and ent[1] == len(snaps):
        return ent[2], ent[3]
    _, pk = _wbo_shapes(snaps, "A")
    _, st = _wbo_turns(snaps)
    _TURN_MEMO[key] = (snaps, len(snaps), pk, st)
    return pk, st


def wbo_sell_fast(snaps, i):
    """等价于 `_wave_main_battle.is_sell(snaps, i)`（scheme='A'、require_turn=True）。"""
    if not snaps:
        return False
    if i < 30 or i >= len(snaps):
        return False
    pk, st = _turn_of(snaps)
    rng = range(max(0, i - 2), i + 1)
    if not any(t in pk for t in rng):
        return False
    return any(k in st for k in range(max(0, i - 2), i + 1))

CACHE = os.path.join(ROOT, "data", "cache", "_wbo_anchor_picks_cache.json")
OUT = os.path.join(ROOT, "data", "stats", "_wbo_managed_bt.json")
OUTL = os.path.join(ROOT, "data", "_wbo_managed_bt.jsonl")
COST = 0.2          # 单边 %
BENCH = "sh000001"
CROP = 140
MAX_HOLD = 30
POSITION_PCT = 0.2


# ---------- 指标 ----------
def _ema(seq, n):
    k = 2.0 / (n + 1)
    out = [seq[0]]
    for x in seq[1:]:
        out.append(out[-1] * (1 - k) + x * k)
    return out


def indicators(snaps, i):
    """返回截至 i 的 macd/kdj/rsi6/ma10/量比 dict（O(i) 但 i≤140 已裁剪）。"""
    c = [float(s["close"]) for s in snaps[:i + 1]]
    h = [float(s.get("high") or s["close"]) for s in snaps[:i + 1]]
    l = [float(s.get("low") or s["close"]) for s in snaps[:i + 1]]
    v = [float(s.get("volume") or 0) for s in snaps[:i + 1]]
    n = len(c)
    out = {}
    if n >= 26:
        e12, e26 = _ema(c, 12), _ema(c, 26)
        dif = [a - b for a, b in zip(e12, e26)]
        dea = _ema(dif, 9)
        out["macd_x"] = (dif[-1] < dea[-1] and dif[-2] >= dea[-2])
    if n >= 9:
        k9, d9, j9 = [], [], []
        kk, dd = 50.0, 50.0
        for j in range(8, n):
            hh, ll = max(h[j - 8:j + 1]), min(l[j - 8:j + 1])
            rsv = (c[j] - ll) / (hh - ll) * 100 if hh > ll else 50.0
            kk = kk * 2 / 3 + rsv / 3
            dd = dd * 2 / 3 + kk / 3
            k9.append(kk)
            d9.append(dd)
            j9.append(3 * kk - 2 * dd)
        out["kdj_death"] = (len(j9) >= 2 and j9[-2] >= 90 and j9[-1] < j9[-2]
                            and k9[-1] < d9[-1])
    if n >= 7:
        gains, losses = [], []
        for j in range(n - 6, n):
            ch = c[j] - c[j - 1]
            gains.append(max(ch, 0))
            losses.append(max(-ch, 0))
        rs = (sum(gains) / 6) / (sum(losses) / 6) if sum(losses) > 0 else 100.0
        out["rsi6"] = 100 - 100 / (1 + rs)
    out["ma10"] = sum(c[-10:]) / 10 if n >= 10 else None
    out["ma10_prev3"] = sum(c[-13:-3]) / 10 if n >= 13 else None
    out["ma20"] = sum(c[-20:]) / 20 if n >= 20 else None
    out["ma20_prev5"] = sum(c[-25:-5]) / 20 if n >= 25 else None
    out["ma60"] = sum(c[-60:]) / 60 if n >= 60 else None
    out["ma60_prev5"] = sum(c[-65:-5]) / 60 if n >= 65 else None
    out["vol_vs20"] = v[-1] / (sum(v[-21:-1]) / 20) if n >= 21 and sum(v[-21:-1]) > 0 else 1.0
    out["chg1"] = c[-1] / c[-2] - 1 if n >= 2 else 0
    out["chg20"] = c[-1] / c[-21] - 1 if n >= 21 else 0
    return out


def rules_of(mode):
    """模式 → 卖出规则集（2026-11-30 抽出，供消融/网格复用）。

    键：maxhold（兜底天数，None=不兜底）/ bench（大盘急跌阈值，None=关）/
        stop（止损幅度，None=关）/ wave/kdj/rsi/vol（布尔开关）。
    ⚠ A/B/C 的规则集与抽出前**逐项一致**，重跑结果可直接对旧结果。
    """
    A = dict(maxhold=MAX_HOLD, bench=0.03, stop=0.08, wave=1, kdj=1, rsi=1, vol=1)
    if mode in ("A", "B", "C"):
        return dict(A)
    if mode == "H":
        return dict(maxhold=20, bench=None, stop=None, wave=0, kdj=0, rsi=0, vol=0)
    if mode == "D":
        return dict(maxhold=MAX_HOLD, bench=None, stop=None, wave=1, kdj=0, rsi=0, vol=0)
    if mode == "E":
        return dict(maxhold=MAX_HOLD, bench=0.03, stop=0.12, wave=1, kdj=0, rsi=0, vol=0)
    # ---- 消融 / 参数网格（只用于回答"负贡献规则要不要删"）----
    if mode == "A_nostop":          # A 去掉止损-8%
        return dict(A, stop=None)
    if mode == "A_nobench":         # A 去掉大盘急跌保护
        return dict(A, bench=None)
    if mode == "A_novol":           # A 去掉放量大跌
        return dict(A, vol=0)
    if mode == "A_nokdj":           # A 去掉 KDJ + RSI
        return dict(A, kdj=0, rsi=0)
    if mode.startswith("STOP_"):    # A 只在止损幅度上换档（0=无止损）
        pct = float(mode.split("_")[1])
        return dict(A, stop=(pct / 100.0) if pct > 0 else None)
    # ---- 减仓式风控（用户口径：先减仓做T，趋势坏了才清）----
    if mode == "A_half":            # A 的规则集不变，只是每次都先卖一半（隔离"减半 vs 清仓"）
        return dict(A)
    if mode == "P":
        return dict(P_RULES)
    if mode == "P_soft":            # 破位先减半，只有跌破 MA60 才清
        return dict(P_RULES, trend_break=0.5)
    if mode == "P_wave":            # 只留波峰拐+趋势破位+硬止损（去掉大盘/动量）
        return dict(P_RULES, bench=0, mom=0, vol=0)
    if mode == "P_nohard":          # 减仓式但去掉 -15% 硬止损（验证"硬止损是否还需要"）
        return dict(P_RULES, hard_stop=None)
    raise KeyError("未知 mode: %s" % mode)


P_MODES = ("P", "P_soft", "P_wave", "P_nohard")


def sell_reason(snaps, i, hold_days, bench_today, cost, mode="A", rules=None):
    """返回卖出原因字符串或 None（每日收盘判定）。"""
    r = rules or rules_of(mode)
    mh = r.get("maxhold")
    if mh is not None and hold_days >= mh:
        return "持有满%d日" % mh if mode == "H" else "兜底持有到期"
    # 急跌事件保护：当日大跌（瞬时事件，非持续状态）
    bth = r.get("bench")
    if bth and hold_days >= 1 and bench_today and bench_today.get("chg1", 0) <= -bth:
        return "大盘急跌保护"
    sp = r.get("stop")
    if sp:
        c = float(snaps[i]["close"])
        if c / cost - 1 <= -sp:
            return "止损-%d%%" % round(sp * 100)
    if hold_days < 2:
        return None
    if r.get("wave") and wbo_sell_fast(snaps, i):
        return "波峰+BB/OBV峰拐"
    if r.get("kdj") or r.get("rsi") or r.get("vol"):
        ind = indicators(snaps, i)
        if r.get("kdj") and ind.get("kdj_death"):
            return "KDJ高位回落"
        if r.get("rsi"):
            rr = ind.get("rsi6")
            if rr is not None and rr > 80:
                rp = indicators(snaps, i - 1).get("rsi6")
                if rp is not None and rp - rr > 5:
                    return "RSI超买回落"
        if r.get("vol") and ind.get("chg1", 0) <= -0.05 and ind.get("vol_vs20", 0) >= 1.8:
            return "放量大跌"
    return None


# ---------- 减仓式风控（2026-11-30，用户口径：不是"一刀切清仓"，是先减仓做T，趋势坏了才清）----------
P_RULES = {
    # 硬止损只作最后防线（默认 -15%），真正的风控靠"技术减仓"
    "hard_stop": 0.15,
    # 趋势破位：收盘 < MA20 且 MA20 下行 → 清仓（比固定止损更早、更技术化）
    "trend_break": 1.0,      # 1.0=清仓；0.5=先减半（soft 档）
    "trend_break_ma60": 1.0,  # 收盘 < MA60 且 MA60 下行 → 清仓
    "bench": 0.03,           # 大盘单日 ≤-3% → 减半（不清，保留做T）
    "mom": 0.5,              # 浮亏 + MACD 死叉 → 减半
    "wave": 0.5,             # 波峰拐：先减半锁利，第二次再清
    "maxhold": MAX_HOLD,
    "vol": 0.0,              # 放量大跌：默认不单独触发（已含在趋势/动量里）
}


def p_decide(snaps, i, hold_days, bench_today, cost, R=None, reduced=False):
    """减仓式卖出决策 → (原因, 卖出比例) 或 None。

    比例语义：1.0 = 清仓、0.5 = 卖一半（余下留着做T/等趋势确认）。
    判据顺序 = 先判"还会不会继续跌"，再判"要不要落袋"，最后才是兜底。
    """
    R = R or P_RULES
    mh = R.get("maxhold")
    if mh is not None and hold_days >= mh:
        return ("兜底持有到期", 1.0)
    c = float(snaps[i]["close"])
    ratio = c / cost - 1
    hs = R.get("hard_stop")
    if hs and ratio <= -hs:
        return ("硬止损-%d%%" % round(hs * 100), 1.0)
    if hold_days < 1:
        return None
    ind = indicators(snaps, i)
    ma20, ma20p, ma60, ma60p = ind.get("ma20"), ind.get("ma20_prev5"), ind.get("ma60"), ind.get("ma60_prev5")
    # ① 趋势破位（技术转弱 → 直接清，不等固定止损）
    tb = R.get("trend_break") or 0.0
    if tb and ma20 is not None and ma20p is not None and c < ma20 and ma20 < ma20p:
        return ("趋势破位(MA20下行)", tb if not reduced else 1.0)
    # ①b 长趋势破位（跌破 MA60 且 MA60 下行）→ 清
    tb6 = R.get("trend_break_ma60") or 0.0
    if tb6 and ma60 is not None and ma60p is not None and c < ma60 and ma60 < ma60p:
        return ("趋势破位(MA60下行)", tb6)
    # ② 大盘急跌（瞬时事件，先减半不清，留仓做T）
    bth = R.get("bench") or 0.0
    if bth and bench_today and bench_today.get("chg1", 0) <= -bth:
        return ("大盘急跌减半", 0.5 if not reduced else 1.0)
    if hold_days < 2:
        return None
    # ③ 浮亏 + 动量转弱 → 减半
    mo = R.get("mom") or 0.0
    if mo and ratio < 0 and ind.get("macd_x"):
        return ("MACD死叉减半", 0.5 if not reduced else 1.0)
    # ④ 放量大跌 → 减半
    if R.get("vol") and ind.get("chg1", 0) <= -0.05 and ind.get("vol_vs20", 0) >= 1.8:
        return ("放量大跌减半", 0.5 if not reduced else 1.0)
    # ⑤ 波峰拐：先落袋一半，第二次再清
    wv = R.get("wave") or 0.0
    if wv and wbo_sell_fast(snaps, i):
        return ("波峰拐减半", 0.5 if not reduced else 1.0)
    return None


# ---------- 锚点扫描缓存 ----------
def build_picks_cache(full, ans):
    """锚点选票缓存。

    ⚠ 2026-11-30 修**缓存失效 bug**：原逻辑只看 `anchors` 是否相同，
    数据源换了（tencent0 脏序列 → tencent_raw_qcf 重建序列）缓存却照用 →
    拿旧选票跑新数据，结果不可比。
    → 加**数据指纹**（store 文件 mtime + size + 票数）：任一变化即重建缓存。
    """
    fp = _data_fingerprint(full)
    picks = None
    if os.path.exists(CACHE):
        try:
            d = json.load(io.open(CACHE, encoding="utf-8"))
            if d.get("anchors") == ans and d.get("fingerprint") == fp:
                if d.get("complete", True):
                    return d["picks"]
                picks = d.get("picks", {})
                print("  [续扫] 复用已扫描 %d/%d 个锚点" % (len(picks), len(ans)))
            elif d.get("anchors") == ans:
                print("  [缓存失效] 数据指纹变化（%s → %s），重建锚点选票"
                      % (d.get("fingerprint", "旧版"), fp))
        except (ValueError, OSError):
            pass
    if picks is None:
        picks = {}

    def _dump(complete):
        json.dump({"anchors": ans, "fingerprint": fp, "complete": complete, "picks": picks},
                  io.open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)

    for ai, asof in enumerate(ans):
        if asof in picks:
            continue
        cr = {}
        for k, v in full.items():
            s = [x for x in v["snaps"] if x["date"] <= asof]
            if len(s) >= 90:
                cr[k] = dict(v, snaps=s[-CROP:])
        try:
            rows = _wbo_short.scan_short(cr, asof=asof, max_items=5, main_board=True)
        except Exception as e:
            print("  %s ERR %s" % (asof, str(e)[:80]))
            rows = []
        picks[asof] = [{"code": r["code"], "name": r.get("name", ""), "score": r.get("score")} for r in rows]
        if (ai + 1) % 25 == 0:
            _dump(False)   # 增量落盘：中途被杀可续扫（227 锚点全量扫描约 40 分钟）
            print("  扫描 %d/%d" % (ai + 1, len(ans)))
    _dump(True)
    return picks


def _data_fingerprint(full):
    """数据指纹：store 文件 mtime + size + 票数 + 首末日期。"""
    try:
        st = os.stat(K.store_path())
        mtime = int(st.st_mtime)
        size = st.st_size
    except OSError:
        mtime, size = 0, -1
    n = len(full)
    last = ""
    b = full.get(BENCH) or {}
    sn = b.get("snaps") or []
    if sn:
        last = sn[-1].get("date", "")
    return "%d:%d:%d:%s" % (mtime, size, n, last)


# ---------- 主模拟 ----------
def run_sim(mode, full, dates, bench, picks, stock_idx, picks_flat, sorted_dates=None, dd=None, rules=None):
    """mode: 'A'=技术卖出无闸 / 'B'=技术卖出+大盘与个股强度闸。

    dd=(阈值, 缩放) 总仓位回撤闸：净值自峰值回撤 ≥ 阈值时，新开仓资金 × 缩放
    （缩放 0 = 该状态下一律不开新仓）。dd=None 表示不启用（与旧结果一致）。
    rules 显式覆盖规则集（网格脚本用）；None 则按 mode 取 rules_of(mode)。
    """
    rules = rules if rules is not None else rules_of(mode)
    sorted_dates = sorted_dates or {}
    date_set = set(dates)
    cash = 1.0
    positions = {}   # code -> {cost, shares, buy_date, buy_i(dates idx), hold_days, stock_snaps}
    pending_buys = []
    pending_sells = {}
    trades = []
    nav_curve = []
    _exp_sum, _exp_n = 0.0, 0
    bench_idx = {d: i for i, d in enumerate(dates)}
    # 2026-11-30 修**大盘对齐 bug**：原实现用 `bench[:ti+1]` 取"当日"，但 bench 含
    # 1990 年起的全部历史、dates 已按 --start 截断 → ti 索引错位约 17 年，
    # 「大盘急跌保护」实际看的是十几年前那天的涨跌。改为**按日期**取收盘价。
    _bmap = {}
    for _s in bench:
        try:
            _bmap[_s["date"]] = float(_s["close"])
        except (KeyError, TypeError, ValueError):
            continue
    bc_all = []
    for _d in dates:
        if _d in _bmap:
            bc_all.append(_bmap[_d])
        else:
            bc_all.append(bc_all[-1] if bc_all else 0.0)

    def open_of(code, d):
        sn = full[code]["snaps"]
        j = stock_idx[code].get(d)
        if j is None or j == 0:
            return None
        o = float(sn[j].get("open") or 0)
        return o if o > 0 else None

    def last_idx_at(code, d):
        """该票在 d 之前最后一个有数据的下标（停牌估值用）。"""
        ds = sorted_dates.get(code) or []
        import bisect
        k = bisect.bisect_right(ds, d) - 1
        return k if k >= 0 else None

    for ti, t in enumerate(dates):
        # 1) 次开卖出
        for code in list(pending_sells):
            if code not in positions:
                pending_sells.pop(code)
                continue
            o = open_of(code, t)
            if o:
                p = positions[code]
                reason, frac = pending_sells[code]
                frac = 1.0 if frac is None else max(0.0, min(1.0, frac))
                # 2026-11-30 修 bug①「成本重复扣」：
                #   原实现买入时 shares 已扣 COST（lot*(1-COST)/o），卖出时 cash += gross
                #   **没扣**卖出成本，但 ret 里又扣了 2*COST → cash 口径少扣 0.2%/笔、
                #   ret 口径多扣 0.2%/笔，**净值比逐笔收益乐观 0.2%/笔**（两套口径打架）。
                #   修正：卖出侧也扣一次成本（与买入侧对称，单边各 0.2%），
                #   ret 改为只扣 2*COST（买卖各一次，与 cash 口径完全一致）。
                sold = p["shares"] * frac
                cash += sold * o * (1 - COST / 100)
                ret = (o / p["cost"] - 1) * 100 - 2 * COST
                trades.append({"code": code, "name": p.get("name", ""), "buy": p["buy_date"],
                               "sell": t, "ret": round(ret, 3), "hold": p["hold_days"],
                               "reason": reason, "mode": mode, "frac": round(frac, 2)})
                p["shares"] -= sold
                if frac >= 0.999 or p["shares"] <= 1e-9:
                    positions.pop(code)
                else:
                    p["reduced"] = True   # 减半后进入"下一次再触发就清"的状态
        pending_sells = {}
        # 2) 次开买入（本轮剩余现金均分；单票上限 20% 总资产，避免单票全仓放大回撤）
        if pending_buys and ti == pending_buys[0][0]:
            _, buy_list = pending_buys.pop(0)
            buy_list = [c for c in buy_list if c in full and c not in positions]
            if buy_list and cash > 0.02:
                # 2026-11-30 修 bug②「仓位失控」：
                #   原实现 nav_est 用**买入成本**给持仓估值 → 持仓浮亏时 nav_est 虚高
                #   （浮亏 20% 时高估 11%），单票上限 20%×虚高 nav = 实际超配；
                #   且 cash 快见底时仍按含持仓的 nav_est 继续买 → 隐性杠杆放大。
                #   修正：持仓按**当前收盘价**估值（mark-to-market），与净值曲线同口径。
                mv = cash
                for code2, p2 in positions.items():
                    j2 = stock_idx.get(code2, {}).get(t)
                    if j2 is None:
                        j2 = last_idx_at(code2, t)
                    if j2 is not None:
                        mv += p2["shares"] * float(full[code2]["snaps"][j2]["close"])
                nav_est = mv
                lot = min(cash / len(buy_list), nav_est * POSITION_PCT)
                if dd:
                    # 总仓位回撤闸：用上一交易日净值算回撤（当日净值曲线尚未 append）
                    cur = nav_curve[-1] if nav_curve else 1.0
                    peak = max([cur] + nav_curve)
                    if peak > 0 and (peak - cur) / peak >= dd[0]:
                        lot *= dd[1]
                        if lot <= 0:
                            buy_list = []
                for code in buy_list:
                    o = open_of(code, t)
                    if not o:
                        continue
                    cash -= lot
                    positions[code] = {
                        "cost": o, "shares": lot * (1 - COST / 100) / o,
                        "buy_date": t, "hold_days": 0,
                        "name": next((p["name"] for p in picks_flat if p["code"] == code), ""),
                    }
        # 3) 收盘：mark + 卖出信号
        # 2026-11-30 提速：原先每天调用 state3(bs)（对全历史重算指标，O(n²)），
        # 而卖出规则实际只用 bench 的 chg1 → 改成预计算收盘价数组直接取，单次回测从
        # 数分钟降到数秒，语义完全不变。
        bench_today = None
        if ti >= 0:
            bench_today = {"chg1": (bc_all[ti] / bc_all[ti - 1] - 1) if ti >= 1 and bc_all[ti - 1] else 0.0}
        for code in list(positions):
            p = positions[code]
            j = stock_idx[code].get(t)
            if j is None:
                continue
            p["hold_days"] += 1
            sn = full[code]["snaps"]
            if mode == "A_half":
                rs = sell_reason(sn, j, p["hold_days"], bench_today, p["cost"], "A", rules)
                if rs:
                    pending_sells[code] = (rs, 1.0 if p.get("reduced") else 0.5)
            elif mode in P_MODES:
                v = p_decide(sn, j, p["hold_days"], bench_today, p["cost"], rules,
                             p.get("reduced", False))
                if v:
                    pending_sells[code] = v
            else:
                reason = sell_reason(sn, j, p["hold_days"], bench_today, p["cost"], mode, rules)
                if reason:
                    pending_sells[code] = (reason, 1.0)
        # 4) 锚点：收盘后扫描（picks 缓存），闸过滤 → 次日开盘买
        if t in picks:
            cand = picks[t]
            if mode in ("B", "C"):
                if ti >= 20 and bc_all[ti - 20]:
                    b_chg5 = bc_all[ti] / bc_all[ti - 5] - 1 if bc_all[ti - 5] else 0.0
                    b_chg20 = bc_all[ti] / bc_all[ti - 20] - 1
                    ma20 = sum(bc_all[ti - 19:ti + 1]) / 20
                    weak = (b_chg5 <= -0.04) or (b_chg20 <= -0.05 and bc_all[ti] < ma20)
                    if weak:
                        if mode == "C":
                            # 用户口径直接实现：大盘弱 → 本轮完全不开仓
                            cand = []
                        else:
                            # B 组：大盘弱时只留个股逆势强（跑赢大盘）的票
                            kept = []
                            for p in cand:
                                j = stock_idx.get(p["code"], {}).get(t)
                                if j is None or j < 21:
                                    continue
                                sn = full[p["code"]]["snaps"]
                                c20 = float(sn[j]["close"]) / float(sn[j - 20]["close"]) - 1
                                if c20 >= b_chg20:
                                    kept.append(p)
                            cand = kept
            if cand and cash > 0.02:
                pending_buys.append((ti + 1, [p["code"] for p in cand[:5]]))
        # 5) 净值曲线（停牌票用最后可用收盘价估值）
        mv = cash
        for code, p in positions.items():
            j = stock_idx[code].get(t)
            if j is None:
                j = last_idx_at(code, t)
            if j is not None:
                mv += p["shares"] * float(full[code]["snaps"][j]["close"])
        nav_curve.append(round(mv, 4))
        _exp_sum += (mv - cash) / mv if mv > 0 else 0.0
        _exp_n += 1

    # 剩余持仓按最后收盘强平计
    for code, p in positions.items():
        sn = full[code]["snaps"]
        c = float(sn[-1]["close"])
        ret = (c / p["cost"] - 1) * 100 - 2 * COST
        trades.append({"code": code, "name": p.get("name", ""), "buy": p["buy_date"],
                       "sell": dates[-1], "ret": round(ret, 3), "hold": p["hold_days"],
                       "reason": "期末强平", "mode": mode})
    mdd = 0.0
    peak = 0.0
    for x in nav_curve:
        peak = max(peak, x)
        mdd = max(mdd, (peak - x) / peak)
    exposure = (_exp_sum / _exp_n) if _exp_n else 0.0
    return trades, nav_curve, mdd, exposure


def stats_of(rets):
    if not rets:
        return {"n": 0}
    wins = [x for x in rets if x > 0]
    loss = [x for x in rets if x <= 0]
    pf = (sum(wins) / abs(sum(loss))) if loss and sum(loss) != 0 else None
    return {"n": len(rets), "win": round(len(wins) / len(rets), 4),
            "avg": round(statistics.mean(rets), 4), "med": round(statistics.median(rets), 4),
            "pf": round(pf, 3) if pf is not None else None}


def load_all(start="2008-01-01", quiet=False):
    """加载 + 清洗 + 指数日序列 + 锚点选票缓存（回测与网格脚本共用同一入口）。"""
    t0 = time.time()
    raw = K.load_store()
    full = {}
    for k, v in raw.items():
        if isinstance(v, dict) and k[:2] in ("sh", "sz"):
            # sanitize(压极端脏根) + clean(剔复权口径脏段)，否则会出现 ±6800% 假收益
            snaps = KC.clean_snaps(K.sanitize_snaps(v.get("snaps", [])))
            if snaps:
                full[k] = dict(v, snaps=snaps)
    del raw
    bench = full.get(BENCH, {}).get("snaps", [])
    dates = [s["date"] for s in bench if s["date"] >= start]
    stock_idx = {k: {s["date"]: i for i, s in enumerate(v["snaps"])} for k, v in full.items()}
    sorted_dates = {k: [s["date"] for s in v["snaps"]] for k, v in full.items()}
    # 锚点 = 每月最后交易日（用日历）
    groups = {}
    for d in dates:
        groups.setdefault(d[:7], []).append(d)
    ans = [v[-1] for v in groups.values()]
    if not quiet:
        print("数据 %.1fs | 锚点 %d" % (time.time() - t0, len(ans)))
    picks = build_picks_cache(full, ans)
    return {"full": full, "bench": bench, "dates": dates, "stock_idx": stock_idx,
            "sorted_dates": sorted_dates, "ans": ans, "picks": picks,
            "picks_flat": [p for v in picks.values() for p in v]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2008-01-01")
    a = ap.parse_args()
    t0 = time.time()
    D_ = load_all(a.start)
    full, bench, dates = D_["full"], D_["bench"], D_["dates"]
    ans, picks = D_["ans"], D_["picks"]
    stock_idx = D_["stock_idx"]
    sorted_dates = D_["sorted_dates"]
    picks_flat = D_["picks_flat"]

    results = {}
    all_trades = []
    picks_flat = [p for v in picks.values() for p in v]
    for mode in ["A", "B", "C", "H", "D", "E"]:
        tr, curve, mdd, _exp = run_sim(mode, full, dates, bench, picks, stock_idx, picks_flat, sorted_dates)
        all_trades.extend(tr)
        rets = [x["ret"] for x in tr]
        st = stats_of(rets)
        st["nav_final"] = curve[-1] if curve else 1.0
        st["mdd"] = round(mdd, 4)
        st["exposure"] = round(_exp, 4)
        st["n_anchors_hit"] = len(set(x["buy"] for x in tr))
        by_reason = {}
        for x in tr:
            by_reason.setdefault(x["reason"], []).append(x["ret"])
        st["by_reason"] = {k: stats_of(v) for k, v in by_reason.items()}
        by_year = {}
        for x in tr:
            by_year.setdefault(x["buy"][:4], []).append(x["ret"])
        st["by_year"] = {y: stats_of(v) for y, v in sorted(by_year.items())}
        results[mode] = st
        print("[%s] n=%d 胜%.1f%% 均%+.2f%% PF=%s 净值%.2f MDD%.1f%%" % (
            mode, st["n"], st.get("win", 0) * 100, st.get("avg", 0), st.get("pf"),
            st["nav_final"], st["mdd"] * 100))
    with io.open(OUTL, "w", encoding="utf-8") as f:
        for r in all_trades:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    out = {
        "name": "WBO短线事件驱动回测（每日盯盘卖出+大盘/个股强度闸）",
        "cmd": "python smalltools/bt/wbo_managed_bt.py --start %s" % a.start,
        "meta": {"start": a.start, "n_anchors": len(ans), "cost_side_pct": COST,
                 "max_hold": MAX_HOLD, "position_pct": POSITION_PCT,
                 "sell_rules": ["波峰+BB/OBV峰拐", "KDJ高位回落(J>90回落+K<D)", "RSI超买回落(>80跌5)",
                                "放量大跌(-5%+量1.8x)", "止损-8%", "大盘急跌-3%事件", "兜底30日"],
                 "gate_B": "仅大盘弱(chg5<=-4或chg20<=-5且<MA20)时要求个股chg20跑赢大盘；正常市况不设个股闸",
                 "elapsed_s": round(time.time() - t0, 1)},
        "results": results,
    }
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("→", OUT, OUTL)


if __name__ == "__main__":
    main()
