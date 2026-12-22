# -*- coding: utf-8 -*-
"""📡 雷达 TOP10 —— 多路聚合打分（2026-11-05）

对齐 APK「策略 → 📡 雷达」页（`AmbushFragment`，`buildTop5View()` 读 `filesDir/ambush_top5.json`）：
把已经落盘的几路结果 —— **抄底 / ETF 持仓低位 / 高息 / ETF 低吸** —— 去重合并、统一打分、取前 5，
输出 `data/picks/ambush_top5.json`。PC GUI「📡 雷达」页读它展示；守护经 COS 下发到手机
`filesDir/ambush_top5.json` 后，APK 雷达页自动显示（APK 只展示不自算，保证两端同口径）。

⚠ 本模块是**纯展示层排序**：不参与、也不改动任何选股链路（四相 / 三态 DAG 完全不受影响），
   只把已有候选按可解释规则加权重排，权重写在 `score_of()` 里，改权重不影响选股结果。

⚠ 技术指标（6 信号 × 20 分）是「单票打分」工具（APK 指标页 / PC「📈 K线趋势」），
   不做全池扫描，因此不并入本排行 —— 雷达页仍保留跳转入口。

用法:
    python smalltools/screen/ambush_rank.py              # 打印前 5
    python smalltools/screen/ambush_rank.py --save       # 落盘 data/picks/ambush_top5.json
    python smalltools/screen/ambush_rank.py --save --top 8
"""
from __future__ import annotations

import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

ROOT = os.path.dirname(HERE)
try:
    from util import bootstrap as _bootstrap
    ROOT = _bootstrap.repo_root()
except Exception:  # noqa: BLE001
    pass
DATA = os.path.join(ROOT, "data")
OUT = os.path.join(DATA, "picks", "ambush_top5.json")


def _read(name):
    p = os.path.join(DATA, name)
    if not os.path.isfile(p):
        return None
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return None


def _f(v, d=0.0):
    try:
        return float(v)
    except Exception:  # noqa: BLE001
        return d


def _bare(code):
    c = str(code or "")
    return c[-6:] if len(c) > 6 else c


def _store_maps():
    """从 kline_store 一次性取「现价」与「趋势加分」（有 pickle 缓存，秒级；只读一次避免重复解析）。

    返回 (prices, trends)：prices[bare] = 最新收盘；trends[bare] = (bonus, label)。
    """
    prices, trends = {}, {}
    try:
        sys.path.insert(0, HERE)
        from kline import kline_store as _kline_store # type: ignore

        store = _kline_store.load_store() or {}
        for k, v in store.items():
            # ⚠ 2026-11-05 修：kline_store 的 K 线键是 **snaps**（不是 rows/bars）。
            # 原来只认 rows/bars → 这里永远取不到数据，ETF持仓那一路的「现价兜底」一直是空的。
            rows = (v or {}).get("snaps") or (v or {}).get("rows") or (v or {}).get("bars") or []
            if not rows:
                continue
            bare = _bare(k)
            try:
                prices[bare] = float(rows[-1].get("close"))
            except Exception:  # noqa: BLE001
                pass
            t = _trend_of(rows)
            if t[0] > 0:
                trends[bare] = t
    except Exception:  # noqa: BLE001
        return {}, {}
    return prices, trends


def _price_map():
    """兼容旧调用：只要现价。"""
    return _store_maps()[0]


def _ma(xs, n):
    return sum(xs[-n:]) / n if len(xs) >= n else None


def _trend_of(bars):
    """#5 雷达加分（2026-11-05）：均线多头 / 趋势向上 → (bonus, label)。

    **只加分不扣分**，且只作用于雷达排序（展示层），不参与任何选股 DAG。
    阈值刻意保守：均线没走顺就是 0 分，避免把刚破位的票排上来。
    """
    try:
        closes = [float(b.get("close")) for b in bars if b.get("close") is not None]
    except Exception:  # noqa: BLE001
        return 0.0, ""
    if len(closes) < 65:
        return 0.0, ""
    ma5, ma10 = _ma(closes, 5), _ma(closes, 10)
    ma20, ma60 = _ma(closes, 20), _ma(closes, 60)
    if None in (ma5, ma10, ma20, ma60):
        return 0.0, ""
    prev20 = _ma(closes[:-5], 20)          # 5 日前的 MA20，用来判断斜率方向
    up20 = (prev20 is not None) and (ma20 > prev20)
    c = closes[-1]
    if ma5 > ma10 > ma20 > ma60 and up20:
        return 12.0, "趋势多头"
    if ma5 > ma20 and up20:
        return 8.0, "均线向上"
    if c > ma20 and up20:
        return 5.0, "站上MA20"
    return 0.0, ""


