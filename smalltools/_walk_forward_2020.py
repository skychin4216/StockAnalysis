# -*- coding: utf-8 -*-
"""2020 起点全量 walk-forward 回溯拟合（离线，无未来函数）。

覆盖用户要求的全部扫描口径：
  超短 / 短 / 中 / 长  → backtest_guangmo.analyze_snaps（与现有 _walk_forward 同口径）
  ETF扫描 / 全行业ETF  → usecase_pipeline._etf_ambush_scan / _etf_industry_scan_node
  埋伏(热门板块) / 周期埋伏 → usecase_pipeline._sector_ambush_signal / _cyc_ambush_compute

流程：每个 asof 切片本地 kline_store 到 date<=asof → 临时把 usecase_pipeline._st 的
kline_store 换成切片、sector_fundflow 换成空(无历史资金流) → 六类扫描产出候选(code/score)
→ AI精选(按 score 降序取 topN，去重) → 复用 _full_cycle_backtest.simulate_trade 生成订单
→ stats 算 正确率(win rate)/盈亏因子(profit factor)/平均/累计/最大回撤。

AI精选 = 确定性 top-N 整合（与线上 n_ai._ai_predict 同语义：>3 候选取前 N，此处 N 默认 5）。
回测用全量 cache 读取信号日之后的收益（无未来函数）。

用法：
  python _walk_forward_2020.py                       # 全量 2020-01-15 ~ 2026-09-15
  WF_START=2020-01-15 WF_END=2026-09-15 python _walk_forward_2020.py
  python _walk_forward_2020.py --months 1            # 只跑首月做冒烟测试
  python _walk_forward_2020.py --top 5 --verbose
"""
import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "app", "src", "main", "assets", "usecases"))

from _full_cycle_backtest import (load_cache, market_state, simulate_trade,
                                 stats, sell_rule_for)
from backtest_guangmo import analyze_snaps, PARAMS
import usecase_pipeline as U

# ── asof 窗口（环境变量覆盖；默认 2020 起点）──
_ENV_S = (os.environ.get("WF_START") or "").strip()
_ENV_E = (os.environ.get("WF_END") or "").strip()


def _env_date(s, dflt):
    try:
        y, m, d = (int(x) for x in s.split("-"))
        return date(y, m, d)
    except Exception:  # noqa: BLE001
        return dflt


START = _env_date(_ENV_S, date(2020, 1, 15))
END = _env_date(_ENV_E, date(2026, 9, 15))
MONTH_DAY = 15
RECORD_DIR = os.path.join(HERE, "_records_2020")
INDEXES = ["sh000001", "sz399001", "sz399006"]
PERIODS = ["超短", "短线", "中线", "长线"]
RULES_KEY = {"超短": "超短线", "短线": "短线", "中线": "中线", "长线": "长线"}


# ── usecase_pipeline._st asof 切片 shim ──
class _FakeMod:
    def __init__(self, fn):
        self._fn = fn

    def load_store(self, *a, **k):
        return self._fn()

    def _board_index(self, *a, **k):
        # 成员关系静态，返回真实；行情来自切片 store
        return U._board_index_real() if hasattr(U, "_board_index_real") else {}

    def fetch_board_flow(self, *a, **k):
        return {}  # 无历史板块资金流

    def compute(self, *a, **k):
        return U._chip_dist_real().compute(*a, **k) if hasattr(U, "_chip_dist_real") else {}


_orig_st = U._st


def _install_shim(sliced_cache):
    real_modules = {}

    def shim(name):
        if name == "kline_store":
            return _FakeMod(lambda: sliced_cache)
        if name == "sector_fundflow":
            return _FakeMod(None)
        return _orig_st(name)
    U._st = shim


def _remove_shim():
    U._st = _orig_st


def _slice_cache(cache, asof):
    out = {}
    for code, ent in cache.items():
        snaps = ent.get("snaps") or []
        sub = [s for s in snaps if s.get("date") <= asof]
        if sub:
            e = dict(ent)
            e["snaps"] = sub
            out[code] = e
    return out


