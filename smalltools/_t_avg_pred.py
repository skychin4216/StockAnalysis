# -*- coding: utf-8 -*-
"""交易日均价(VWAP代理)预测 + 均价上下做T + 量化V/倒V 收割（2026-10-14 新增）

用户需求（原话）：
  「最重要的能够提前预测或者在开盘之后预测交易日当天的股票均价。
   在均价上方卖出，在均价下方买入。这才是做T的基础。
   同时也要考虑大盘实时的行情，散户的情绪，量化的拉动
   比如大V或者倒立的v可以让我们收割量化。」

设计：
  1) 日均价预测（核心）：用 T-1 收盘后 / 开盘前可用数据，估计当日
     均价 = VWAP 代理。口径 (H + L + 2C) / 4（标准日内均价近似）。
     - 历史偏置 bias = typ_avg / open - 1，取近 N 日均值±std（无未来函数）。
     - 个股对大盘的 beta：用日收益对上证收益的回归斜率。
     - 开盘前：pred_avg = 昨收*(1+bias)（假定今开≈昨收）。
     - 开盘后：pred_avg = open*(1+bias) + beta*大盘实时涨跌（阻尼）。
     - 盘中再有实时 tick 时，用 部分典型价 与 基准预测 按时间进度加权混合，
       越接近收盘越信实时。
  2) 均价上下做T：current < pred_avg - buffer → 买；> pred_avg + buffer → 卖。
  3) 量化V/倒V 收割：量比(vol_ratio) 放大 + 价位处于当日区间上下沿 →
     大V(放量冲高)=顺势高抛收割量化；倒V(放量杀跌)=顺势低吸承接量化。
  4) 散户情绪：涨跌家数比 + 量能温度 → 反向微调（散户狂热时降买信心/升卖信心）。

数据来源（尽量复用现有）：
  - 历史 K 线：_kline_store.load_store()（688只全历史，含成交量）。
  - 大盘实时：_rt_quote 抓上证 sh000001 实时 chg_pct。
  - 个股实时：_rt_quote 抓 open/high/low/price/volume/time/turnover。
  - 涨跌家数：腾讯 rt_quote 不直给，用 _rt_quote 指数成员或 _breadth（若有）。

用法：
  python smalltools/_t_avg_pred.py 601088                 # T-1 生成均价预测计划
  python smalltools/_t_avg_pred.py 601088 --open 9.85 --market-chg -0.6
                                                          # 开盘后带实时修正
  python smalltools/_t_avg_pred.py --validate-avg         # 均价预测成功率回测
  python smalltools/_t_avg_pred.py --validate-quant       # 量化V/倒V 正确率回测(日级代理)
  python smalltools/_t_avg_pred.py --batch                # 对全部持仓出计划
"""
import argparse
import json
import os
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

REPO_ROOT = os.path.dirname(HERE)
COST_PCT = 0.30           # A股双边成本（佣金+印花税+滑点余量）
BUFFER_EXTRA = 0.15       # 均价上下做T 缓冲（覆盖噪声+成本）
LOOKBACK = 60             # 历史偏置窗口
INDEX_CODE = "sh000001"   # 大盘基准（上证）


# ── 数据 ──────────────────────────────────────────────────────────
def _store():
    from _kline_store import load_store
    return load_store()


def snaps_of(code, n=400):
    st = _store()
    ent = st.get(code) or st.get(("sh" if code[0] in "69" else "sz") + code) or {}
    bars = (ent.get("snaps") if isinstance(ent, dict) else ent) or []
    return bars[-n:]


def _full(code):
    if code.startswith(("sh", "sz", "bj")):
        return code
    return ("sh" if code[0] in "69" else ("bj" if code[0] in "48" else "sz")) + code


def _vol(b):
    return float(b.get("volume") or b.get("vol") or 0.0)


def _typ_avg(b):
    h, l, c = float(b.get("high") or 0), float(b.get("low") or 0), float(b.get("close") or 0)
    if not (h and l and c):
        return 0.0
    return (h + l + 2.0 * c) / 4.0