def collect():
    """四路候选 → {code: row}；row 里带 hits[(来源, 依据, 加分)]。"""
    pool = {}

    def add(code, name, source, reason, bonus, price=None):
        k = _bare(code)
        if not k:
            return
        r = pool.setdefault(k, {
            "code": str(code or k), "name": name or "", "price": None,
            "hits": [], "sources": [],
        })
        if name and not r["name"]:
            r["name"] = name
        if price:
            r["price"] = _f(price)
        if source not in r["sources"]:
            r["sources"].append(source)
        r["hits"].append((source, reason, bonus))

    # ① 抄底（dip_rebound_pick.json，跌透反弹候选）
    j = _read("dip_rebound_pick.json") or {}
    for r in (j.get("rows") or []):
        chg20, streak, rsi6 = _f(r.get("chg20")), _f(r.get("streak")), _f(r.get("rsi6"))
        bonus, why = 10.0, "5日%.1f%% 20日%.1f%%" % (_f(r.get("chg5")), chg20)
        if chg20 <= -25:
            bonus += 18
        elif chg20 <= -15:
            bonus += 12
        if streak >= 5:
            bonus += 5
            why += " 连跌%d" % int(streak)
        if 0 < rsi6 <= 10:
            bonus += 5
            why += " RSI6=%.0f" % rsi6
        add(r.get("code"), r.get("name"), "抄底", why, bonus, r.get("price") or r.get("close"))

    # ② ETF 持仓低位（etf_holdings.json → stocks[code] = {name,pos60,n,sum_ratio}）
    j = _read("etf_holdings.json") or {}
    for code, v in (j.get("stocks") or {}).items():
        pos60 = _f(v.get("pos60"))
        if pos60 > -25:
            continue
        n = int(_f(v.get("n")))
        bonus, why = (20.0 if pos60 <= -35 else 14.0), "距60高%.1f%%" % pos60
        if n >= 2:
            bonus += 6
            why += " %d只ETF共持" % n
        add(code, v.get("name"), "ETF持仓", why, bonus)

    # ③ 高息（dividend_watch.json，S/A 或入场区）
    j = _read("dividend_watch.json") or {}
    for r in (j.get("rows") or []):
        g, st = str(r.get("grade") or ""), str(r.get("state") or "")
        if g not in ("S", "A") and "入场" not in st:
            continue
        dy = _f(r.get("div_yield"))
        bonus = {"S": 25.0, "A": 18.0}.get(g, 10.0)
        why = "股息%.2f%% %s" % (dy, st or g)
        if dy >= 5:
            bonus += 5
        add(r.get("code"), r.get("name"), "高息", why, bonus, r.get("price"))

    # ④ ETF 低吸（etf_live_picks.json，缺失则跳过）
    j = _read("etf_live_picks.json") or {}
    for r in (j.get("signal_today") or []):
        add(r.get("code"), r.get("name"), "ETF低吸",
            "回撤60日%.1f%% RSI6=%.1f" % (_f(r.get("dd60")), _f(r.get("rsi6"))), 22.0,
            r.get("close"))
    for r in (j.get("approach") or [])[:15]:
        add(r.get("code"), r.get("name"), "ETF低吸",
            "接近低吸区 回撤%.1f%%" % _f(r.get("dd60")), 10.0, r.get("close"))

    return pool


_SN_CACHE = {}


def _snaps_of(code):
    """按需加载全池日线（一次），供 REG/首板质量等逐票判定复用。"""
    global _SN_CACHE
    if not _SN_CACHE:
        try:
            from kline import kline_store as _K
            st = _K.load_store_sanitized()[0] if hasattr(_K, "load_store_sanitized") else _K.load_store()
            _SN_CACHE = {c: (v.get("snaps") or []) for c, v in st.items()}
        except Exception:  # noqa: BLE001
            _SN_CACHE = {}
    return _SN_CACHE.get(code) or []



