# -*- coding: utf-8 -*-
"""## A 股日历 / 季节律（节假日效应）实证与闸门（2026-09-28 新增）

### 起因（用户 2026-09-28）
选股不能只看个股指标，还要看「大盘 + 时间点的历史规律」：例如国庆前资金避险、
情绪下杀容易出现「黄金坑」，此时应谨慎入手；节后往往修复。以后选股要加上
**历史时间点的规律**。

### 原则（与 event_library.json → learned_history.fed_rate_hike 同构）
**先回测出实证，再据此定闸门**——不拍脑袋写规则。历史上我们吃过的亏：
「缩量回调低吸」听起来对，实测期望 +0.39%（最差）；「挂单等砸盘低吸」胜率升到 66%
但期望 +1.15%→+0.39%。所以任何日历规则必须由本模块 `--backtest` 的全池实证支撑。

### 口径
- 节日窗口：国庆(10/01) / 春节(农历正月初一，内置表) / 劳动节(05/01) / 元旦(01/01)；
  中秋/端午为 1~3 天短假、效应弱，暂不纳入。
- 用 `_trade_calendar` 的全交易日序列定位：
  `节前第1个交易日`(last_pre) / `节后第N个交易日`(post_N)。
- 收益口径（全池等权，个股 close）：
  `pre_N  = close(节前第1日) / close(节前第N+1日) - 1`  → 节前 N 个交易日累计涨跌
  `post_N = close(节后第N日) / close(节前第1日)   - 1`  → 节后 N 个交易日涨跌
- 「黄金坑」：节前5日跌幅 ≤ dip_th（默认 -5%）的票，看其节后5日表现是否优于全样本。

### 用法
    python _calendar_season.py --backtest          # 全历史回测 → data/_calendar_season.json
    python _calendar_season.py --today             # 今天所处窗口 + 闸门建议
    python _calendar_season.py --card              # 推送卡片文本（pre8/pre9 情报用）
"""
import argparse
import bisect
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

OUT_JSON = os.path.join(ROOT, "data", "_calendar_season.json")

# 春节（农历正月初一）2008-2026；其余节日为固定月日，按年拼即可
SPRING_FEST = {
    2008: "2008-02-07", 2009: "2009-01-26", 2010: "2010-02-14", 2011: "2011-02-03",
    2012: "2012-01-23", 2013: "2013-02-10", 2014: "2014-01-31", 2015: "2015-02-19",
    2016: "2016-02-08", 2017: "2017-01-28", 2018: "2018-02-16", 2019: "2019-02-05",
    2020: "2020-01-25", 2021: "2021-02-12", 2022: "2022-02-01", 2023: "2023-01-22",
    2024: "2024-02-10", 2025: "2025-01-29", 2026: "2026-02-17",
}
FIXED_FEST = [("国庆", "10-01"), ("劳动节", "05-01"), ("元旦", "01-01")]
FEST_ORDER = ["元旦", "春节", "劳动节", "国庆"]

# 窗口：节前 N 日 / 节后 N 日
PRE_NS = (1, 3, 5, 10)
POST_NS = (1, 3, 5, 10, 20)


def _all_trading_days():
    """全交易日升序列表（来自 _trade_calendar 缓存，覆盖 1990 起）。"""
    try:
        import _trade_calendar as tc
        days = sorted(tc._load()["days"])
        if days:
            return days
    except Exception:  # noqa: BLE001
        pass
    return []


def festival_starts(year):
    """某年各节日 → [(名称, 假期首日 ISO)]（假期首日=法定节日当天）。"""
    out = []
    for name, md in FIXED_FEST:
        out.append((name, "%d-%s" % (year, md)))
    if year in SPRING_FEST:
        out.append(("春节", SPRING_FEST[year]))
    out.sort(key=lambda x: x[1])
    return out


def _locate(tdays, start_iso):
    """定位节日：返回 (last_pre_idx, post1_idx)。定位失败返回 (None, None)。

    last_pre = 节前最后一个交易日（< start 的最大交易日）
    post1    = 节后第一个交易日（> start 的最小交易日）
    """
    if not tdays:
        return None, None
    i = bisect.bisect_left(tdays, start_iso)
    if i <= 0:
        return None, None            # 节日前无交易日（数据起点）
    j = bisect.bisect_right(tdays, start_iso)
    if j >= len(tdays):
        return None, None            # 节日后无交易日（尚未发生）
    return i - 1, j