def _mk_ctx(sliced_cache, asof):
    class Ctx:
        def __init__(self, cache, asof):
            self.cache = cache
            self.asof = asof
            self.notes = []
        def stage(self, *a, **k):
            return None
    return Ctx(sliced_cache, asof)


def _mk_node(cfg):
    class Node:
        def __init__(self, cfg):
            self.config = cfg
            self.id = "bt"
    return Node(cfg)


# ── 六类扫描候选采集 ──
def scan_candidates(cache_full, sliced_cache, asof, state, cfg_etf, cfg_ambush, cfg_cyc, verbose=False):
    cands = []

    # 1) 超短/短/中/长：analyze_snaps（逐股）
    idx_snaps_map = {s: cache_full.get(s, {}).get("snaps", []) for s in INDEXES}
    for period in PERIODS:
        p = PARAMS[period]
        for code, ent in sliced_cache.items():
            if code.startswith("sh000") or code.startswith("sz399"):
                continue
            snaps = ent.get("snaps") or []
            sub = [dict(s) for s in snaps]
            if len(sub) < 20:
                continue
            name = ent.get("name") or code
            sub[-1]["name"] = name
            try:
                r = analyze_snaps(sub, p, state)
                ok = bool(r.get("passed"))
            except Exception:  # noqa: BLE001
                ok = False
            if ok:
                cands.append({"code": code, "name": name, "score": 60.0,
                              "sector": period, "scan": period})
    if verbose:
        print("    趋势四周期候选 %d" % sum(1 for c in cands if c["scan"] in PERIODS))

    ctx = _mk_ctx(sliced_cache, asof)

    # 2) 埋伏(热门板块)
    try:
        _install_shim(sliced_cache)
        out = U._sector_ambush_signal(ctx, _mk_node(cfg_ambush), None)
        for r in (out.get("rows") or []):
            cands.append({"code": r.get("code") or r.get("secid", ""),
                          "name": r.get("name", ""), "score": float(r.get("score", 50)),
                          "sector": r.get("sector", "埋伏"), "scan": "埋伏"})
    except Exception as e:  # noqa: BLE001
        if verbose:
            print("    [埋伏] 异常 %s" % e)
    finally:
        _remove_shim()

    # 3) 周期埋伏
    try:
        _install_shim(sliced_cache)
        out = U._cyc_ambush_compute(ctx, cfg_cyc)
        for h in (out.get("cycHits") or []):
            cands.append({"code": h.get("code") or h.get("secid", ""),
                          "name": h.get("name", ""), "score": float(h.get("score", 50)),
                          "sector": h.get("sector", "周期埋伏"), "scan": "周期埋伏"})
    except Exception as e:  # noqa: BLE001
        if verbose:
            print("    [周期埋伏] 异常 %s" % e)
    finally:
        _remove_shim()

    # 4) ETF扫描
    try:
        _install_shim(sliced_cache)
        p = {"bull_min": 2, "bull_max": 3, "ma_s": 5, "ma_m": 10, "ma_l": 20,
             "vol_expand": 1.2, "vol_expand_max": 3.0, "require_obv": True,
             "require_wash": True, "dd_win": 60, "dd_lo": -25.0, "dd_hi": -1.0,
             "min_snaps": 60}
        out = U._etf_ambush_scan(ctx, _mk_node(cfg_etf), p, cfg_etf, sliced_cache,
                                 10, 400, 10, 20)
        for r in (out.get("rows") or []):
            cands.append({"code": r.get("code") or r.get("secid", ""),
                          "name": r.get("name", ""), "score": float(r.get("score", 50)),
                          "sector": r.get("sector", "ETF"), "scan": "ETF扫描"})
    except Exception as e:  # noqa: BLE001
        if verbose:
            print("    [ETF扫描] 异常 %s" % e)
    finally:
        _remove_shim()

    # 5) 全行业ETF
    try:
        _install_shim(sliced_cache)
        out = U._etf_industry_scan_node(ctx, _mk_node(cfg_etf), None)
        for r in (out.get("rows") or []):
            if not r.get("ok", True):
                continue
            cands.append({"code": r.get("code") or r.get("code6", ""),
                          "name": r.get("name", ""), "score": float(r.get("score", 50)),
                          "sector": "/".join(r.get("themes", [])[:2]) or "全行业ETF",
                          "scan": "全行业ETF"})
    except Exception as e:  # noqa: BLE001
        if verbose:
            print("    [全行业ETF] 异常 %s" % e)
    finally:
        _remove_shim()

    # 去重（同 code 取最高分），统一成带前缀的缓存 key（cache 以 sh/sz/bj 前缀为 key）
    def _norm_code(c):
        c = str(c)
        if len(c) == 6 and c.isdigit():
            return ("sh" if c[0] in "569" else "sz") + c
        return c
    best = {}
    for c in cands:
        ck = _norm_code(c.get("code"))
        c["code"] = ck
        if ck in best:
            if c["score"] > best[ck]["score"]:
                best[ck] = c
        else:
            best[ck] = c
    return list(best.values())