def atr_exit(snaps, mult_tp=3.0, mult_sl=1.5, n=14):
    """ATR 归一化止盈/止损（2026-12-05，回测结论：3×ATR 止盈 / 1.5×ATR 止损 优于固定百分比）。

    返回 (tp_price, sl_price, atr_pct)；数据不足返回 (None, None, None)。
    """
    if len(snaps) < n + 2:
        return None, None, None
    trs = []
    for k in range(len(snaps) - n, len(snaps)):
        h = float(snaps[k].get('high') or 0)
        l = float(snaps[k].get('low') or 0)
        pc = float(snaps[k - 1].get('close') or 0)
        if h <= 0 or l <= 0 or pc <= 0:
            return None, None, None
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    atr = sum(trs) / len(trs)
    c = float(snaps[-1].get('close') or 0)
    if c <= 0:
        return None, None, None
    return round(c + mult_tp * atr, 2), round(max(0.01, c - mult_sl * atr), 2), round(atr / c * 100, 2)

def score_of(row):
    """打分（可解释，改这里就是改权重，不影响任何选股链）。

    #5（2026-11-05）：新增**趋势加分** `row["trend_bonus"]`（均线多头 12 / 均线向上 8 / 站上MA20 5），
    只加分不扣分；仍然只影响雷达排序，不进选股 DAG。
    """
    score = (50.0 + sum(h[2] for h in row["hits"]) + _f(row.get("trend_bonus"))
             + _f(row.get("limit_delta")) + _f(row.get("event_bonus")))
    extra = len(row["sources"]) - 1           # 多路共振
    if extra > 0:
        score += 8.0 * extra
    return min(score, 99.0)


def rank(top=10):
    pool = collect()
    prices, trends = _store_maps()
    rows = []
    for k, r in pool.items():
        price = prices.get(k) or r["price"]  # 2026-12-09：K线最新收盘优先，旧源价只兜底
        t_bonus, t_label = trends.get(k, (0.0, ""))
        r["trend_bonus"] = t_bonus
        # 2026-12-04：REG 监管距离闸（v3.0）：REG2 禁止新开、REG1 只减不加
        try:
            from leader import reg_gate as _rg
            _reg, _ri = _rg.reg_of(_snaps_of(r["code"]), r["code"])
            r["reg"] = _reg
            r["reg_label"] = _rg.label_of(_reg)
        except Exception:  # noqa: BLE001
            r["reg"] = 0
            r["reg_label"] = ""
        # 2026-12-04：首板质量分（plain +3 / 上行 -1.5 / 缓升 -2.5 / 良性震荡 +2）
        try:
            from first_limit import limit_quality as _lq
            r["limit_delta"] = _lq.score_of(_snaps_of(r["code"]), r["code"]).get("delta", 0.0)
            # 2026-12-05 A方案事件仓：低位(r20 后30%) + plain首板 + 良性震荡 = 三重过滤
            _ev = 0.0
            try:
                if r["limit_delta"] >= 5.0:   # plain(+3) + 良性震荡(+2)
                    _px = prices.get(r["code"]) or r.get("price") or 0
                    _sn = _snaps_of(r["code"])
                    if _sn and _px > 0:
                        _c = [float(x.get("close") or 0) for x in _sn]
                        _i = len(_c) - 1
                        _r20 = _c[_i] / _c[_i-20] - 1.0 if _i >= 20 and _c[_i-20] > 0 else 1.0
                        if _r20 <= -0.20:
                            _ev = 10.0
            except Exception:  # noqa: BLE001
                _ev = 0.0
            r["event_bonus"] = _ev
        except Exception:  # noqa: BLE001
            r["limit_delta"] = 0.0
        reason = " · ".join("%s(%s)" % (src, why) for src, why, _b in r["hits"])
        if t_label:
            reason += " · 趋势+%d(%s)" % (int(t_bonus), t_label)
            _atp, _asl, _aap = atr_exit(_snaps_of(r["code"]))
            if _atp and _asl:
                reason += " ｜ATR止盈 %.2f / 止损 %.2f" % (_atp, _asl)
        _atp, _asl, _aap = atr_exit(_snaps_of(r["code"]))
        if _atp and _asl and "ATR止盈" not in reason:
            reason += " ｜ATR止盈 %.2f / 止损 %.2f" % (_atp, _asl)
        rows.append({
            "code": r["code"] if len(r["code"]) > 6 else k,
            "name": r["name"] or k,
            "score": round(score_of(r), 1),
            "price": round(price, 2) if price else 0.0,
            "zone": ("%.2f~%.2f" % (price * 0.98, price * 1.02)) if price else "—",
            "reason": reason,
            "sources": r["sources"],
            "trend_bonus": t_bonus,
            "trend_label": t_label,
        })
    # §37 A 软标注：把连板高度/提示随 TOP10 一起下发，APK 雷达页直接展示。
    # 只加字段，不参与 score_of / 排序，纯展示层。
    try:
        from first_limit.limit_streak_hint import hints_for, streak_of, norm_code
        _hm = hints_for([x["code"] for x in rows])
        for _r in rows:
            _n, _i, _s = streak_of(norm_code(_r["code"]))
            _r["limit_n"] = _n
            _r["limit_hint"] = _hm.get(_r["code"], "")
    except Exception:  # noqa: BLE001
        for _r in rows:
            _r.setdefault("limit_n", 0)
            _r.setdefault("limit_hint", "")
    rows.sort(key=lambda x: (-x["score"], len(x["sources"]) * -1, x["code"]))
    return rows[:max(1, int(top))]