def locate_window(today=None):
    """今天处于哪个节日窗口。

    返回 dict：{festival, start, td_to_fest(距节前最后交易日的交易日数，0=节前最后一日),
                last_pre, post1, phase: 'pre'|'holiday'|'post', k}
    phase=pre 时 k=节前第 k 个交易日(1=最后一日)；post 时 k=节后第 k 个交易日。
    """
    today = today or datetime.date.today()
    tiso = today.isoformat()
    tdays = _all_trading_days()
    if not tdays:
        return None
    best = None
    for year in (today.year - 1, today.year, today.year + 1):
        for name, start in festival_starts(year):
            i, j = _locate(tdays, start)
            if i is None or j is None:
                continue
            last_pre, post1 = tdays[i], tdays[j]
            if tiso < last_pre:
                # 节前：k = 距节前最后一日还有几个交易日
                k = bisect.bisect_left(tdays, tiso)
                k = i - k + 1
                if k <= 15:
                    cand = {"festival": name, "start": start, "last_pre": last_pre,
                            "post1": post1, "phase": "pre", "k": k,
                            "td_to_fest": k - 1}
                    if best is None or abs(k) < abs(best.get("k", 99)):
                        best = cand
            elif tiso > last_pre and tiso < post1:
                best = {"festival": name, "start": start, "last_pre": last_pre,
                        "post1": post1, "phase": "holiday", "k": 0, "td_to_fest": 0}
            elif tiso >= post1:
                k = bisect.bisect_left(tdays, tiso) - j + 1
                if 1 <= k <= 15:
                    cand = {"festival": name, "start": start, "last_pre": last_pre,
                            "post1": post1, "phase": "post", "k": k, "td_to_fest": 0}
                    if best is None:
                        best = cand
    return best


# ── 回测 ────────────────────────────────────────────────────────────

def _load_prices(min_bars=250):
    """→ {sec: {date: close}}（只保留有足够历史的票）。"""
    import _kline_store as ks
    store = ks.load_store()
    out = {}
    for sec, v in (store or {}).items():
        snaps = (v or {}).get("snaps") or []
        if len(snaps) < min_bars:
            continue
        m = {}
        for s in snaps:
            d, c = s.get("date"), s.get("close")
            if not d or c is None:
                continue
            try:
                m[d] = float(c)
            except (TypeError, ValueError):
                continue
        if m:
            out[sec] = m
    return out


