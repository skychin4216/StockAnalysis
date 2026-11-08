#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""选股合格率「区间命中」口径 + 新增战法分组（2026-11-07 用户口径）。

用户口径：**只要 D+1 ~ D+5 内任意一天收益达到合格标准，该笔就算合格**，
而不是旧口径「D+5 收盘那一个时点的收益」。旧口径会把「中途涨过、第 5 天
又跌回来」误判成失败，做 T / 止盈型策略尤其吃亏。

三种命中判定并列（都相对同一入场价）：
  point      = 旧口径：D+5 收盘涨幅 >= th
  hit_close  = D+1..D+5 任一日【收盘】涨幅 >= th
  hit_high   = D+1..D+5 任一日【盘中最高】涨幅 >= th（挂 +th 止盈单可达）

⚠ 必须给全池基准：命中口径天然远高于时点口径。左侧低吸统计
   `_left_low_bt` 已证实「5 日内出现 >=+0.5% 高点」达 97.8%，几乎无区分度。
   本脚本对同一批日期算全池等权命中率，用来判断合格率的提升是
   **真选股能力** 还是 **口径红利**。

战法分组：
  pushed   = smalltools/data/round_tables/*.csv 实际推送
             （按段分 主线 DAG / ETF 全行业扫描 / smalltool / 恐慌日抄底）
  dragon   = 龙头节点战法 `_dragon_head.score_at`，T+1 开盘买入
  streak   = 连板战法（与 `_limit_streak_bt.collect` 同规则），T+1 开盘买入、仅可成交
  dividend = 高股息埋伏（TTM 股息率 >=5% + pos60<=35，当日收盘买入，20 日冷却）

数据卫生与 `_pick_alpha_diag` / `_pick_accuracy_real` 一致：剔除 close<=0、
单日 |涨跌|>21% 的前复权坏点，剔除 |收益|>120% 的拆分毛刺。

用法：
  python smalltools/_pick_hit_rate.py --start 2025-01-01
  python smalltools/_pick_hit_rate.py --skip-dragon
  python smalltools/_pick_hit_rate.py --only pushed,streak,dividend
"""
import argparse
import bisect
import csv
import datetime as dt
import glob
import json
import os
import re
import sys
from collections import defaultdict
from statistics import mean, median

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

ROUND_DIR = os.path.join(HERE, "data", "round_tables")
OUT = os.path.join(ROOT, "data", "_stats", "pick_hit_rate.json")
DIV_CACHE = os.path.join(ROOT, "data", "_dividend_cache.json")

HORIZON = 5
THRESHOLDS = (0.1, 1.0, 3.0, 5.0)   # 合格 / 胜率 / 小止盈 / 大止盈
MAX_ABS = 120.0
RE_DATE8 = re.compile(r"(\d{8})")
RE_CODE6 = re.compile(r"^\d{6}$")
SELECT_KW = ("当日选股", "抄底", "精选")
EXCLUDE_KW = ("实仓镜像", "持仓", "账户", "做T", "监控", "风险")


def fnum(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def key_of(store, code):
    c = str(code or "").strip().lower()
    bare = re.sub(r"^(sh|sz|bj)", "", c)
    for k in (c, "sh" + bare, "sz" + bare, "bj" + bare, bare):
        if k in store:
            return k
    return None


def build_px(store):
    """{code: (rows, dates)}；rows = (date, open, high, low, close)。"""
    px = {}
    for code, ent in (store or {}).items():
        rows, prev = [], None
        for s in (ent or {}).get("snaps") or []:
            c = fnum(s.get("close"))
            if c <= 0:
                continue
            if prev and prev > 0 and abs(c / prev - 1) > 0.21:
                prev = c
                continue
            o = fnum(s.get("open"), c) or c
            h = fnum(s.get("high"), c) or c
            l = fnum(s.get("low"), c) or c
            rows.append((str(s.get("date") or "")[:10], o, h, l, c))
            prev = c
        if len(rows) >= 30:
            px[code] = (rows, [r[0] for r in rows])
    return px


def path_of(entry, asof, buy_mode):
    """返回窗口内逐日 (close%, high%, low%) 与入场价；数据不足返回 None。"""
    if not entry:
        return None
    rows, dates = entry
    i = bisect.bisect_right(dates, asof) - 1
    if i < 0 or i + HORIZON + 1 >= len(rows):
        return None
    if buy_mode == "next_open":
        buy = rows[i + 1][1]
    else:
        buy = rows[i][4]
    if buy <= 0:
        return None
    out = []
    for k in range(1, HORIZON + 1):
        _, _o, h, l, c = rows[i + k]
        if c <= 0:
            return None
        out.append(((c / buy - 1) * 100, (h / buy - 1) * 100,
                    (l / buy - 1) * 100))
    if any(abs(x) > MAX_ABS for triple in out for x in triple):
        return None
    return out


def make_item(date, code, strategy, bucket, buy_mode):
    return {"date": date, "code": code, "strategy": strategy,
            "bucket": bucket, "buy_mode": buy_mode}


def agg(items, px):
    """逐笔算路径 → 分组聚合。"""
    recs = []
    skipped = 0
    for it in items:
        p = path_of(px.get(it["code"]), it["date"], it["buy_mode"])
        if not p:
            skipped += 1
            continue
        rc = [x[0] for x in p]
        rh = [x[1] for x in p]
        rl = [x[2] for x in p]
        f5 = rc[-1]
        rec = {
            "max_close": max(rc), "max_high": max(rh), "min_low": min(rl),
            "f5": f5,
            "point": {str(t): f5 >= t for t in THRESHOLDS},
            "close": {str(t): any(x >= t for x in rc) for t in THRESHOLDS},
            "high": {str(t): any(x >= t for x in rh) for t in THRESHOLDS},
        }
        recs.append(rec)
    if not recs:
        return {"n": 0, "skipped": skipped}
    out = {"n": len(recs), "skipped": skipped,
           "mean_f5": round(mean(r["f5"] for r in recs), 2),
           "median_f5": round(median(r["f5"] for r in recs), 2),
           "mean_max_high": round(mean(r["max_high"] for r in recs), 2),
           "mean_min_low": round(mean(r["min_low"] for r in recs), 2)}
    gains = [r["f5"] for r in recs if r["f5"] >= 1.0]
    losses = [r["f5"] for r in recs if r["f5"] < 0.1]
    out["pl_d5"] = (round(mean(gains) / abs(mean(losses)), 2)
                    if gains and losses and abs(mean(losses)) > 1e-9 else None)
    # 旧口径：D+5 时点合格率
    out["point_qual%"] = round(
        100.0 * sum(1 for r in recs if r["point"]["0.1"]) / len(recs), 1)
    for mode in ("close", "high"):
        out["hit_" + mode] = {
            str(t): round(100.0 * sum(1 for r in recs if r[mode][str(t)]) / len(recs), 1)
            for t in THRESHOLDS
        }
    # 可执行策略：挂 +th 止盈单，盘中触及即成交；否则 D+5 收盘平仓
    exits = {}
    for t in (1.0, 3.0, 5.0):
        vals = []
        for r in recs:
            if r["high"][str(t)]:
                vals.append(t)
            else:
                vals.append(r["f5"])
        exits[str(t)] = round(mean(vals), 2) if vals else None
    out["exit_at_target_mean"] = exits
    # 2026-11-07 用户口径：万1免五保本 1.001 倍，按「亏损/合格/良好/优秀」四档
    # 统计「未来五个交易日内能否盈利」。主口径用区间最佳收盘 max_close，
    # 另给盘中最高 max_high（可挂止盈单）与 D+5 时点 f5 作对照。
    try:
        import _pick_grade as G
        out["grade_close"] = G.grade_dist([r["max_close"] for r in recs])
        out["grade_high"] = G.grade_dist([r["max_high"] for r in recs])
        out["grade_f5"] = G.grade_dist([r["f5"] for r in recs])
    except Exception:  # noqa: BLE001
        pass
    return out


def group_agg(items, px, keyfn):
    buckets = defaultdict(list)
    for it in items:
        buckets[keyfn(it)].append(it)
    return [dict(strategy=(items[0]["strategy"] if items else ""),
                 bucket=k, **agg(v, px))
            for k, v in sorted(buckets.items())]


# ── ① 实际推送表 ──────────────────────────────────────────────────────
def signals_pushed(px, start, end):
    out = []
    for p in sorted(glob.glob(os.path.join(ROUND_DIR, "*.csv"))):
        m = RE_DATE8.search(os.path.basename(p))
        if not m:
            continue
        raw = m.group(1)
        date = "%s-%s-%s" % (raw[:4], raw[4:6], raw[6:8])
        if date < start or date > end:
            continue
        header, rank = None, 0
        with open(p, encoding="utf-8-sig", errors="ignore") as f:
            for cells in csv.reader(f):
                if not cells:
                    continue
                first = cells[0].strip()
                if first == "分段":
                    header = [str(c).strip() for c in cells]
                    rank = 0
                    continue
                if not header:
                    continue
                if not any(k in first for k in SELECT_KW) or any(k in first for k in EXCLUDE_KW):
                    continue
                idx = {h: i for i, h in enumerate(header)}
                ci = idx.get("代码")
                if ci is None or ci >= len(cells):
                    continue
                bare = cells[ci].strip()
                if not RE_CODE6.match(bare):
                    continue
                key = key_of(px, bare)
                if key is None:
                    continue
                rank += 1
                if "主线 DAG" in first:
                    src = "主线DAG"
                elif "ETF 全行业" in first:
                    src = "ETF全行业扫描"
                elif "ETF top" in first or "ETF 当日" in first:
                    src = "ETF其它"
                elif "恐慌日抄底" in first:
                    src = "恐慌日抄底"
                elif "smalltool" in first:
                    src = "smalltool"
                else:
                    src = "其它推送"
                out.append(make_item(date, key, "pushed", src, "close"))
    return out


# ── ② 连板战法（与 _limit_streak_bt.collect 同规则） ──────────────────
def th_of(code):
    c6 = str(code)[-6:]
    if c6.startswith(("300", "301", "688")):
        return 19.5
    if c6.startswith(("8", "4")):
        return 29.0
    return 9.8


def is_index(code):
    return str(code).startswith(("sh000", "sz399", "sh880"))


def signals_streak(store, px, start, end):
    out = []
    for secid, ent in (store or {}).items():
        if is_index(secid) or key_of(px, secid) is None:
            continue
        snaps = (ent or {}).get("snaps") or []
        if len(snaps) < 80:
            continue
        cl = [fnum(s.get("close")) for s in snaps]
        op = [fnum(s.get("open")) for s in snaps]
        ds = [str(s.get("date") or "")[:10] for s in snaps]
        th = th_of(secid)
        streak = 0
        for i in range(1, len(snaps) - HORIZON - 2):
            d = ds[i]
            chg = (cl[i] / cl[i - 1] - 1) * 100 if cl[i] > 0 and cl[i - 1] > 0 else 0.0
            lu = (th <= chg <= th + 1.2) and abs(chg) <= th * 2.2
            streak = streak + 1 if lu else 0
            if not lu or not d or d < start or d > end or cl[i] <= 0:
                continue
            o1 = op[i + 1]
            if o1 <= 0:
                continue
            gap = (o1 / cl[i] - 1) * 100
            if gap >= th - 0.5:      # 一字/高开买不进
                continue
            n = streak
            bk = "连板%s" % (str(n) + "板" if n <= 3 else "4板+")
            out.append(make_item(d, key_of(px, secid), "streak", bk, "next_open"))
    return out


# ── ③ 龙头节点战法（复用 _dragon_head 打分） ──────────────────────────
def signals_dragon(store, px, start, end, min_chg=5.0):
    import numpy as np
    import _dragon_head as D
    P = D.Panel(start=start)
    smap = D.load_sector_map()
    mcap = D.load_mcap()
    S = D.sector_series(P, smap)
    idx = P.index()
    emos = D.emotion_series(P)
    t0 = next((k for k, d in enumerate(P.dates) if d >= start), P.start_idx)
    out = []
    for t in range(t0, len(P.dates) - HORIZON - 2):
        d = P.dates[t]
        if d > end:
            break
        cand = np.where(np.isfinite(P.CHG[:, t]) & (P.CHG[:, t] >= min_chg))[0]
        for i in cand:
            code = P.codes[int(i)]
            key = key_of(px, code)
            if key is None:
                continue
            sc = D.score_at(P, S, idx, smap, mcap, int(i), t, confirm=True)
            if sc is None:
                continue
            prem = (P.O[int(i), t + 1] / P.C[int(i), t] - 1) * 100 \
                if P.C[int(i), t] > 0 and np.isfinite(P.O[int(i), t + 1]) else 99.0
            out.append(make_item(d, key, "dragon", "全候选(涨>=5%)", "next_open"))
            if sc["adj"] >= 8 and sc["emo"] >= 3 and not sc["veto"]:
                out.append(make_item(d, key, "dragon", "★好节点(>=8且情绪>=3)", "next_open"))
                if prem <= 1.0:
                    out.append(make_item(d, key, "dragon", "★好节点+开盘溢价<=1%", "next_open"))
            if sc["true_dragon"]:
                out.append(make_item(d, key, "dragon", "🐉真龙头", "next_open"))
                if prem <= 1.0:
                    out.append(make_item(d, key, "dragon", "🐉真龙头+开盘溢价<=1%", "next_open"))
    return out


# ── ④ 高股息埋伏（历史 TTM 股息率 + 位置择时，20 日冷却） ─────────────
def year_ago(d):
    try:
        return (dt.date.fromisoformat(d) - dt.timedelta(days=365)).isoformat()
    except (ValueError, TypeError):
        return None


def signals_dividend(px, start, end, min_yield=5.0, max_pos=35.0, cooldown=20):
    if not os.path.exists(DIV_CACHE):
        return []
    try:
        divs = (json.load(open(DIV_CACHE, encoding="utf-8")) or {}).get("data") or {}
    except Exception:
        return []
    import _dividend_watch as DW
    bares = []
    for v in DW.POOL_GROUPS.values():
        bares += [x for x in str(v).split() if RE_CODE6.match(x)]
    bares = sorted(set(bares))
    out = []
    for bare in bares:
        key = key_of(px, bare)
        if not key:
            continue
        rows, dates = px[key]
        recs = divs.get(bare) or []
        ex = sorted((str(x.get("date") or "")[:10], fnum(x.get("dps"))) for x in recs)
        exd = [x[0] for x in ex]
        last = None
        for i in range(60, len(rows) - HORIZON - 1):
            d = rows[i][0]
            if d < start or d > end:
                continue
            ago = year_ago(d)
            if ago is None:
                continue
            lo = bisect.bisect_left(exd, ago)
            hi = bisect.bisect_right(exd, d)
            dps = sum(x[1] for x in ex[lo:hi])
            if dps <= 0:
                continue
            yld = dps / rows[i][4] * 100
            if yld < min_yield:
                continue
            h60 = max(r[2] for r in rows[i - 59:i + 1])
            l60 = min(r[3] for r in rows[i - 59:i + 1])
            pos = (rows[i][4] - l60) / (h60 - l60) * 100 if h60 > l60 else 50.0
            if pos > max_pos:
                continue
            if last is not None and i - last < cooldown:
                continue
            last = i
            out.append(make_item(d, key, "dividend", "高息埋伏(TTM>=%.0f%%/pos60<=%.0f)" % (min_yield, max_pos), "close"))
    return out


# ── 全池基准（同日期窗口，等权） ───────────────────────────────────────
def baseline(px, dates, sample=60):
    ds = sorted(set(dates))
    if len(ds) > sample:
        step = len(ds) / float(sample)
        ds = [ds[int(k * step)] for k in range(sample)]
    items = [make_item(d, c, "baseline", "全池等权", "close")
             for d in ds for c in px]
    return agg(items, px)


def pct(a, b):
    return round(a - b, 1) if isinstance(a, (int, float)) and isinstance(b, (int, float)) else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2025-01-01")
    ap.add_argument("--end", default=dt.date.today().isoformat())
    ap.add_argument("--only", default="pushed,dragon,streak,dividend")
    ap.add_argument("--skip-dragon", action="store_true")
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()

    print("⏳ 载入 kline_store …", flush=True)
    import _kline_store as K
    store = K.load_store()
    px = build_px(store)
    print("   池 %d 只" % len(px), flush=True)

    want = set(a.only.split(","))
    all_items = []
    if "pushed" in want:
        x = signals_pushed(px, a.start, a.end)
        print("   pushed   %d" % len(x), flush=True)
        all_items += x
    if "streak" in want:
        x = signals_streak(store, px, a.start, a.end)
        print("   streak   %d" % len(x), flush=True)
        all_items += x
    if "dividend" in want:
        x = signals_dividend(px, a.start, a.end)
        print("   dividend %d" % len(x), flush=True)
        all_items += x
    if "dragon" in want and not a.skip_dragon:
        x = signals_dragon(store, px, a.start, a.end)
        print("   dragon   %d" % len(x), flush=True)
        all_items += x

    by_strategy = {}
    for s in sorted(set(i["strategy"] for i in all_items)):
        sub = [i for i in all_items if i["strategy"] == s]
        by_strategy[s] = {"n_signals": len(sub),
                          "overall": agg(sub, px),
                          "rows": group_agg(sub, px, lambda r: r["bucket"])}

    pdates = [i["date"] for i in all_items if i["strategy"] == "pushed"]
    print("⏳ 全池基准 …", flush=True)
    base = baseline(px, pdates) if pdates else {"n": 0}

    # 同窗口对照：新战法信号只保留「实际推送发生过的交易日」，
    # 消除 2025 全年（含强势段）vs 2026-09~11 急跌段的时间窗口红利。
    pset = set(pdates)
    matched = {}
    for s in sorted(set(i["strategy"] for i in all_items)):
        sub = [i for i in all_items if i["strategy"] == s and i["date"] in pset]
        matched[s] = {"n_signals": len(sub),
                      "overall": agg(sub, px),
                      "rows": group_agg(sub, px, lambda r: r["bucket"])}

    def with_delta(groups):
        out_rows = []
        for s, d in groups.items():
            for r in d["rows"]:
                r = dict(r)
                r["vs_baseline_hit_close_0.1"] = pct(
                    r.get("hit_close", {}).get("0.1"), base.get("hit_close", {}).get("0.1"))
                r["vs_baseline_hit_high_3.0"] = pct(
                    r.get("hit_high", {}).get("3.0"), base.get("hit_high", {}).get("3.0"))
                out_rows.append(r)
        return out_rows

    rows = with_delta(by_strategy)
    matched_rows = with_delta(matched)

    b_hc = base.get("hit_close", {}).get("0.1")
    b_h3 = base.get("hit_high", {}).get("3.0")
    concl = [
        "旧口径 D+5 时点合格率 %s%%；改为「D+1~D+5 任一日收盘达标」后全池基准升至 %s%%，"
        "「任一日盘中最高达标」升至 %s%% —— 口径切换本身就把合格率抬高，"
        "全池随便买也如此，故只看绝对合格率没有区分度，必须同口径与基准相减。"
        % (base.get("point_qual%"), b_hc, base.get("hit_high", {}).get("0.1")),
    ]
    for s in ("pushed", "dragon", "streak", "dividend"):
        o = matched.get(s, {}).get("overall", {})
        if o.get("n", 0) < 10:
            continue
        concl.append(
            "%s 同窗口 n=%d：命中收盘 %s%%（对基准 %+.1fpp）、+3%%命中 %s%%（对基准 %+.1fpp）、"
            "D+5 均值 %+.2f%%、盈亏比 %s"
            % (s, o["n"], o["hit_close"]["0.1"], pct(o["hit_close"]["0.1"], b_hc),
               o["hit_high"]["3.0"], pct(o["hit_high"]["3.0"], b_h3),
               o["mean_f5"], o.get("pl_d5")))
    concl.append(
        "提高合格率的优先级：①同口径下跑输基准的段（恐慌日抄底 / ETF 展示级清单）先关停或软降权；"
        "②把龙头真龙头、连板 1~3 板这类跑赢基准的新战法接进每日推送主线；"
        "③质量闸门 low_pe / drop_bad_src / rank>5 三条样本外稳定规则做软降权而非硬拦截。")

    out = {
        "ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "name": "选股合格率：D+1~D+5 区间命中口径 + 新增战法分组",
        "cmd": "python smalltools/_pick_hit_rate.py --start %s --end %s --only %s%s"
               % (a.start, a.end, a.only, " --skip-dragon" if a.skip_dragon else ""),
        "window": {"start": a.start, "end": a.end},
        "caliber": {
            "entry": "pushed/dividend=asof当日收盘；dragon/streak=T+1开盘（可执行口径）",
            "window": "D+1..D+5 共5个交易日",
            "point": "旧口径：D+5收盘相对入场价涨幅>=阈值",
            "hit_close": "区间内任一日收盘涨幅>=阈值",
            "hit_high": "区间内任一日盘中最高涨幅>=阈值（可挂止盈单）",
            "thresholds_pct": list(THRESHOLDS),
            "exit_at_target_mean": "命中按阈值成交、未命中D+5收盘平仓的平均收益%（单位%）",
            "hygiene": "剔除close<=0、单日|涨跌|>21%、|收益|>120%毛刺",
        },
        "grade_caliber": {
            "source": "smalltools/_pick_grade.py（单一事实源）",
            "fee": "万1免五：佣金万1双边 + 印花税0.05%卖出 + 过户费0.001%双边",
            "breakeven_ratio_exact": "1.0007205（+0.072%）",
            "breakeven_ratio_used": "1.001（+0.1%，取整含微滑点）",
            "grades": "亏损<0.1% / 合格0.1~1% / 良好1~3% / 优秀>=3%（均为扣费前毛涨幅）",
            "fields": "grade_close=区间最佳收盘；grade_high=区间盘中最高（可挂止盈单）；grade_f5=D+5时点（对照）",
        },
        "baseline": base,
        "by_strategy": by_strategy,
        "rows": rows,
        "matched_by_strategy": matched,
        "matched_rows": matched_rows,
        "conclusion": concl,
        "caveat": [
            "命中口径的合格率天然高于时点口径，必须与全池基准同口径相减才有意义。",
            "rows 为各战法全区间信号；matched_rows 只保留实际推送发生过的交易日，"
            "与 baseline 同窗口，跨战法比较应以 matched_rows 为准。",
            "dragon/streak 为信号重放（非每日实盘 Top-K 推送），dividend 为20日冷却去重后的择时信号。",
            "dragon/streak 入场用 T+1 开盘（可执行口径），pushed/dividend 用 asof 收盘，"
            "两者基线价不同，跨战法比较时点收益需谨慎。",
            "高股息历史 TTM 股息率依赖 data/_dividend_cache.json（仅近约1500天分红记录），更早区间会低估信号数。",
        ],
    }
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)

    print("\n%-12s %-26s %6s %8s %9s %9s %9s %8s %8s"
          % ("战法", "分组", "n", "D+5时点", "命中收盘", "命中最高", "+3%命中", "均f5", "盈亏比"), flush=True)
    print("-" * 112, flush=True)
    for r in rows:
        if r.get("n", 0) < 1:
            continue
        print("%-12s %-26s %6d %8s %9s %9s %9s %8s %8s"
              % (r["strategy"], r["bucket"][:26], r["n"],
                 r.get("point_qual%"), r.get("hit_close", {}).get("0.1"),
                 r.get("hit_high", {}).get("0.1"), r.get("hit_high", {}).get("3.0"),
                 r.get("mean_f5"), r.get("pl_d5")), flush=True)
    print("-" * 112, flush=True)
    print("基准 全池等权 n=%s  时点%s  命中收盘%s  命中最高%s  +3%%命中%s"
          % (base.get("n"), base.get("point_qual%"),
             base.get("hit_close", {}).get("0.1"), base.get("hit_high", {}).get("0.1"),
             base.get("hit_high", {}).get("3.0")), flush=True)

    print("\n=== 同窗口对照（只保留实际推送发生过的交易日，与基准同窗口）===", flush=True)
    print("%-12s %-26s %6s %9s %9s %9s %8s" %
          ("战法", "分组", "n", "命中收盘", "+3%命中", "对基准pp", "均f5"), flush=True)
    print("-" * 92, flush=True)
    for r in matched_rows:
        if r.get("n", 0) < 1:
            continue
        print("%-12s %-26s %6d %9s %9s %9s %8s"
              % (r["strategy"], r["bucket"][:26], r["n"],
                 r.get("hit_close", {}).get("0.1"), r.get("hit_high", {}).get("3.0"),
                 r.get("vs_baseline_hit_high_3.0"), r.get("mean_f5")), flush=True)
    print("-" * 92, flush=True)
    print("\n=== 万1免五四档（区间最佳收盘，扣费前毛涨幅）===", flush=True)
    print("%-12s %-26s %6s %8s %8s %8s %8s" %
          ("战法", "分组", "n", "亏损", "合格", "良好", "优秀"), flush=True)
    for r in matched_rows:
        g = (r.get("grade_close") or {}).get("pct")
        if not g or r.get("n", 0) < 1:
            continue
        print("%-12s %-26s %6d %7.1f%% %7.1f%% %7.1f%% %7.1f%%"
              % (r["strategy"], r["bucket"][:26], r["n"],
                 g["亏损"], g["合格"], g["良好"], g["优秀"]), flush=True)
    bg = (base.get("grade_close") or {}).get("pct")
    if bg:
        print("%-12s %-26s %6d %7.1f%% %7.1f%% %7.1f%% %7.1f%%  ← 基准"
              % ("基准", "全池等权", base.get("n", 0),
                 bg["亏损"], bg["合格"], bg["良好"], bg["优秀"]), flush=True)
    print("→ %s" % a.out, flush=True)


if __name__ == "__main__":
    main()