def _inputs_meta():
    """各路输入文件的最后修改时间 —— 回答「点重算真的重算了吗」：
    排序每次都会重算，但输入若是几天前的文件，结果当然一样。把时间摊开给用户看。"""
    out = {}
    for n in ("dip_rebound_pick.json",
              "etf_holdings.json", "dividend_watch.json", "etf_live_picks.json"):
        p = os.path.join(DATA, n)
        out[n] = (time.strftime("%m-%d %H:%M", time.localtime(os.path.getmtime(p)))
                  if os.path.isfile(p) else "")
    return out


def build(top=10):
    items = rank(top)
    return {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "note": "四路聚合（抄底/ETF持仓/高息/ETF低吸）+ 趋势加分 展示层排序；技术指标为单票工具不参与",
        "inputs": _inputs_meta(),
        "total": len(items),
        "items": items,
    }


UPLOAD_KEY = "stockanalysis/quant/ambush_top5.json"

# ── 雷达 TOP10 历史 + 入榜后走势（2026-11-09 用户需求 #2）──────────────
# 统计页要「雷达 TOP10 5 个交易日内的走势」：每天收盘后记一条 TOP10 快照（同日覆盖），
# 再对当前 TOP10 逐票给出 首次入榜日/入榜价/现价/入榜后 D+1~D+5 收盘。
HIST = os.path.join(DATA, "radar_top10_hist.jsonl")



def radar_eff(horizons=(1, 2, 3, 5)):
    """雷达 TOP10 历史快照的「信号效益」（2026-12-05）。

    用户口径：短线只看 D+1~D+5，**期间最高价触及 良好(+2%)/优秀(+5%) 就能卖出**，
    所以同时给「最高价达标率」与「收盘收益」两套口径。

    返回 {h: {n, high_win%, high_avg%, good%, best%, close_win%, close_avg%, pl}}
    """
    from kline import kline_store as K
    p = HIST
    if not os.path.isfile(p):
        return {}
    recs = []
    with open(p, encoding='utf-8') as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            try:
                recs.append(json.loads(ln))
            except Exception:  # noqa: BLE001
                continue
    # 2026-12-13 性能修：原来为算这几十笔历史信号，无条件整库 `load_store()`
    # （395MB，雷达页首次打开实测 14.7s）。改为只按 HIST 里出现过的代码分片读（约 0.2s）。
    _codes = set()
    for r in recs:
        for it in (r.get('items') or []):
            c = str(it.get('code') or '').strip()
            if c:
                _codes.add(c if len(c) > 6 else _bare(c))
    try:
        store = (K.load_store_for(sorted(_codes)) or {}) if hasattr(K, 'load_store_for') \
            else (K.load_store_sanitized()[0] if hasattr(K, 'load_store_sanitized') else K.load_store())
    except Exception:  # noqa: BLE001
        store = {}
    out = {}
    for h in horizons:
        hi, cl = [], []
        for r in recs:
            d0 = str(r.get('date') or '')[:10]
            for it in (r.get('items') or []):
                code = it.get('code') or ''
                sn = ((store.get(code) or {}).get('snaps') or (store.get('sh' + _bare(code)) or {}).get('snaps')
                      or (store.get('sz' + _bare(code)) or {}).get('snaps') or [])
                idx = next((i for i, x in enumerate(sn) if str(x.get('date'))[:10] == d0), None)
                if idx is None or idx + h >= len(sn):
                    continue
                base = float(sn[idx].get('close') or 0)
                if base <= 0:
                    continue
                win = sn[idx + 1: idx + 1 + h]
                highs = [float(x.get('high') or 0) or float(x.get('close') or 0) for x in win]
                clos = [float(x.get('close') or 0) for x in win]
                if not highs:
                    continue
                hi.append(max(highs) / base - 1.0)
                cl.append(clos[-1] / base - 1.0)
        if not hi:
            out[str(h)] = {'n': 0}
            continue
        gw = [x for x in cl if x > 0]
        gl = [-x for x in cl if x <= 0]
        out[str(h)] = {
            'n': len(hi),
            'high_win%': round(sum(1 for x in hi if x > 0) / len(hi) * 100, 1),
            'high_avg%': round(sum(hi) / len(hi) * 100, 2),
            'good%': round(sum(1 for x in hi if x >= 0.02) / len(hi) * 100, 1),
            'best%': round(sum(1 for x in hi if x >= 0.05) / len(hi) * 100, 1),
            'close_win%': round(sum(1 for x in cl if x > 0) / len(cl) * 100, 1),
            'close_avg%': round(sum(cl) / len(cl) * 100, 2),
            'pl': round((sum(gw) / len(gw)) / (sum(gl) / len(gl)), 2) if gw and gl else None,
        }
    return out