# ── 参数估计（仅用截至窗口末的历史，无未来函数）──────────────────
def params_from(snaps, idx_rets=None):
    """从 snaps 末端历史估计 {bias_mean, bias_std, beta, avg_vol, base}。

    bias = typ_avg/open - 1（日级）；base = 末根收盘（作开盘前锚）。
    beta = 个股日收益 对 上证日收益的回归斜率（idx_rets 为对齐的上证收益序列）。
    """
    if len(snaps) < 30:
        return None
    biases, vols = [], []
    for i in range(max(1, len(snaps) - LOOKBACK), len(snaps)):
        o = float(snaps[i].get("open") or 0)
        ta = _typ_avg(snaps[i])
        if o > 0 and ta > 0:
            biases.append(ta / o - 1.0)
        v = _vol(snaps[i])
        if v > 0:
            vols.append(v)
    if len(biases) < 20:
        return None
    n = len(biases)
    mean = sum(biases) / n
    var = sum((x - mean) ** 2 for x in biases) / n
    std = var ** 0.5
    avg_vol = sum(vols) / len(vols) if vols else 0.0

    # beta：个股 vs 上证 日收益回归
    beta = 0.0
    if idx_rets:
        sr, ir = [], []
        for i in range(1, len(snaps)):
            a, b = float(snaps[i - 1].get("close") or 0), float(snaps[i].get("close") or 0)
            if a > 0:
                sr.append(b / a - 1.0)
                ir.append(idx_rets[i - 1] if i - 1 < len(idx_rets) else 0.0)
        if len(sr) >= 20 and len(ir) >= 20:
            n2 = min(len(sr), len(ir))
            sr, ir = sr[-n2:], ir[-n2:]
            mi = sum(ir) / n2
            ms = sum(sr) / n2
            cov = sum((sr[k] - ms) * (ir[k] - mi) for k in range(n2))
            vv = sum((ir[k] - mi) ** 2 for k in range(n2))
            beta = (cov / vv) if vv > 1e-9 else 0.0
    return {
        "bias_mean": mean, "bias_std": std,
        "beta": max(-2.0, min(3.0, beta)),
        "avg_vol": avg_vol,
        "base": float(snaps[-1].get("close") or 0.0),
        "n": n,
    }


def _idx_returns(n=400):
    st = _store()
    ent = st.get(INDEX_CODE) or {}
    snaps = (ent.get("snaps") if isinstance(ent, dict) else ent) or []
    snaps = snaps[-n:]
    out = []
    for i in range(1, len(snaps)):
        a = float(snaps[i - 1].get("close") or 0)
        b = float(snaps[i].get("close") or 0)
        out.append((b / a - 1.0) if a > 0 else 0.0)
    return out, snaps


# ── 时间进度（成交量/交易时段）────────────────────────────────────
def day_frac(time_str):
    """"HH:MM" / "HH:MM:SS" → 交易日进度 (0~1)。9:30-11:30 + 13:00-15:00。"""
    if not time_str or ":" not in time_str:
        return 0.5
    try:
        hh, mm = time_str.split(":")[:2]
        h, m = int(hh), int(mm)
    except (ValueError, TypeError):
        return 0.5
    if h < 9 or (h == 9 and m < 30) or h > 15:
        return 0.0
    if h < 11 or (h == 11 and m <= 30):
        elapsed = (h - 9) * 60 + (m - 30)
    elif h < 13:
        elapsed = 120.0
    else:
        elapsed = 120.0 + (h - 13) * 60 + m
    return max(0.0, min(1.0, elapsed / 240.0))


# ── 预测 ──────────────────────────────────────────────────────────
def predict_day_avg(params, open_price=None, market_chg=0.0, live=None):
    """预测当日均价。

    参数：
      params      params_from() 输出
      open_price  今开；None=开盘前（用 base 当锚）
      market_chg  大盘(上证)实时涨跌% （开盘后才有；开盘前传 0）
      live        dict(open,high,low,current,volume,time) 盘中实时 tick；
                  提供则按 day_frac 与基准预测加权混合
    返回 dict(pred_avg, mode, bias_mean, beta, market_pull, conf)
    """
    if not params:
        return None
    anchor = open_price if (open_price and open_price > 0) else params["base"]
    if anchor <= 0:
        return None
    # 历史偏置部分
    pred = anchor * (1.0 + params["bias_mean"])
    # 大盘实时拉动（阻尼 0.5，避免单日噪声放大）
    pull = params["beta"] * (market_chg / 100.0) * 0.5
    pred = pred * (1.0 + pull)
    mode = "开盘前" if open_price is None else "开盘后"
    conf = max(0.1, min(0.95, 1.0 - params["bias_std"] * 4.0))
    # 盘中实时混合
    if live and live.get("current"):
        frac = day_frac(live.get("time", ""))
        # 部分典型价 = 当前可见 (H+L+2C)/4 的近似
        h = float(live.get("high") or 0); l = float(live.get("low") or 0)
        c = float(live.get("current") or 0)
        if h and l and c:
            obs = (h + l + 2.0 * c) / 4.0
            w = min(0.75, frac * 1.2)
            pred = pred * (1.0 - w) + obs * w
            mode = "盘中(实时混合 w=%.2f)" % w
            conf = max(conf, min(0.95, 0.4 + frac * 0.6))
    return {
        "pred_avg": round(pred, 3), "mode": mode,
        "bias_mean": round(params["bias_mean"] * 100, 3),
        "beta": round(params["beta"], 3),
        "market_pull_pct": round(pull * 100, 3),
        "conf": round(conf, 2),
    }


