"""主力启动信号识别（参考 股票启动信号识别与案例复盘.md 四维共振框架）。

扫描池：kline_store 全池 ∪ ETF 持仓前10 ∪ AI精选 ∪ 自选。
四维共振打分（0-100）：
  · 技术面：横盘蓄势(均线粘合/低波动) + 低位 + 放量突破(平台/MA20/MA60) + 均线多头
           + MACD 金叉红柱 + 缩量回踩不破 + SSA 趋势向上
  · 资金面：主力在场 + OBV 上行/底背离 + 机构吸筹 + 主力阶段(BUILD/WASH/PULL)
           - 派发预警/主力出逃 扣分
  · 题材面（代理）：相对强度(个股20日 vs 上证20日) 板块配合的廉价代理
  · 基本面兜底：PE静/净利同比/ROE（腾讯 qt.gtimg + 东财业绩；网络可达，拉取失败降级中性）
  · 真实板块共振：行业→个股映射 + 板块主力净流入/20日动量（data/_industry_leader_map.json）
标准操作流程（md 五/八节）：底部缩量 → 异动倍量 → 回踩不破 → 二次放量；高位爆量先视为风险。

用法：
  python smalltools/_launch_signal.py --scan [--top 20] [--threshold 40]   # 实时基本面+板块共振闸门
  python smalltools/_launch_signal.py --backtest [--threshold 50] [--step 15] [--limit 150]  # 仅技术内核(历史基本面/板块离线不可得)
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

import _technicals as T
import _vp as VP
import _ssa as SSA
import _main_force as MF

try:
    from _chip_dist import compute as chip_compute
except Exception:
    chip_compute = None

try:
    from _kline_store import load_store
except Exception:
    load_store = None


# ───────────────────────── 候选池 ─────────────────────────
def _load_kline():
    if load_store is None:
        return {}
    try:
        return load_store()
    except Exception as e:  # noqa
        print("kline_store 加载失败:", e)
        return {}


def load_universe():
    """返回 (codes:set, store:dict)。"""
    store = _load_kline()
    codes = set(store.keys())

    # ETF 持仓前10
    for p in ("data/_etf_holdings.json",):
        try:
            with open(p, encoding="utf-8") as f:
                etf = json.load(f)
            for v in (etf.values() if isinstance(etf, dict) else etf):
                if not isinstance(v, dict):
                    continue
                for h in (v.get("holdings") or [])[:10]:
                    c = h.get("code") or h.get("stockCode") or h.get("symbol")
                    if c:
                        codes.add(str(c))
        except Exception:
            pass

    # AI精选（实盘 ledger / APK 同步归档）
    for p in (
        "data/selection_records/引擎实盘/_pick_ledger.jsonl",
        "data/apk_picks/orders.jsonl",
        "data/_ai_selected.jsonl",
    ):
        try:
            with open(p, encoding="utf-8") as f:
                for line in f:
                    try:
                        o = json.loads(line)
                        c = o.get("stock_code") or o.get("code") or o.get("stockCode")
                        if c:
                            codes.add(str(c))
                    except Exception:
                        pass
        except Exception:
            pass

    # 自选
    for p in ("data/_watchlist.json", "data/selection_records/watchlist.jsonl"):
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
                for c in (d if isinstance(d, list) else d.get("codes", [])):
                    codes.add(str(c))
        except Exception:
            pass

    # 裸代码(600176) → store 的 secid 键(sh600176)，让 ETF/AI精选/自选 真正并入池
    if store:
        key_bare = {}
        for k in store.keys():
            bare = "".join(ch for ch in k if ch.isdigit())
            if bare:
                key_bare[bare] = k
        codes = {key_bare.get(c, c) for c in codes}
    return codes, store


def snaps_of(store, code, asof=None, maxn=260):
    rec = store.get(code) or {}
    snaps = rec.get("snaps") if isinstance(rec, dict) else rec
    if not isinstance(snaps, list):
        snaps = []
    if asof:
        snaps = [s for s in snaps if s.get("date", "") <= asof]
    return snaps[-maxn:]


def closes(snaps):
    return [float(s.get("close") or 0) for s in snaps]


def vols(snaps):
    return [float(s.get("volume") or 0) for s in snaps]


# ───────────────────────── 指标辅助 ─────────────────────────
def _ma(vals, n):
    return sum(vals[-n:]) / n if len(vals) >= n else None


def macd(cl):
    if len(cl) < 27:
        return None
    ema12 = T._ema_series(cl, 12)
    ema26 = T._ema_series(cl, 26)
    dif = [a - b for a, b in zip(ema12, ema26)]
    dea = T._ema_series(dif, 9)
    hist = [(d - e) * 2 for d, e in zip(dif, dea)]
    return dif, dea, hist


# ───────────────────────── 基本面 / 板块数据 ─────────────────────────
def load_industry_map():
    """读 data/_industry_leader_map.json → (个股→行业track, 行业→{主力净流入,20日动量})。
    用于「真实板块共振」：板块资金进场+梯队完整才协同启动。"""
    s2s, sflow = {}, {}
    p = "data/_industry_leader_map.json"
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        for sec in data.get("sectors", []):
            track = sec.get("track") or sec.get("board")
            rank = sec.get("rank") or {}
            sflow[track] = {"main_yi": rank.get("main_yi"), "chg20_pct": rank.get("chg20_pct")}
            for ld in sec.get("core_leaders", []):
                if ld.get("secid"):
                    s2s[ld["secid"]] = track
    except Exception as e:  # noqa
        print("行业映射加载失败(板块共振降级):", e)
    return s2s, sflow


def fundamentals_of(codes):
    """批量拉基本面：腾讯 PE静/PB/市值（可达）+ 东财 营收%/净利%/ROE（可能墙，降级）。
    返回 {secid: {pe,pb,mcap,ystz,sjltz,roe,peg}}。网络失败时返回 {}（调用方降级中性）。"""
    out = {}
    bares = ["".join(ch for ch in c if ch.isdigit()) for c in codes]
    try:
        import _sector_quote as SQ
        qq = SQ.quotes([(c, "", "") for c in codes])
        for secid, q in (qq or {}).items():
            out[secid] = {"pe": q.get("pe_static"), "pb": q.get("pb"), "mcap": q.get("mcap_yi")}
    except Exception as e:  # noqa
        print("基本面(腾讯)拉取失败，降级中性:", e)
    try:
        import _board_peg_report as BP
        perf = BP.em_perf_map(need_codes=[b for b in bares if b])
        for secid in list(out.keys()):
            bare = "".join(ch for ch in secid if ch.isdigit())
            pf = (perf or {}).get(bare) or {}
            out[secid].update({"ystz": pf.get("ystz"), "sjltz": pf.get("sjltz"), "roe": pf.get("roe")})
    except Exception as e:  # noqa
        print("基本面(东财业绩)拉取失败，降级中性:", e)
    for f in out.values():
        pe, ystz = f.get("pe"), f.get("ystz")
        peg = (pe / ystz) if (pe and pe > 0 and ystz and ystz > 0 and pe / ystz <= 50) else None
        f["peg"] = round(peg, 2) if peg is not None else None
    return out


# ───────────────────────── 启动打分 ─────────────────────────
DEFAULT_CFG = dict(
    pos_low=14, pos_mid=6, pos_high=-8,
    squeeze=12,
    breakout=18, breakout_only=8, high_breakout_pen=-6,
    ma_bull=8,
    macd_cross=12, macd_bar=6, macd_pos=3,
    pullback=6,
    ssa=4,
    mf_presence=10, mf_presence_pen=-10,
    obv=6, obv_div=6,
    acc=6,
    mf_stage=8, mf_dump=-12,
    dist_warn=-8,
    rel_up=6, rel_down=-4,
    # 基本面兜底（md：亏损题材脉冲=陷阱；真启动须盈利正增+ROE；高估值警惕）
    fund_quality=12, fund_roe=4, fund_slow=-3, fund_overval=-8, fund_trap=-14,
    # 真实板块共振（板块主力净流入>0 且 20日动量>0 = 梯队完整资金进场）
    sector_hot=10, sector_cold=-8,
    # 「四维共振」闸：技术面/资金面各自累计分需同时过闸，避免单维度误触发
    gate_tech=16, gate_cap=12,
)


def launch_score(snaps, code=None, idx_closes=None, cfg=DEFAULT_CFG, fund=None, sector_map=None):
    """返回 (score 0-100, subs:dict, label)。snaps 旧→新。
    cfg 可覆盖各维度权重；tech/cap 分别累计技术面/资金面得分，用于「四维共振」闸。
    fund: 该票基本面 dict（腾讯/东财，见 fundamentals_of）；sector_map: (个股→行业, 行业→资金动量)。"""
    if len(snaps) < 60:
        return 0, {}, "数据不足"
    c = closes(snaps)
    v = vols(snaps)
    subs = {}
    score = 0
    tech = 0
    cap = 0

    # —— 位置（低位优先，高位警惕） ——  md：高位爆量先视为风险，低位突破才讨论启动
    pos = VP.position_of(snaps, 60)
    subs["position"] = pos
    if pos == "low":
        score += cfg["pos_low"]; tech += cfg["pos_low"]
    elif pos == "mid":
        score += cfg["pos_mid"]; tech += cfg["pos_mid"]
    else:  # high：高位警惕，突破易为派发
        score += cfg["pos_high"]; tech += cfg["pos_high"]

    # —— 横盘蓄势（均线粘合） ——
    try:
        squeeze = T._ma_squeeze(c)
        subs["ma_squeeze"] = bool(squeeze)
        if squeeze:
            score += cfg["squeeze"]; tech += cfg["squeeze"]
    except Exception:
        pass

    # —— 放量突破（量比 + 突破 MA20/MA60/平台） ——
    # 仅低位/中位突破给正分；高位突破视为风险（尤其爆量）。
    vr = T.volume_ratio_of(snaps, 5)
    subs["vol_ratio"] = round(vr, 2) if vr else None
    ma20, ma60 = _ma(c, 20), _ma(c, 60)
    breakout = False
    if ma20 and ma60 and c[-1] > ma20 > ma60:
        breakout = True
    if c[-1] >= max(c[-60:]) * 0.99:  # 创近60日新高
        breakout = True
    if vr and vr >= 1.5 and breakout:
        if pos != "high":
            score += cfg["breakout"]; tech += cfg["breakout"]
            subs["breakout"] = "放量突破"
        else:
            score += cfg["high_breakout_pen"]
            subs["breakout"] = "高位爆量(风险)"
    elif breakout and pos != "high":
        score += cfg["breakout_only"]; tech += cfg["breakout_only"]

    # —— 均线多头 ——
    if ma20 and ma60 and ma20 > ma60 and c[-1] > ma20:
        score += cfg["ma_bull"]; tech += cfg["ma_bull"]
        subs["ma_bull"] = True

    # —— MACD 金叉红柱 / 红柱放大 ——
    m = macd(c)
    if m:
        dif, dea, hist = m
        cross = dif[-2] <= dea[-2] and dif[-1] > dea[-1]
        if cross and hist[-1] > 0:
            score += cfg["macd_cross"]; tech += cfg["macd_cross"]
            subs["macd"] = "金叉红柱"
        elif hist[-1] > 0 and hist[-1] >= hist[-2]:
            score += cfg["macd_bar"]; tech += cfg["macd_bar"]
            subs["macd"] = "红柱放大"
        elif hist[-1] > 0:
            score += cfg["macd_pos"]; tech += cfg["macd_pos"]

    # —— 缩量回踩不破（突破后近5日量缩且价在 MA20 上；仅低位/中位有效） ——
    if len(v) >= 10 and ma20 and pos != "high":
        recent_vol = sum(v[-5:]) / 5
        prev_vol = sum(v[-10:-5]) / 5
        if prev_vol > 0 and recent_vol <= prev_vol * 1.1 and c[-1] >= ma20 * 0.97:
            score += cfg["pullback"]; tech += cfg["pullback"]
            subs["pullback"] = "缩量不破"

    # —— SSA 日线趋势 ——
    try:
        _, direction = SSA.ssa_trend(c[-120:], lag=20)
        if direction == "up":
            score += cfg["ssa"]; tech += cfg["ssa"]
            subs["ssa"] = "up"
    except Exception:
        pass

    # —— 资金面：主力在场 ——
    chip = None
    if chip_compute:
        try:
            chip = chip_compute(snaps[-120:])
        except Exception:
            chip = None
    try:
        mp = VP.main_force_presence(snaps, chip=chip)
        verdict = mp.get("verdict") or ""
        subs["main_force"] = verdict
        if "在场" in verdict or "吸" in verdict:
            score += cfg["mf_presence"]; cap += cfg["mf_presence"]
        elif "已走" in verdict or "派发" in verdict:
            score += cfg["mf_presence_pen"]; cap += cfg["mf_presence_pen"]
    except Exception:
        pass

    # —— 资金面：OBV ——
    try:
        obv = VP.obv_series(snaps)
        if obv and len(obv) > 20 and obv[-1] > obv[-20]:
            score += cfg["obv"]; cap += cfg["obv"]
            subs["obv"] = "up"
        od = VP.obv_divergence(snaps, 20)
        if od == "bottom":
            score += cfg["obv_div"]; cap += cfg["obv_div"]
            subs["obv_div"] = "底背离"
    except Exception:
        pass

    # —— 资金面：机构吸筹 ——
    try:
        acc = VP.institutional_accumulation(snaps)
        av = acc.get("verdict") or ""
        if "吸" in av or "建" in av:
            score += cfg["acc"]; cap += cfg["acc"]
            subs["acc"] = av
    except Exception:
        pass

    # —— 资金面：主力阶段 ——
    try:
        d = MF.detect(snaps, chip=chip)
        stage = d.get("stage")
        subs["mf_stage"] = stage
        if stage in ("BUILD", "WASH", "PULL"):
            score += cfg["mf_stage"]; cap += cfg["mf_stage"]
        if stage == "DUMP":
            score += cfg["mf_dump"]; cap += cfg["mf_dump"]
    except Exception:
        pass

    # —— 派发预警（高位派发=风险） ——
    try:
        warns = VP.distribution_warning(snaps)
        if warns:
            score += cfg["dist_warn"]; cap += cfg["dist_warn"]
            subs["dist_warn"] = warns
    except Exception:
        pass

    # —— 题材面（代理）：相对强度 vs 上证 ——
    if idx_closes and len(idx_closes) == len(c) and len(c) >= 60:
        bc, bi = c[-60], idx_closes[-60]
        if bc > 0 and bi > 0:
            rs = (c[-1] / bc - 1) - (idx_closes[-1] / bi - 1)
            subs["rel_strength"] = round(rs, 3)
            if rs > 0.05:
                score += cfg["rel_up"]; cap += cfg["rel_up"]
            elif rs < -0.05:
                score += cfg["rel_down"]

    # —— 基本面兜底（md：亏损题材脉冲=陷阱；真启动须盈利正增+ROE；高估值警惕）——
    if fund:
        pe = fund.get("pe"); sjltz = fund.get("sjltz"); roe = fund.get("roe")
        ftag = []
        if pe is not None and pe > 0:
            if sjltz is not None and sjltz > 0:
                score += cfg["fund_quality"]; ftag.append("盈利正增")
                if roe is not None and roe >= 15:
                    score += cfg["fund_roe"]; ftag.append("ROE≥15")
                if pe > 80:
                    score += cfg["fund_overval"]; ftag.append("高估值")
            else:
                score += cfg["fund_slow"]; ftag.append("盈利减速")
        else:
            score += cfg["fund_trap"]; ftag.append("亏损/微利(陷阱)")
        subs["fund"] = "·".join(ftag) if ftag else "—"
        subs["pe"] = pe; subs["sjltz"] = sjltz; subs["roe"] = roe; subs["peg"] = fund.get("peg")

    # —— 真实板块共振（行业→个股映射 + 板块主力净流入/20日动量）——
    if sector_map:
        s2s, sflow = sector_map
        sec = s2s.get(code) if code else None
        sinfo = sflow.get(sec) if sec else None
        if sinfo is not None:
            main_yi = sinfo.get("main_yi") or 0
            chg20 = sinfo.get("chg20_pct") or 0
            if main_yi > 0 and chg20 > 0:
                score += cfg["sector_hot"]
                subs["sector"] = f"{sec}↑(净{main_yi:.0f}亿/+{chg20:.0f}%)"
            elif main_yi < 0 or chg20 < 0:
                score += cfg["sector_cold"]
                subs["sector"] = f"{sec}↓"
        elif sec:
            subs["sector"] = sec
        else:
            subs["sector"] = "—"

    # —— 纪律执行 profile（md：低位质量+共振=真启动，可回踩介入；题材陷阱=仅超短紧止损）——
    _resonant = (tech >= cfg["gate_tech"]) and (cap >= cfg["gate_cap"])
    fund_tag = subs.get("fund") or ""
    trap = fund_tag.find("陷阱") >= 0
    weak = fund_tag.find("盈利减速") >= 0 or fund_tag.find("高估值") >= 0
    if trap:
        subs["profile"] = "⚠题材脉冲·仅超短·紧止损-3%·忌格局"
    elif _resonant and (subs.get("sector") or "").find("↑") >= 0 and not weak:
        subs["profile"] = "✓真启动·回踩不破介入·止损-5%·做T降成本"
    elif _resonant and not weak:
        subs["profile"] = "✓共振·等回踩确认·止损-5%"
    elif _resonant and weak:
        subs["profile"] = "✓共振但基本面走弱·轻仓·止损-4%"
    else:
        subs["profile"] = "·蓄势观察·不追高"

    score = max(0, min(100, score))
    resonant = (tech >= cfg["gate_tech"]) and (cap >= cfg["gate_cap"])
    subs["tech_pts"] = tech
    subs["cap_pts"] = cap
    subs["resonant"] = resonant
    label = "🚀 启动共振" if (score >= 60 and resonant) else ("🔍 蓄势" if score >= 40 else "—")
    return score, subs, label


# ───────────────────────── 扫描 / 回测 ─────────────────────────
def scan(top=20, threshold=40):
    codes, store = load_universe()
    idx_full = snaps_of(store, "sh000001", maxn=999999)
    idx_c = closes(idx_full)
    # 第一遍：纯技术内核打分（离线），筛出入围候选，避免对全池拉网络基本面
    pre = []
    for code in codes:
        snaps = snaps_of(store, code, maxn=260)
        if len(snaps) < 60:
            continue
        c = closes(snaps)
        n = min(len(c), len(idx_c))
        ic = idx_c[-n:]
        sc, subs, label = launch_score(snaps, code=code, idx_closes=ic)
        if sc >= threshold:
            pre.append((sc, code, label, subs, snaps, ic))
    pre.sort(reverse=True)
    cand = pre[:60]
    if not cand:
        return []
    # 第二遍：仅对入围候选补 基本面兜底 + 真实板块共振（网络/文件，失败降级中性）
    fund_map = fundamentals_of([c for _, c, _, _, _, _ in cand])
    s2s, sflow = load_industry_map()
    sector_map = (s2s, sflow)
    rows = []
    for sc, code, label, subs0, snaps, ic in cand:
        sc2, subs, label2 = launch_score(
            snaps, code=code, idx_closes=ic, fund=fund_map.get(code), sector_map=sector_map)
        rows.append((sc2, code, label2, subs))
    rows.sort(reverse=True)
    return rows[:top]


def _fwd_ret(full, ai, fwd):
    if ai + fwd >= len(full):
        return None
    p0 = float(full[ai].get("close") or 0)
    p1 = float(full[ai + fwd].get("close") or 0)
    if p0 <= 0:
        return None
    return (p1 / p0 - 1) * 100


def _collect(codes, store, step=15, fwds=(5, 10, 20), max_asof=80, cfg=DEFAULT_CFG):
    """一次性采集各 asof 窗口的 (score, resonant, 前向收益)，供 sweep 即时遍历阈值/共振。"""
    idx_full = snaps_of(store, "sh000001", maxn=999999)
    idx_c = closes(idx_full)
    rows = []
    for code in codes:
        rec = store.get(code) or {}
        full = rec.get("snaps") if isinstance(rec, dict) else rec
        if not isinstance(full, list) or len(full) < 80:
            continue
        c = closes(full)
        n = min(len(c), len(idx_c))
        cc, ic = c[-n:], idx_c[-n:]
        cnt = 0
        for ai in range(60, n - step, step):
            if cnt >= max_asof:
                break
            cnt += 1
            sc, subs, _ = launch_score(full[: ai + 1], idx_closes=ic[: ai + 1], cfg=cfg)
            rec_ = {"sc": sc, "res": subs.get("resonant", False)}
            ok = True
            for f in fwds:
                fr = _fwd_ret(full, ai, f)
                if fr is None:
                    ok = False
                    break
                rec_[f] = fr
            if ok:
                rows.append(rec_)
    return rows


def _evaluate(rows, threshold, resonance, fwds=(5, 10, 20)):
    out = {f: {"sig": [], "base": []} for f in fwds}
    for r in rows:
        fire = r["sc"] >= threshold and (not resonance or r["res"])
        for f in fwds:
            out[f]["base"].append(r[f])
            if fire:
                out[f]["sig"].append(r[f])
    summary = {}
    for f in fwds:
        sig = out[f]["sig"]
        base = out[f]["base"]
        summary[f] = {
            "n_sig": len(sig),
            "sig_mean%": round(sum(sig) / len(sig), 2) if sig else None,
            "sig_win%": round(sum(1 for x in sig if x > 0) / len(sig) * 100, 1) if sig else None,
            "base_mean%": round(sum(base) / len(base), 2) if base else None,
            "base_win%": round(sum(1 for x in base if x > 0) / len(base) * 100, 1) if base else None,
        }
    return summary


def backtest(codes, store, threshold=50, step=15, fwds=(5, 10, 20), max_asof=80,
             cfg=DEFAULT_CFG, resonance=True):
    rows = _collect(codes, store, step=step, fwds=fwds, max_asof=max_asof, cfg=cfg)
    return _evaluate(rows, threshold, resonance, fwds=fwds)


def sweep(codes, store, step=15, thresholds=(45, 50, 55, 60),
          resonances=(False, True), cfg=DEFAULT_CFG):
    """一次采集后即时遍历 阈值×共振 组合，对比各持有期前向收益（sig vs base）。"""
    rows = _collect(codes, store, step=step, cfg=cfg)
    print(f"collected {len(rows)} asof-windows")
    print("thr reso | 5d(sig/base) | 10d(sig/base) | 20d(sig/base) | n_sig")
    for thr in thresholds:
        for reso in resonances:
            s = _evaluate(rows, thr, reso)
            cells = []
            for f in (5, 10, 20):
                d = s[f]
                cells.append(f'{d["sig_mean%"]}/{d["base_mean%"]}')
            print(f'{thr:3d} {"Y" if reso else "N":3s} | ' + " | ".join(cells)
                  + f' | {s[10]["n_sig"]}')


def main():
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--scan", action="store_true")
    ap.add_argument("--backtest", action="store_true")
    ap.add_argument("--sweep", action="store_true")
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--threshold", type=int, default=40)
    ap.add_argument("--step", type=int, default=15)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--resonance", dest="resonance", action="store_true", default=None)
    ap.add_argument("--no-resonance", dest="resonance", action="store_false")
    args = ap.parse_args()

    resonance = args.resonance if args.resonance is not None else True

    if args.sweep:
        codes, store = load_universe()
        cl = list(codes)
        if args.limit:
            cl = cl[: args.limit]
        print(f"扫描候选 {len(cl)} 只 …")
        sweep(cl, store, step=args.step)
        return

    if args.backtest:
        codes, store = load_universe()
        cl = list(codes)
        if args.limit:
            cl = cl[: args.limit]
        print(f"回测候选 {len(cl)} 只 …")
        summ = backtest(cl, store, threshold=args.threshold, step=args.step, resonance=resonance)
        print(json.dumps(summ, ensure_ascii=False, indent=2))
        return

    rows = scan(top=args.top, threshold=args.threshold)
    if not rows:
        print("无达到阈值的启动信号（threshold=%d）" % args.threshold)
        return
    print(f"{'分':>3} 代码      标签          纪律profile")
    skip = {"tech_pts", "cap_pts", "resonant", "fund", "sector", "profile"}
    for sc, code, label, subs in rows:
        profile = subs.get("profile", "")
        sector = subs.get("sector", "") or "—"
        pe = subs.get("pe"); peg = subs.get("peg")
        fin = (subs.get("fund", "") or "—")
        if pe is not None:
            fin += f"  PE={pe}" + (f" PEG={peg}" if peg is not None else "")
        detail = " ".join(f"{k}={v}" for k, v in subs.items()
                          if k not in skip and v not in (None, "", False))
        print(f"{sc:3d} {code:<10} {label:<10} {profile}")
        print(f"    └ 板块: {sector}  | 基本面: {fin}")
        if detail:
            print(f"    └ {detail}")


if __name__ == "__main__":
    main()