def record_history(items=None, log=print):
    """每日一条雷达 TOP10 快照（同日覆盖写）。失败只返回 False，不打断调用方。"""
    if items is None:
        try:
            items = rank(10)
        except Exception:                      # noqa: BLE001
            return False
    if not items:
        return False
    today = time.strftime("%Y-%m-%d")
    recs = []
    try:
        if os.path.isfile(HIST):
            with open(HIST, encoding="utf-8") as f:
                for ln in f:
                    ln = ln.strip()
                    if not ln:
                        continue
                    try:
                        o = json.loads(ln)
                    except ValueError:
                        continue
                    if str(o.get("date")) != today:
                        recs.append(o)
    except OSError:
        pass
    recs.append({
        "date": today, "ts": time.strftime("%H:%M:%S"),
        "items": [{"code": r["code"], "name": r.get("name", ""),
                   "price": r.get("price"), "score": r.get("score")} for r in items],
    })
    try:
        with open(HIST, "w", encoding="utf-8") as f:
            for o in recs:
                f.write(json.dumps(o, ensure_ascii=False) + "\n")
        log("  雷达 TOP10 已记录快照（第 %d 天）" % len(recs))
        return True
    except OSError as e:
        log("  雷达快照写入失败: %r" % e)
        return False


def track_stats(items=None):
    """当前 TOP10 逐票：首次入榜日 + 入榜价 + 现价 + 入榜后 D+1~D+5 收盘（kline_store）。

    快照历史不足的票 listed_date 为空（今天刚上榜，没有「入榜后」走势可言）。
    """
    if items is None:
        try:
            items = rank(10)
        except Exception:                      # noqa: BLE001
            return []
    hist = []
    try:
        if os.path.isfile(HIST):
            with open(HIST, encoding="utf-8") as f:
                for ln in f:
                    ln = ln.strip()
                    if ln:
                        try:
                            hist.append(json.loads(ln))
                        except ValueError:
                            pass
    except OSError:
        pass
    first_seen = {}
    for o in hist:                             # 文件按时间升序追加 → 首次出现即最早入榜
        for it in (o.get("items") or []):
            k = _bare(it.get("code"))
            if k and k not in first_seen:
                first_seen[k] = (str(o.get("date") or ""), _f(it.get("price")) or None)
    # 2026-12-19 性能修：只为当前 TOP10 这几只票补 D+1~D+5 走势，
    # 原 `load_store()` 整库 395MB（exe 抄底页首次打开实测 +842MB、重开再涨 +400MB）。
    # 与 radar_eff 同款按票分片读（毫秒级/几 MB）；分片缺失不回退全量，缺票按空 snaps 处理。
    _codes = set()
    for r in items:
        c = str(r.get("code") or "").strip()
        if c:
            _codes.add(c)
    store = {}
    try:
        from kline import kline_store as _KS
        if hasattr(_KS, "load_store_for"):
            store = _KS.load_store_for(sorted(_codes)) or {}
        else:
            store = _KS.load_store() or {}
    except Exception:                          # noqa: BLE001
        store = {}
    out = []
    for r in items:
        k = _bare(r["code"])
        snaps = ((store.get(r["code"]) or {}).get("snaps")
                 or (store.get("sh" + k) or {}).get("snaps")
                 or (store.get("sz" + k) or {}).get("snaps")
                 or (store.get("bj" + k) or {}).get("snaps") or [])
        dates = [str(s.get("date") or "") for s in snaps]
        closes = [_f(s.get("close")) for s in snaps]
        listed, entry = first_seen.get(k, ("", None))
        fwd = None
        if listed and snaps:
            idx = next((i for i, d in enumerate(dates) if d >= listed), None)
            if idx is not None:
                after = closes[idx + 1: idx + 6]
                highs = [_f(s.get("high")) for s in snaps[idx + 1: idx + 6]]
                base = entry or closes[idx]
                if after and base:
                    fwd = {"dates": dates[idx + 1: idx + 6], "closes": after,
                           "highs": highs,
                           "maxhi%": round((max([x for x in highs if x] or [0]) / base - 1) * 100, 2)
                                     if any(highs) else None,
                           "chg%": round((after[-1] / base - 1) * 100, 2)}
        now = (closes[-1] if closes else 0) or r.get("price")  # 2026-12-09：最新K线收盘优先
        total = round((now / entry - 1) * 100, 2) if (now and entry) else None
        out.append({"code": r["code"], "name": r.get("name", ""), "score": r.get("score"),
                    "listed_date": listed, "entry": entry, "now": now,
                    "total_chg%": total, "fwd": fwd})
    return out