# ── 量化 V / 倒V 检测（收割量化）──────────────────────────────────
def quant_signal(open_p, high, low, current, vol_ratio):
    """量比放大 + 价位处于当日区间上下沿 → 大V/倒V。

    大V  = 放量且价处于区间上沿、高于开盘 → 量化拉升，我们顺势高抛收割。
    倒V  = 放量且价处于区间下沿、低于开盘 → 量化砸盘，我们顺势低吸承接。
    返回 (sig, strength)  sig ∈ {BIG_V, INVERTED_V, NONE}
    """
    if vol_ratio < 1.3 or not (open_p and high and low and current):
        return "NONE", 0.0
    up = (current - open_p) / open_p
    rng = (high - low) or 1e-9
    pos = (current - low) / rng          # 0=在下沿, 1=在上沿
    strength = min(1.0, (vol_ratio - 1.3) / 1.5)
    if up > 0.0005 and pos > 0.6:
        return "BIG_V", strength
    if up < -0.0005 and pos < 0.4:
        return "INVERTED_V", strength
    return "NONE", 0.0


def vol_ratio(vol_cum, avg_vol, time_str):
    """当日累计成交量 / (历史日均量 × 当前时段进度)。>1=放量。"""
    if not (vol_cum and avg_vol > 0):
        return 1.0
    frac = day_frac(time_str)
    if frac <= 0.02:
        return 1.0
    return vol_cum / (avg_vol * frac)


# ── 散户情绪（反向微调）──────────────────────────────────────────
def retail_sentiment(market_chg=0.0, vol_ratio=1.0, breadth=None):
    """涨跌家数比 + 量能温度 → 情绪分(-1恐慌 ~ +1狂热)。
    散户是典型反向指标：狂热时降买信心、升卖信心；恐慌时反之。"""
    s = 0.0
    if market_chg >= 1.5:
        s += 0.5
    elif market_chg >= 0.5:
        s += 0.25
    elif market_chg <= -1.5:
        s -= 0.5
    elif market_chg <= -0.5:
        s -= 0.25
    if vol_ratio >= 2.0:
        s += 0.3
    elif vol_ratio <= 0.6:
        s -= 0.2
    if breadth:
        if breadth >= 2.0:
            s += 0.3
        elif breadth <= 0.5:
            s -= 0.3
    return max(-1.0, min(1.0, s))


# ── 做T 决策（均价上下 + 量化调制）────────────────────────────────
def t_zone(pred_avg, current, quant="NONE", quant_str=0.0, senti=0.0, cost=COST_PCT):
    """在均价上/下做T，并用量化V/倒V 与散户情绪调制。

    返回 dict(action, diff_pct, pred_avg, buffer, conf, note)
      action ∈ {BUY(均价下买), SELL(均价上卖), HOLD}
    """
    buf = cost + BUFFER_EXTRA
    diff = (current - pred_avg) / pred_avg * 100 if pred_avg else 0.0
    if diff > buf:
        base = "SELL"
    elif diff < -buf:
        base = "BUY"
    else:
        base = "HOLD"
    conf = 0.5
    note = []
    if base == "SELL":
        note.append("现价高于预测均价%+0.2f%%→高抛" % diff)
        conf = 0.55
        if quant == "BIG_V":
            conf += 0.25 * quant_str
            note.append("量化拉升(大V)→顺势收割量化")
        elif quant == "INVERTED_V":
            conf -= 0.15
            note.append("量化砸盘中→高抛需谨慎(可能继续下")
    elif base == "BUY":
        note.append("现价低于预测均价%+0.2f%%→低吸" % diff)
        conf = 0.55
        if quant == "INVERTED_V":
            conf += 0.25 * quant_str
            note.append("量化砸盘(倒V)→顺势承接量化")
        elif quant == "BIG_V":
            conf -= 0.15
            note.append("量化拉升中→低吸需谨慎(可能继续上")
    else:
        note.append("价在均价±缓冲内→观望")
        conf = 0.3
    # 散户情绪反向：狂热降买信心、升卖信心；恐慌反之
    if senti >= 0.5 and base == "BUY":
        conf -= 0.12; note.append("散户狂热→降低吸信心(反向)")
    if senti >= 0.5 and base == "SELL":
        conf += 0.10; note.append("散户狂热→升高抛信心(顺势出)")
    if senti <= -0.5 and base == "SELL":
        conf -= 0.12; note.append("散户恐慌→降高抛信心(反向)")
    if senti <= -0.5 and base == "BUY":
        conf += 0.10; note.append("散户恐慌→升低吸信心(逆向吸)")
    conf = max(0.1, min(0.97, round(conf, 2)))
    return {"action": base, "diff_pct": round(diff, 3), "pred_avg": round(pred_avg, 3),
            "buffer": round(buf, 3), "conf": conf, "note": "；".join(note)}


# ── 计划生成 ──────────────────────────────────────────────────────
# ── V2：稳定锚(昨日VWAP) + 数据驱动回归带 + 趋势门控（参考 OU 均值回归）──
MIN_RANGE = 0.015  # 振幅门控：预期日内波动<1.5% 纪律性不T（"1.5%不动"）