def _agg(vals):
    """→ (mean, median, ratio, n)；ratio=pre 用下跌占比、post 用上涨占比（由调用方解释）。"""
    if not vals:
        return None
    vs = sorted(vals)
    n = len(vs)
    mean = sum(vs) / n
    med = vs[n // 2] if n % 2 else (vs[n // 2 - 1] + vs[n // 2]) / 2
    return {"mean": round(mean, 3), "median": round(med, 3), "n": n}


def backtest(years=None, dip_th=-5.0, log=print):
    """全池回测各节日的 节前/节后 表现。返回实证 dict，并落盘 data/_calendar_season.json。"""
    tdays = _all_trading_days()
    if not tdays:
        log("❌ 交易日历不可用")
        return {}
    today = datetime.date.today()
    years = years or list(range(2008, today.year + 1))
    log("加载 kline_store 全池历史…")
    prices = _load_prices()
    log("可用标的 %d 只，回测年份 %d~%d" % (len(prices), years[0], years[-1]))

    # 先按年定位每个节日的窗口日期（避免每年重复 bisect）
    events = []   # [(name, year, idx_pre, idx_post1)]
    for y in years:
        for name, start in festival_starts(y):
            i, j = _locate(tdays, start)
            if i is None or j is None:
                continue
            events.append((name, y, i, j))
    log("节日事件 %d 个（%s）" % (len(events),
        "、".join("%s×%d" % (n, sum(1 for e in events if e[0] == n))
                  for n in FEST_ORDER)))

    res = {}
    for name in FEST_ORDER:
        acc = {"pre": {n: [] for n in PRE_NS}, "post": {n: [] for n in POST_NS},
               "pit": {"post5": [], "post5_all": []}, "years": []}
        evs = [e for e in events if e[0] == name]
        for _, y, i, j in evs:
            d_pre1 = tdays[i]
            # 节前 N：基准=节前第 N+1 日
            pre_base = {}
            for n in PRE_NS:
                if i - n >= 0:
                    pre_base[n] = tdays[i - n]
            # 节后 N
            post_days = {}
            for n in POST_NS:
                if j + n - 1 < len(tdays):
                    post_days[n] = tdays[j + n - 1]
            for sec, m in prices.items():
                c_pre1 = m.get(d_pre1)
                if not c_pre1:
                    continue
                pre5_val = None
                for n, bd in pre_base.items():
                    c0 = m.get(bd)
                    if c0:
                        v = (c_pre1 / c0 - 1) * 100
                        acc["pre"][n].append(v)
                        if n == 5:
                            pre5_val = v
                for n, pd in post_days.items():
                    c1 = m.get(pd)
                    if c1:
                        v = (c1 / c_pre1 - 1) * 100
                        acc["post"][n].append(v)
                        if n == 5:
                            acc["pit"]["post5_all"].append(v)
                            if pre5_val is not None and pre5_val <= dip_th:
                                acc["pit"]["post5"].append(v)
            acc["years"].append(y)

        item = {"years": [acc["years"][0], acc["years"][-1]] if acc["years"] else None,
                "n_events": len(evs), "pre": {}, "post": {}, "pit": {}}
        for n in PRE_NS:
            a = _agg(acc["pre"][n])
            if a:
                a["down_ratio"] = round(
                    sum(1 for x in acc["pre"][n] if x < 0) * 100 / len(acc["pre"][n]), 1)
                item["pre"]["n%d" % n] = a
        for n in POST_NS:
            a = _agg(acc["post"][n])
            if a:
                a["up_ratio"] = round(
                    sum(1 for x in acc["post"][n] if x > 0) * 100 / len(acc["post"][n]), 1)
                item["post"]["n%d" % n] = a
        pa = _agg(acc["pit"]["post5"])
        aa = _agg(acc["pit"]["post5_all"])
        if pa and aa:
            item["pit"] = {"dip_th": dip_th, "dip_n": pa["n"], "dip_post5": pa,
                           "all_post5": aa,
                           "edge": round(pa["mean"] - aa["mean"], 3)}
        res[name] = item
        log("  ✓ %s：%d 次（%s）" % (name, len(evs), item.get("years")))

    doc = {"updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "dip_th": dip_th, "years": [years[0], years[-1]],
           "n_stocks": len(prices), "festivals": res}
    try:
        os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
        tmp = OUT_JSON + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
        os.replace(tmp, OUT_JSON)
        log("✅ 已落盘 %s" % os.path.relpath(OUT_JSON, ROOT))
    except OSError as e:
        log("落盘失败: %s" % e)
    return doc


DIP_BINS = [(-999.0, -10.0), (-10.0, -5.0), (-5.0, -2.0), (-2.0, 0.0), (0.0, 999.0)]


def dip_bins(festival="国庆", years=None, log=print):
    """节前5日跌幅**分档** → 节后各窗口表现（回答「节前大跌能不能入手 / 风险多大」）。

    2026-09-28 用户问：「过节之前大跌是不是可以入手热门板块（今天科技大跌10%）」。
    单看「跌超5%」的平均 edge 不够——深跌（-10% 以上）与浅跌的风险收益完全不同，
    故按节前5日跌幅分档统计节后 1/3/5/10/20 日的均值与上涨占比。
    另附「节前最后一日单日跌超5%」这一更极端的子集（对应"节前最后时刻恐慌盘"）。
    """
    tdays = _all_trading_days()
    if not tdays:
        log("❌ 交易日历不可用")
        return {}
    today = datetime.date.today()
    years = years or list(range(2008, today.year + 1))
    prices = _load_prices()
    rows = []
    for y in years:
        for name, start in festival_starts(y):
            if name != festival:
                continue
            i, j = _locate(tdays, start)
            if i is None or j is None:
                continue
            d_pre1, d_pre6 = tdays[i], tdays[i - 5]
            posts = {n: tdays[j + n - 1] for n in POST_NS if j + n - 1 < len(tdays)}
            d_last1, d_last2 = tdays[i], tdays[i - 1]
            for _sec, m in prices.items():
                c1 = m.get(d_pre1)
                c0 = m.get(d_pre6)
                if not c1 or not c0:
                    continue
                rec = {"pre5": (c1 / c0 - 1) * 100, "y": y}
                ca, cb = m.get(d_last1), m.get(d_last2)
                rec["lastday"] = ((ca / cb - 1) * 100) if (ca and cb) else None
                for n, d in posts.items():
                    cn = m.get(d)
                    rec["post%d" % n] = ((cn / c1 - 1) * 100) if cn else None
                rows.append(rec)

    def _sum(sub):
        """★ 稳健统计：先剔除不可能的极端值（跌幅>-95% 必为复权/退市/停牌复牌的数据错），
        再同时给**中位数**（主口径，抗异常）与均值（参考）。

        教训：未清洗时「节前跌超10%」档出现「上涨占比70% 但均值-4.58%」、
        「节后20日 -137%」这类自相矛盾的数字——少数退市/复权异常股把均值拉崩，
        直接拿来决策会得出完全错误的结论。
        """
        item = {"n": len(sub)}
        for n in POST_NS:
            vs = [r["post%d" % n] for r in sub if r.get("post%d" % n) is not None]
            vs = [v for v in vs if v > -95.0]
            if not vs:
                continue
            s = sorted(vs)
            mid = len(s) // 2
            med = s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2
            item["post%d" % n] = {"mean": round(sum(vs) / len(vs), 2),
                                  "median": round(med, 2),
                                  "up_ratio": round(
                                      sum(1 for v in vs if v > 0) * 100 / len(vs), 1),
                                  "n": len(vs)}
        return item

    out = {"_meta": {"festival": festival, "years": [years[0], years[-1]],
                     "n_stocks": len(prices), "n_samples": len(rows)}}
    for lo, hi in DIP_BINS:
        sub = [r for r in rows if lo <= r["pre5"] < hi]
        if not sub:
            continue
        lab = ("≤%.0f%%" % hi) if lo <= -999 else (">=%.0f%%" % lo if hi >= 999 else
                                                   "%.0f~%.0f%%" % (lo, hi))
        it = _sum(sub)
        it["label"] = lab
        out[lab] = it
    ld = [r for r in rows if r.get("lastday") is not None and r["lastday"] <= -5]
    if ld:
        it = _sum(ld)
        it["label"] = "节前最后一日单日≤-5%"
        out["lastday_le_-5"] = it
    return out


def load_empirical():
    try:
        with open(OUT_JSON, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


# ── 闸门与卡片（数据驱动，读回测实证）──────────────────────────────

def gate(today=None):
    """按当前窗口给选股建议（数据驱动；无实证时返回中性）。

    返回 {phase, festival, k, caution(0~1), pos_scale, note_lines}
    caution 越高越谨慎；pos_scale 为建议仓位系数（1.0=不变）。

    实证要点（2026-09-28 全池 689 只 / 2008~2026 / 76 次节日事件回测）：
      - **国庆**：节前**不弱**（节前1日 +1.76%、下跌占比仅 35.8%），但均值被少数暴涨拉高
        （节前5日中位 -0.11%）；节后1~5日偏强，但**节后10日 -1.50% 转负** → 短窗口快进快出；
        黄金坑 edge **+0.78pp（四个节日里唯一为正）**。
      - **春节**：最强红包（节后10日 +5.94%、上涨 69.8%），黄金坑 edge -1.55pp → **不等深跌**。
      - **劳动节**：节前确实弱（节前10日 -1.74%、下跌 57.0%）→ 才是「节前下杀」的典型。
      - **元旦**：效应最弱，黄金坑 edge **-4.50pp** → 跌深票千万别抄。
    """
    w = locate_window(today)
    emp = load_empirical()
    out = {"phase": (w or {}).get("phase"), "festival": (w or {}).get("festival"),
           "k": (w or {}).get("k"), "caution": 0.0, "pos_scale": 1.0,
           "note_lines": [], "window": w}
    if not w or not emp:
        return out
    fest = w["festival"]
    f = (emp.get("festivals") or {}).get(fest) or {}
    pre = f.get("pre") or {}
    post = f.get("post") or {}
    pit = f.get("pit") or {}

    if w["phase"] == "pre":
        n_key = "n%d" % min(PRE_NS, key=lambda n: abs(n - w["k"]))
        st = pre.get(n_key) or {}
        mean, med = st.get("mean"), st.get("median")
        if mean is not None:
            out["note_lines"].append(
                "📅 %s前第%d个交易日（节前最后一日 %s / 节后首日 %s）｜历史节前%s日 均值%+.2f%% 中位%+.2f%% 下跌占比%.0f%%（n=%d）"
                % (fest, w["k"], w["last_pre"], w["post1"], n_key[1:], mean,
                   med if med is not None else 0.0, st.get("down_ratio") or 0,
                   st.get("n") or 0))
            if mean > 0.3 and (med or 0) < 0:
                out["caution"] = max(out["caution"], 0.35)
                out["note_lines"].append(
                    "⚠️ 均值被少数票暴涨拉高、中位为负 → 多数票节前并不强，勿按均值追高（分化极大）")
            elif mean < -0.5:
                out["caution"] = min(1.0, abs(mean) / 3.0)
                out["pos_scale"] = round(max(0.5, 1.0 - out["caution"] * 0.4), 2)
                out["note_lines"].append(
                    "⚠️ 节前历史偏弱（均值%+.2f%%）→ 新开仓降档，仓位系数 %.2f，等节后确认再加"
                    % (mean, out["pos_scale"]))
            else:
                out["note_lines"].append("✅ 节前历史中性偏稳 → 按正常节奏，不额外加码")
        p1 = post.get("n1") or {}
        p5 = post.get("n5") or {}
        p10 = post.get("n10") or {}
        if p5.get("mean") is not None:
            out["note_lines"].append(
                "📈 节后：1日%+.2f%%（涨%.0f%%）｜5日%+.2f%%（涨%.0f%%）｜10日%+.2f%%（涨%.0f%%）→ 持股过节参考"
                % (p1.get("mean") or 0, p1.get("up_ratio") or 0, p5["mean"],
                   p5.get("up_ratio") or 0, p10.get("mean") or 0, p10.get("up_ratio") or 0))
            if p5["mean"] > 0.5 and (p10.get("mean") or 0) < 0:
                out["note_lines"].append(
                    "⏳ 节后反弹是**短窗口**：5日%+.2f%% 但10日%+.2f%% 转负 → 节后宜快进快出，别当中线持有"
                    % (p5["mean"], p10["mean"]))
        if pit.get("edge") is not None:
            e = pit["edge"]
            if e > 0.3:
                out["note_lines"].append(
                    "🕳 黄金坑**成立**：节前5日跌超%.0f%%的票 节后5日%+.2f%% vs 全样本%+.2f%%（+%.2fpp，n=%d）→ 跌深的票可优先"
                    % (pit.get("dip_th", -5), pit["dip_post5"]["mean"],
                       pit["all_post5"]["mean"], e, pit.get("dip_n") or 0))
            else:
                out["note_lines"].append(
                    "🕳 黄金坑**证伪**：节前5日跌超%.0f%%的票 节后5日%+.2f%% vs 全样本%+.2f%%（%.2fpp）→ 不要等深跌，优先强势票"
                    % (pit.get("dip_th", -5), pit["dip_post5"]["mean"],
                       pit["all_post5"]["mean"], e))
    elif w["phase"] == "holiday":
        out["note_lines"].append(
            "🏖 %s假期休市中（节前最后一日 %s / 节后首日 %s）"
            % (fest, w["last_pre"], w["post1"]))
    elif w["phase"] == "post":
        n_key = "n%d" % min(POST_NS, key=lambda n: abs(n - w["k"]))
        st = post.get(n_key) or {}
        if st.get("mean") is not None:
            out["note_lines"].append(
                "📅 %s后第%d个交易日｜历史节后%s日 均值%+.2f%% 中位%+.2f%% 上涨占比%.0f%%（n=%d）"
                % (fest, w["k"], n_key[1:], st["mean"], st.get("median") or 0,
                   st.get("up_ratio") or 0, st.get("n") or 0))
            if st["mean"] > 0.5 and (st.get("up_ratio") or 0) >= 55:
                out["note_lines"].append("✅ 节后历史偏强 → 可积极布局（止损纪律照常执行）")
    return out


def card(today=None):
    """推送卡片文本（pre8/pre9 情报追加；无窗口/无实证返回 []）。"""
    g = gate(today)
    if not g["note_lines"]:
        return []
    w = g["window"] or {}
    head = "📅 日历季节律 · %s" % (w.get("festival") or "—")
    return [head] + ["  " + s for s in g["note_lines"]]


def main():
    ap = argparse.ArgumentParser(description="A股日历/季节律（节假日效应）实证与闸门")
    ap.add_argument("--backtest", action="store_true", help="跑全历史回测并落盘")
    ap.add_argument("--years", default="", help="回测年份区间，如 2015-2026")
    ap.add_argument("--dip", type=float, default=-5.0, help="黄金坑阈值（节前5日跌幅%%）")
    ap.add_argument("--today", action="store_true", help="今天所处窗口 + 闸门建议")
    ap.add_argument("--card", action="store_true", help="推送卡片文本")
    ap.add_argument("--dipbins", action="store_true",
                    help="节前5日跌幅分档 → 节后表现（回答「节前大跌能不能入手」）")
    ap.add_argument("--festival", default="国庆",
                    help="--dipbins 针对的节日（默认国庆）")
    a = ap.parse_args()

    if a.dipbins:
        doc = dip_bins(festival=a.festival)
        meta = doc.pop("_meta", {})
        print("【%s】节前5日跌幅分档 → 节后表现（%s 年，%d 只，%d 样本）"
              % (meta.get("festival"), meta.get("years"),
                 meta.get("n_stocks", 0), meta.get("n_samples", 0)))
        for k, it in doc.items():
            print("\n  档位 %s（n=%d）" % (it.get("label", k), it.get("n", 0)))
            for n in POST_NS:
                s = it.get("post%d" % n)
                if s:
                    print("     节后%2d日: 中位%+.2f%% (均值%+.2f%%)  上涨占比%5.1f%%  n=%d"
                          % (n, s["median"], s["mean"], s["up_ratio"], s["n"]))
        return 0

    if a.backtest:
        years = None
        if a.years:
            y0, _, y1 = a.years.partition("-")
            years = list(range(int(y0), int(y1 or y0) + 1))
        doc = backtest(years=years, dip_th=a.dip)
        for name in FEST_ORDER:
            it = (doc.get("festivals") or {}).get(name) or {}
            if not it.get("n_events"):
                continue
            print("\n【%s】%d 次（%s）" % (name, it["n_events"], it.get("years")))
            for n in PRE_NS:
                s = (it.get("pre") or {}).get("n%d" % n)
                if s:
                    print("   节前%2d日: 均值%+.2f%% 中位%+.2f%% 下跌占比%5.1f%% n=%d"
                          % (n, s["mean"], s["median"], s["down_ratio"], s["n"]))
            for n in POST_NS:
                s = (it.get("post") or {}).get("n%d" % n)
                if s:
                    print("   节后%2d日: 均值%+.2f%% 中位%+.2f%% 上涨占比%5.1f%% n=%d"
                          % (n, s["mean"], s["median"], s["up_ratio"], s["n"]))
            p = it.get("pit")
            if p:
                print("   黄金坑(节前5日跌超%.0f%%): 节后5日 %+.2f%% vs 全样本 %+.2f%% → edge %+.2fpp (n=%d)"
                      % (p["dip_th"], p["dip_post5"]["mean"], p["all_post5"]["mean"],
                         p["edge"], p["dip_n"]))
        return 0

    if a.today or a.card:
        w = locate_window()
        print("今天 %s → %s" % (datetime.date.today(), w))
        for line in (card() if a.card else gate()["note_lines"]):
            print(line)
        if not w:
            print("（不在任何节日窗口内 / 交易日历不可用）")
        return 0

    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