def upload(log=print):
    """把 data/picks/ambush_top5.json PUT 到 COS，供手机「📡 远程 → 下载 → 雷达TOP10」拉取。

    与 `_dividend_watch.upload()` 同套路：先用 configured() 判，避免 require_config()
    的 sys.exit(2) 把调用方（守护/GUI）打死。
    """
    log = log or (lambda s: None)
    if not os.path.exists(OUT):
        log("  雷达名单不存在（先 --save）")
        return False
    try:
        from cloud.cos_utils import load_cloud_config, request, configured
    except Exception as e:  # noqa: BLE001
        log("  cos_utils 不可用: %s" % e)
        return False
    cfg = load_cloud_config()
    if not configured(cfg):
        log("  云端未配置（跳过上传，本地文件已保留）")
        return False
    try:
        body = open(OUT, "rb").read()
        key = (cfg.get("ambush_top5_key") or UPLOAD_KEY).lstrip("/")
        status, _, resp = request(
            cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
            "put", "/" + key,
            http_headers={"content-type": "application/json"}, body=body)
    except Exception as e:  # noqa: BLE001
        log("  上传异常: %s %s" % (type(e).__name__, e))
        return False
    if status == 200:
        log("  雷达名单已上传 ✓ %s/%s (%d KB)" % (cfg["bucket"], key, len(body) // 1024))
        return True
    log("  上传失败 HTTP %s: %s" % (status, resp.decode("utf-8", "replace")[:300]))
    return False


def main(argv=None):
    argv = list(argv if argv is not None else sys.argv[1:])
    top = 10
    if "--top" in argv:
        try:
            top = int(argv[argv.index("--top") + 1])
        except Exception:  # noqa: BLE001
            top = 10
    data = build(top)
    if "--save" in argv or "--upload" in argv:
        os.makedirs(DATA, exist_ok=True)
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        print("已写入 %s（%d 条）" % (OUT, data["total"]))
        record_history(data["items"])   # 2026-11-09：每日 TOP10 快照（同日覆盖）
    if "--stats" in argv:
        import json as _j
        print(_j.dumps(radar_eff(), ensure_ascii=False, indent=1))
    if "--upload" in argv:
        print("上传%s" % ("成功" if upload() else "跳过/失败"))
    for i, r in enumerate(data["items"], 1):
        print("%d. %-6s %-8s 分%.0f 现价%.2f 买区%s | %s"
              % (i, r["code"], r["name"], r["score"], r["price"], r["zone"], r["reason"]))
    if not data["items"]:
        print("（无可聚合候选：先跑抄底/ETF持仓/高息任一脚本）")
    return data


if __name__ == "__main__":
    main()