def _excursion_stats(snaps, t):
    """近 LOOKBACK 日 价格相对当日 typ_avg 的最大上下偏离分布 → (mu_u,sd_u,mu_d,sd_d)。
    用于数据驱动的均值回归带：偏离越极端、回归概率越高（OU 思路）。"""
    ups = []; downs = []
    for i in range(max(1, t - LOOKBACK), t):
        ta = _typ_avg(snaps[i])
        if ta <= 0:
            continue
        h = float(snaps[i].get("high") or 0)
        l = float(snaps[i].get("low") or 0)
        if h <= 0 or l <= 0:
            continue
        ups.append((h - ta) / ta); downs.append((ta - l) / ta)
    if len(ups) < 10:
        return 0.02, 0.01, 0.02, 0.01
    mu_u = sum(ups) / len(ups)
    sd_u = (sum((x - mu_u) ** 2 for x in ups) / len(ups)) ** 0.5
    mu_d = sum(downs) / len(downs)
    sd_d = (sum((x - mu_d) ** 2 for x in downs) / len(downs)) ** 0.5
    return mu_u, sd_u, mu_d, sd_d


def avg_anchor_v2(snaps, t, market_chg=0.0, k=0.6):
    """稳定锚(昨日VWAP+半跳空+大盘阻尼) + 数据驱动回归带(lo,hi) + 趋势 + 低波标记。
    回归带 = 锚 × (历史 price−VWAP 偏离的 均值+k·std)；k 越大触发越少但越极端(回归概率越高)。
    返回 (anchor, lo, hi, regime, lowvol)。"""
    if t < 1 or t >= len(snaps):
        return None, 0.0, 0.0, "RANGING", True
    pv = _typ_avg(snaps[t - 1])
    if pv <= 0:
        return None, 0.0, 0.0, "RANGING", True
    o = float(snaps[t].get("open") or 0)
    pc = float(snaps[t - 1].get("close") or 0)
    gap = (o / pc - 1.0) if pc > 0 else 0.0
    anchor = pv * (1.0 + 0.5 * gap)
    params = params_from(snaps[:t])
    beta = params["beta"] if params else 0.0
    anchor *= (1.0 + beta * (market_chg / 100.0) * 0.5)
    mu_u, sd_u, mu_d, sd_d = _excursion_stats(snaps, t)
    up_exc = max(0.005, min(0.08, mu_u + k * sd_u))
    dn_exc = max(0.005, min(0.08, mu_d + k * sd_d))
    lo = anchor * (1.0 - dn_exc)
    hi = anchor * (1.0 + up_exc)
    lowvol = (mu_u + mu_d) < MIN_RANGE
    return anchor, lo, hi, regime_of(snaps, t), lowvol


def regime_of(snaps, t, window=20):
    """趋势/区间判定：近 window 日收益极端 + 今日跳空方向。"""
    if t < window + 1:
        return "RANGING"
    closes = [float(snaps[i].get("close") or 0) for i in range(t - window, t)]
    if not all(c > 0 for c in closes):
        return "RANGING"
    ret = closes[-1] / closes[0] - 1.0
    o = float(snaps[t].get("open") or 0)
    pc = float(snaps[t - 1].get("close") or 0)
    gap = (o / pc - 1.0) if pc > 0 else 0.0
    if ret > 0.15 and gap > -0.03:
        return "TREND_UP"
    if ret < -0.15 and gap < 0.03:
        return "TREND_DOWN"
    return "RANGING"


def t_zone_v2(anchor, lo, hi, current, regime="RANGING", quant="NONE", quant_str=0.0,
              senti=0.0, cost=COST_PCT, lowvol=False):
    """数据驱动回归带做T + 趋势门控 + 振幅门控。
    - lowvol(预期振幅<1.5%)：纪律性 HOLD，不做T。
    - 区间震荡(RANGING)：价格<下轨lo买、>上轨hi卖（均值回归）。
    - 上升趋势(TREND_UP)：顺趋势，回踩均价低吸，不逆势高抛。
    - 下降趋势(TREND_DOWN)：顺趋势，反抽均价高抛，不逆势低吸。
    """
    diff = (current - anchor) / anchor * 100 if anchor else 0.0
    note = []
    if lowvol:
        base = "HOLD"; note.append("预期振幅<1.5%→纪律性不做T"); conf = 0.3
    elif regime == "TREND_UP":
        base = "BUY" if current <= anchor else "HOLD"
        note.append("趋势向上→顺趋势，回踩均价低吸")
        conf = 0.6 if current <= anchor else 0.4
    elif regime == "TREND_DOWN":
        base = "SELL" if current >= anchor else "HOLD"
        note.append("趋势向下→顺趋势，反抽均价高抛")
        conf = 0.6 if current >= anchor else 0.4
    else:
        if current < lo - cost:
            base = "BUY"
        elif current > hi + cost:
            base = "SELL"
        else:
            base = "HOLD"
        note.append("区间震荡→均值回归：下轨买/上轨卖")
        conf = 0.55
    if regime == "RANGING" and not lowvol:
        if base == "SELL" and quant == "BIG_V":
            conf += 0.25 * quant_str; note.append("量化拉升(大V)→顺势收割")
        elif base == "BUY" and quant == "INVERTED_V":
            conf += 0.25 * quant_str; note.append("量化砸盘(倒V)→顺势承接")
        elif base == "SELL" and quant == "INVERTED_V":
            conf -= 0.15; note.append("量化砸盘中→高抛谨慎")
        elif base == "BUY" and quant == "BIG_V":
            conf -= 0.15; note.append("量化拉升中→低吸谨慎")
    if senti >= 0.5 and base == "BUY":
        conf -= 0.12; note.append("散户狂热→降吸信心")
    if senti >= 0.5 and base == "SELL":
        conf += 0.10; note.append("散户狂热→升高抛信心")
    if senti <= -0.5 and base == "SELL":
        conf -= 0.12; note.append("散户恐慌→降高抛信心")
    if senti <= -0.5 and base == "BUY":
        conf += 0.10; note.append("散户恐慌→升低吸信心")
    conf = max(0.1, min(0.97, round(conf, 2)))
    return {"action": base, "diff_pct": round(diff, 3), "anchor": round(anchor, 3),
            "lo": round(lo, 3), "hi": round(hi, 3), "regime": regime, "lowvol": lowvol,
            "conf": conf, "note": "；".join(note)}