def month_windows():
    wins, cur = [], START
    while cur < END:
        ny = cur.year + (1 if cur.month == 12 else 0)
        nm = 1 if cur.month == 12 else cur.month + 1
        nxt = date(ny, nm, MONTH_DAY)
        wins.append((cur.isoformat(), nxt.isoformat()))
        cur = nxt
    return wins


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--months", type=int, default=0, help="只跑前 N 个月（0=全部）")
    ap.add_argument("--top", type=int, default=5, help="AI精选取前 N（默认 5）")
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()

    cache = load_cache()
    all_dates = sorted({d for e in cache.values() for s in e.get("snaps", []) for d in [s["date"]]})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    print("缓存 %d 只 | 交易日 %s ~ %s 共 %d 根" % (len(cache), all_dates[0], all_dates[-1], len(all_dates)))

    wins = month_windows()
    if a.months > 0:
        wins = wins[:a.months]
    os.makedirs(RECORD_DIR, exist_ok=True)

    cfg_ambush = {"bullMin": 2, "bullMax": 3, "maShort": 5, "maMid": 10, "maLong": 20,
                  "volExpand": 1.2, "volExpandMax": 3.0, "requireObvUp": "true",
                  "requireWash": "true", "ddWin": 60, "dd60Lo": -25, "dd60Hi": -1,
                  "minSnapshots": 60, "topSectors": 10, "inflowSectors": 10,
                  "scanCap": 400, "topN": 10, "lookbackDays": 20, "universe": "hot_sector"}
    cfg_cyc = {"take": 12, "maxSectors": 12, "perSector": 25}
    cfg_etf = {"topN": 10, "minScore": 5.0, "minBars": 60, "ddWin": 60, "minETF": 1,
               "industryOnly": "true", "baseThemes": "宽基", "excludeStar": "true",
               "barsLimit": 140, "embedBars": "true", "marketAdapt": "true",
               "indexCode": "sh000300", "oscScoreAdd": 1.0, "oscPos60Max": -12,
               "bearishPause": "true"}

    all_rets = []
    for i, (ws, we) in enumerate(wins):
        tag = ws[:7]
        path = os.path.join(RECORD_DIR, "selected_%s.json" % tag)
        if os.path.exists(path):
            rec = json.load(open(path, encoding="utf-8"))
            print("[增量跳过] %s ~ %s（%s）" % (ws, we, tag))
            all_rets.extend(rec.get("rets", []))
            continue
        print("\n%s [%s] 窗口 %s ~ %s (%d/%d) %s" % ("#" * 40, tag, ws, we, i + 1, len(wins), "#" * 40))
        scan_dates = [d for d in all_dates if ws <= d < we]
        rets_window = []
        state_counter = defaultdict(int)
        for asof in scan_dates:
            idx_pos = date_to_idx.get(asof, 0)
            sub_dates = all_dates[max(0, idx_pos - 5): idx_pos + 1]
            dirs = []
            for secid in INDEXES:
                snaps = cache.get(secid, {}).get("snaps", [])
                by = {s["date"]: s["close"] for s in snaps}
                cl = [by[d] for d in sub_dates if d in by]
                if len(cl) >= 20:
                    dirs.append("BULLISH" if cl[-1] > cl[0] else "BEARISH")
            st = "OSCILLATION"
            if dirs:
                up = sum(1 for x in dirs if x == "BULLISH")
                st = "BULLISH" if up > len(dirs) / 2 else ("BEARISH" if up == 0 else "OSCILLATION")
            state_counter[st] += 1
            sliced = _slice_cache(cache, asof)
            cands = scan_candidates(cache, sliced, asof, st, cfg_etf, cfg_ambush, cfg_cyc, a.verbose)
            if not cands:
                continue
            # AI精选（多策略公平合并）：每类扫描各取 top-K，再合并去重，最后按分数裁到 topN。
            # 避免「趋势固定60分」压制 ETF/埋伏 引擎分（尺度不一致）导致其它策略被淹没。
            by_scan = defaultdict(list)
            for c in cands:
                by_scan[c["scan"]].append(c)
            merged = []
            for _sc, lst in by_scan.items():
                lst.sort(key=lambda c: -c["score"])
                merged += lst[:3]
            best = {}
            for c in merged:
                ck = c["code"]
                if ck not in best or c["score"] > best[ck]["score"]:
                    best[ck] = c
            merged = sorted(best.values(), key=lambda c: -c["score"])
            top = merged[:a.top]
            if a.verbose:
                print("    %s 状态 %s 候选 %d → AI精选 %d: %s" % (
                    asof, st, len(cands), len(top),
                    "、".join("%s[%s]%.1f" % (c["name"], c["scan"], c["score"]) for c in top[:6])))
            for c in top:
                sig = (c["code"], c["name"], asof, date_to_idx.get(asof, 0) + 1, st)
                rule = sell_rule_for(RULES_KEY["中线"], st)
                try:
                    t = simulate_trade(cache, all_dates, sig, rule)
                except Exception:  # noqa: BLE001
                    t = None
                if t and "ret" in t:
                    rets_window.append(t["ret"])
        rec = {"window": [ws, we], "rets": rets_window, "state_dist": dict(state_counter)}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False, indent=1)
        n, avg, wr, cum, pf, mdd = stats(rets_window) if rets_window else (0, 0, 0, 0, 0, 0)
        print("    本窗口订单 %d | 平均 %+.2f%% 正确率 %.1f%% 累计 %+.2f%% 盈亏因子 %s 回撤 %.2f%%" % (
            n, avg, wr, cum, "∞" if pf == float("inf") else "%.2f" % pf, mdd))
        all_rets.extend(rets_window)

    n, avg, wr, cum, pf, mdd = stats(all_rets) if all_rets else (0, 0, 0, 0, 0, 0)
    print("\n" + "=" * 80)
    print("2020 全量回溯汇总（六类扫描→AI精选→订单，固定本金口径）")
    print("=" * 80)
    print("总订单 %d | 平均收益 %+.2f%% | 正确率 %.1f%% | 累计 %+.2f%% | 盈亏因子 %s | 最大回撤 %.2f%%"
          % (n, avg, wr, cum, "∞" if pf == float("inf") else "%.2f" % pf, mdd))
    summ = {"n": n, "avg": avg, "wr": wr, "cum": cum,
            "pf": None if pf == float("inf") else pf, "mdd": mdd}
    with open(os.path.join(RECORD_DIR, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summ, f, ensure_ascii=False, indent=1)
    print("汇总已写 %s" % os.path.join(RECORD_DIR, "summary.json"))


if __name__ == "__main__":
    main()