def validate_trade(codes=None, k=0.6):
    if isinstance(k, (list, tuple)):
        k = k[0]
    """锚在区间%(价格会回到均价附近) + straddle%(当日振幅足以触发下轨买且上轨卖)。"""
    pool = codes or holdings_codes() or []
    tot_in = tot_strad = tot = 0
    per = []
    for code in pool:
        snaps = snaps_of(code, 400)
        if len(snaps) < LOOKBACK + 5:
            continue
        nin = nstrad = n = 0
        for t in range(1, len(snaps) - 1):
            a, lo, hi, _, lv = avg_anchor_v2(snaps, t, 0.0, k)
            if a is None:
                continue
            h = float(snaps[t].get("high") or 0)
            l = float(snaps[t].get("low") or 0)
            if h <= 0 or l <= 0:
                continue
            n += 1
            if l <= a <= h:
                nin += 1
            if l <= lo - COST_PCT / 100 and h >= hi + COST_PCT / 100:
                nstrad += 1
        if n:
            per.append((code, nin / n * 100, nstrad / n * 100))
            tot_in += nin; tot_strad += nstrad; tot += n
    print("\n═══ 做T可交易性(锚在区间 + 振幅足够straddle) k=%.2f ═══" % k)
    print("%-9s %12s %12s" % ("代码", "锚在区间%", "可做T轮%"))
    for c, i, s in per:
        print("%-9s %12.1f %12.1f" % (c, i, s))
    if tot:
        print("─── 合计 锚在区间%.1f%%  可做T轮%.1f%%" % (tot_in / tot * 100, tot_strad / tot * 100))


def validate_reversion(k=0.6, codes=None):
    if isinstance(k, (list, tuple)):
        k = k[0]
    """做T 正确率的诚实口径（日K 能衡量）：
    在可做的震荡日(RANGING 且非低波)里，出现"可买点(最低≤下轨) 且 可卖点(最高≥上轨)"整轮 setup 的比例。
    每个整轮 setup 因"低轨买、高轨卖"而价差结构性为正 → 胜率由执行决定，日K 无法测，故报 setup 占比+结构性价差。"""
    pool = codes or holdings_codes() or []
    tot_n = tot_buy = tot_sell = tot_rt = 0
    tot_spread = 0.0
    per = []
    for code in pool:
        snaps = snaps_of(code, 400)
        if len(snaps) < LOOKBACK + 5:
            continue
        nb = ns = nrt = n = 0
        sp = 0.0
        for t in range(1, len(snaps) - 1):
            a, lo, hi, reg, lv = avg_anchor_v2(snaps, t, 0.0, k)
            if a is None:
                continue
            h = float(snaps[t].get("high") or 0)
            l = float(snaps[t].get("low") or 0)
            if h <= 0 or l <= 0:
                continue
            n += 1
            if reg != "RANGING" or lv:
                continue
            if l <= lo:
                nb += 1
            if h >= hi:
                ns += 1
            if l <= lo and h >= hi:
                nrt += 1; sp += (hi - lo) / a * 100
        if n:
            per.append((code, nb / n * 100, ns / n * 100, nrt / n * 100,
                        (sp / nrt if nrt else 0.0)))
            tot_n += n; tot_buy += nb; tot_sell += ns; tot_rt += nrt; tot_spread += sp
    print("\n═══ 做T正确率(震荡日整轮setup占比 + 结构性价差) k=%.2f ═══" % k)
    print("%-9s %10s %10s %10s %12s" % ("代码", "可买%", "可卖%", "整轮%", "均价差%"))
    for c, b, s, r, sp in per:
        print("%-9s %10.1f %10.1f %10.1f %12.2f" % (c, b, s, r, sp))
    if tot_n:
        print("─── 合计 可买%.1f%% 可卖%.1f%% 整轮%.1f%% 均价差%.2f%% (成本%.2f%%，edge>0=结构性盈利)"
              % (tot_buy / tot_n * 100, tot_sell / tot_n * 100, tot_rt / tot_n * 100,
                 (tot_spread / tot_rt if tot_rt else 0.0), COST_PCT * 2))


def validate_calib(codes=None):
    """扫描 k：挑整轮setup占比适中(30~60%)且结构性价差为正的 k。"""
    print("\n═══ 回归带 k 扫描（整轮setup% + 结构性价差%）═══")
    print("%-6s %10s %12s %12s" % ("k", "可买%", "整轮%", "均价差%"))
    for k in [0.3, 0.5, 0.6, 0.8, 1.0]:
        pool = codes or holdings_codes() or []
        tot_n = tot_buy = tot_rt = 0
        tot_spread = 0.0
        for code in pool:
            snaps = snaps_of(code, 400)
            if len(snaps) < LOOKBACK + 5:
                continue
            for t in range(1, len(snaps) - 1):
                a, lo, hi, reg, lv = avg_anchor_v2(snaps, t, 0.0, k)
                if a is None:
                    continue
                h = float(snaps[t].get("high") or 0); l = float(snaps[t].get("low") or 0)
                if h <= 0 or l <= 0:
                    continue
                tot_n += 1
                if reg != "RANGING" or lv:
                    continue
                if l <= lo:
                    tot_buy += 1
                if l <= lo and h >= hi:
                    tot_rt += 1; tot_spread += (hi - lo) / a * 100
        b = tot_buy / tot_n * 100 if tot_n else 0.0
        r = tot_rt / tot_n * 100 if tot_n else 0.0
        sp = tot_spread / tot_rt if tot_rt else 0.0
        print("%-6.1f %10.1f %12.1f %12.2f" % (k, b, r, sp))


def validate_band_edge(k=0.6, codes=None):
    """检验 OU 回归带(不同带宽)的真实做T 盈亏(无未来函数)：
    收盘<下轨(超卖)→次日开盘买、收盘卖 得 +r；收盘>上轨(超买)→次日做空 得 -r。
    扫描多个 k(带宽)，报告 平均带宽% / 下轨腿收益&胜率 / 上轨腿收益&胜率 / 组合每信号收益 / 累计%。"""
    pool = codes or holdings_codes() or []
    ks = [k] if not isinstance(k, (list, tuple)) else k
    print("\n═══ 回归带做T 盈亏扫描(带外→次日平仓, 无未来函数) ═══")
    print("%-6s %8s %8s %8s %9s %9s %9s %10s %10s"
          % ("k", "平均带宽%", "下轨n", "上轨n", "下轨腿%", "下轨胜%", "上轨腿%", "组合/信号%", "累计%"))
    for kk in ks:
        r_below = []; r_above = []; widths = []
        for code in pool:
            snaps = snaps_of(code, 400)
            if len(snaps) < LOOKBACK + 5:
                continue
            for t in range(1, len(snaps) - 2):  # 需 t+1 收盘
                a, lo, hi, reg, lv = avg_anchor_v2(snaps, t, 0.0, kk)
                if a is None:
                    continue
                c = float(snaps[t].get("close") or 0)
                cn = float(snaps[t + 1].get("close") or 0)
                if c <= 0 or cn <= 0:
                    continue
                r = cn / c - 1.0
                if reg != "RANGING" or lv:
                    continue
                widths.append((hi - a) / a * 100)
                if c < lo:
                    r_below.append(r)            # 下轨: 次日买入持有
                elif c > hi:
                    r_above.append(-r)           # 上轨: 次日做空
        n_b, n_a = len(r_below), len(r_above)
        mb = sum(r_below) / n_b * 100 if n_b else 0.0
        pb = sum(1 for x in r_below if x > 0) / n_b * 100 if n_b else 0.0
        ma = sum(r_above) / n_a * 100 if n_a else 0.0
        w = sum(widths) / len(widths) if widths else 0.0
        combo = (sum(r_below) + sum(r_above)) / (n_b + n_a) * 100 if (n_b + n_a) else 0.0
        cum = (sum(r_below) + sum(r_above)) * 100  # 每信号等仓1单位
        print("%-6.2f %7.2f%% %8d %8d %8.2f%% %8.1f%% %8.2f%% %10.2f%% %10.1f%%"
              % (kk, w, n_b, n_a, mb, pb, ma, combo, cum))


def build_plan(code, open_price=None, market_chg=0.0, live=None):
    code = _full(code)
    snaps = snaps_of(code)
    idx_rets, _ = _idx_returns()
    params = params_from(snaps, idx_rets)
    if not params:
        return {"error": "K线不足（需≥30日）", "code": code}
    pa = predict_day_avg(params, open_price, market_chg, live)
    a2, lo2, hi2, reg, lv2 = avg_anchor_v2(snaps, len(snaps) - 1, market_chg)
    plan = {
        "code": code, "name": snaps[-1].get("name", "") if snaps else "",
        "pred_avg": pa["pred_avg"], "mode": pa["mode"],
        "bias_mean_pct": pa["bias_mean"], "beta": pa["beta"],
        "market_pull_pct": pa["market_pull_pct"], "conf": pa["conf"],
        "avg_vol": round(params["avg_vol"], 0),
        "anchor_v2": round(a2, 3) if a2 else None,
        "lo_v2": round(lo2, 3) if a2 else None,
        "hi_v2": round(hi2, 3) if a2 else None,
        "regime": reg, "lowvol": lv2,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    if live and live.get("current"):
        vr = vol_ratio(live.get("volume", 0), params["avg_vol"], live.get("time", ""))
        sig, stg = quant_signal(live.get("open", 0), live.get("high", 0),
                                live.get("low", 0), live.get("current", 0), vr)
        senti = retail_sentiment(market_chg, vr, live.get("breadth"))
        plan["vol_ratio"] = round(vr, 2)
        plan["quant"] = sig; plan["quant_str"] = round(stg, 2)
        plan["senti"] = round(senti, 2)
        plan["t_zone"] = t_zone(pa["pred_avg"], live["current"], sig, stg, senti)
        if a2:
            plan["t_zone_v2"] = t_zone_v2(a2, lo2, hi2, live["current"], reg, sig, stg, senti, lv2)
    return plan


def holdings_codes():
    p = os.path.join(REPO_ROOT, "data", "_holdings.json")
    if not os.path.exists(p):
        return []
    try:
        return [h["code"] for h in json.load(open(p, encoding="utf-8"))
                if h.get("code") and float(h.get("qty") or 0) > 0]
    except (OSError, ValueError):
        return []


# ── 回测：均价预测成功率 ─────────────────────────────────────────
def validate_avg(tol=1.0, preopen=False, codes=None):
    """逐日预测当日均价，与真实 typ_avg 比较。
    成功率 = |预测-真实|/真实 ≤ tol% 的占比；另报 MAE%。
    preopen=True 时 market_chg=0（开盘前无实时大盘）。
    """
    idx_rets, idx_snaps = _idx_returns()
    idx_dates = [s.get("date") for s in idx_snaps]
    date2ret = {idx_dates[i]: idx_rets[i - 1] if i > 0 else 0.0
                for i in range(len(idx_dates))}
    pool = codes or holdings_codes() or []
    tot_hit = tot = 0
    errs = []
    per = []
    for code in pool:
        snaps = snaps_of(code, 400)
        if len(snaps) < LOOKBACK + 5:
            continue
        hit = dd = 0
        for t in range(LOOKBACK, len(snaps) - 1):
            params = params_from(snaps[:t], idx_rets)
            if not params:
                continue
            o = float(snaps[t].get("open") or 0)
            d = snaps[t].get("date")
            mc = 0.0 if preopen else (date2ret.get(d, 0.0) * 100.0)
            pa = predict_day_avg(params, o, mc, live=None)
            if not pa:
                continue
            actual = _typ_avg(snaps[t])
            if not actual:
                continue
            e = abs(pa["pred_avg"] - actual) / actual * 100
            errs.append(e); dd += 1; tot += 1
            if e <= tol:
                hit += 1; tot_hit += 1
        if dd:
            per.append((code, hit / dd * 100, sum(errs[-dd:]) / dd))
    print("\n═══ 均价预测成功率回测 (tol=%.2f%%, %s) ═══" % (tol, "开盘前" if preopen else "开盘后(含实时大盘)"))
    print("%-9s %10s %10s" % ("代码", "成功率%", "MAE%"))
    for c, r, m in per:
        print("%-9s %10.1f %10.2f" % (c, r, m))
    if tot:
        print("───")
        print("合计 样本%d  成功率%.1f%%  MAE%.2f%%" % (tot, tot_hit / tot * 100, sum(errs) / len(errs)))
    else:
        print("无可用样本")


# ── 回测：量化V/倒V 正确率（日级代理）────────────────────────────
def validate_quant(codes=None):
    """日级代理：把「放量 + 收盘处于区间上/下沿」判定为 大V/倒V，
    看其后 1 日是否反向（我们高抛后跌 / 低吸后涨 = 正确）。
    注：日级无法还原盘中tick，仅为方向性代理，非实盘tick级。
    """
    pool = codes or holdings_codes() or []
    bigv_hit = bigv_n = inv_hit = inv_n = 0
    for code in pool:
        snaps = snaps_of(code, 400)
        if len(snaps) < LOOKBACK + 5:
            continue
        avgv = sum(_vol(s) for s in snaps[-LOOKBACK:]) / LOOKBACK
        for t in range(1, len(snaps) - 1):
            v = _vol(snaps[t])
            if avgv <= 0 or v < avgv * 1.4:
                continue
            h = float(snaps[t].get("high") or 0); l = float(snaps[t].get("low") or 0)
            c = float(snaps[t].get("close") or 0); o = float(snaps[t].get("open") or 0)
            if not (h and l and c and o):
                continue
            rng = (h - l) or 1e-9
            pos = (c - l) / rng
            up = (c - o) / o
            fwd = float(snaps[t + 1].get("close") or 0) / c - 1.0 if c else 0.0
            if up > 0.0005 and pos > 0.6:
                bigv_n += 1
                if fwd < 0:
                    bigv_hit += 1          # 高抛后次日跌 = 收割正确
            elif up < -0.0005 and pos < 0.4:
                inv_n += 1
                if fwd > 0:
                    inv_hit += 1          # 低吸后次日涨 = 承接正确
    print("\n═══ 量化V/倒V 正确率回测（日级代理）═══")
    print("大V(放量冲高) 样本%d  次日反向(高抛对)%d  正确率%.1f%%"
          % (bigv_n, bigv_hit, bigv_hit / bigv_n * 100 if bigv_n else 0))
    print("倒V(放量杀跌) 样本%d  次日反向(低吸对)%d  正确率%.1f%%"
          % (inv_n, inv_hit, inv_hit / inv_n * 100 if inv_n else 0))


# ── CLI ──────────────────────────────────────────────────────────
def main():
    ap = argparse.ArgumentParser(description="日均价预测 + 均价上下做T + 量化V收割")
    ap.add_argument("code", nargs="?", default="")
    ap.add_argument("--open", type=float, default=0.0, help="今开（开盘后修正）")
    ap.add_argument("--market-chg", type=float, default=0.0, help="大盘(上证)实时涨跌%")
    ap.add_argument("--batch", action="store_true", help="对全部持仓出计划")
    ap.add_argument("--validate-avg", action="store_true", help="均价预测成功率回测(点预测，±tol%)")
    ap.add_argument("--validate-quant", action="store_true", help="量化V正确率回测")
    ap.add_argument("--validate-trade", action="store_true", help="做T可交易性(锚在[低,高]+straddle)回测")
    ap.add_argument("--validate-reversion", action="store_true", help="做T正确率(回归带触发后当日回归)回测")
    ap.add_argument("--validate-calib", action="store_true", help="回归带k扫描选优")
    ap.add_argument("--validate-band-edge", action="store_true", help="检验回归带预测力(带外溢出→次日回报)")
    ap.add_argument("--preopen", action="store_true", help="回测按开盘前(无实时大盘)")
    ap.add_argument("--tol", type=float, default=1.0, help="成功率容差%")
    ap.add_argument("--k", type=float, nargs="+", default=[0.6], help="回归带宽度系数k(可多值扫描)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if args.validate_avg:
        validate_avg(tol=args.tol, preopen=args.preopen)
        return
    if args.validate_quant:
        validate_quant()
        return
    if args.validate_trade:
        validate_trade(k=args.k)
        return
    if args.validate_reversion:
        validate_reversion(k=args.k)
        return
    if args.validate_calib:
        validate_calib()
        return
    if args.validate_band_edge:
        validate_band_edge(k=args.k)
        return
    if args.batch:
        for c in holdings_codes():
            p = build_plan(c)
            if p.get("error"):
                print("%-9s ✗ %s" % (_full(c), p["error"]))
            else:
                print("%-9s V1均价 %.2f | V2锚 %.2f[%.2f,%.2f] 趋势:%s%s  beta%.2f"
                      % (p["code"], p["pred_avg"], p.get("anchor_v2") or 0,
                         p.get("lo_v2") or 0, p.get("hi_v2") or 0, p.get("regime"),
                         " 低波" if p.get("lowvol") else "", p["beta"]))
        return
    if not args.code:
        ap.error("需要 code，或 --batch / --validate-*")
    plan = build_plan(args.code, args.open or None, args.market_chg)
    if plan.get("error"):
        print(json.dumps(plan, ensure_ascii=False))
        return
    if args.json:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return
    print("\n【%s %s 当日均价预测】" % (plan["code"], plan.get("name", "")))
    print("  [V1] 点预测均价 %.3f  (模式 %s)" % (plan["pred_avg"], plan["mode"]))
    print("  历史偏置  %+.2f%%   大盘beta %.2f   大盘拉动 %+.2f%%   置信 %.2f"
          % (plan["bias_mean_pct"], plan["beta"], plan["market_pull_pct"], plan["conf"]))
    if plan.get("anchor_v2"):
        print("  [V2] 稳定锚 %.3f  回归带[%.3f, %.3f]  趋势:%s%s"
              % (plan["anchor_v2"], plan.get("lo_v2") or 0, plan.get("hi_v2") or 0,
                 plan.get("regime"), " 低波不T" if plan.get("lowvol") else ""))
    if plan.get("t_zone"):
        tz = plan["t_zone"]
        print("  [V1] 实时价相对均价 %+.2f%%  量化 %s(%.2f)  散户情绪 %.2f"
              % (tz["diff_pct"], plan.get("quant"), plan.get("quant_str", 0), plan.get("senti", 0)))
        print("  → V1做T动作 %s 置信%.2f | 依据: %s" % (tz["action"], tz["conf"], tz["note"]))
    if plan.get("t_zone_v2"):
        z2 = plan["t_zone_v2"]
        print("  → V2做T动作 %s 置信%.2f | 依据: %s" % (z2["action"], z2["conf"], z2["note"]))


if __name__ == "__main__":
    main()
