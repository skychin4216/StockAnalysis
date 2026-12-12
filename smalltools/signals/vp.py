# -*- coding: utf-8 -*-
"""量价指标 + 质量闸门（2026-09-22 新增）。

## 来源

| 文档 | 贡献 |
|---|---|
| `选股思路/量价关系操作手册.md` | §3 全部公式（相对量比 / OBV / VWAP / A-D / CMF / 量价效率 / 换手）+ §6 三个池（低吸 / 突破 / 派发）+ §6.4 基本面硬过滤 |
| `选股思路/选股后更精准地选好股.txt` | **★ PE 陷阱**：PE 基于过去 12 个月利润，若**利润正在下滑**，PE 好看是"假象化"。判据：**PEG 为负 = 利润负增长**；还要看扣非、看 Q2 是否加速下滑 |

## 为什么单独成模块

这些是**可单测的纯函数**：输入日线列表 / 基本面 dict，输出数值或判定。
放在这里是为了让「量价」与「基本面质量」能被**任意选股链路复用**
（`_publish_candidates` / `_pick_card` / APK 端 Kotlin 需另实现同口径），
而不是散在各处重复写。

## 设计原则（来自手册 §9 纪律）

- **单指标不构成决策**：任何信号至少两个维度共振
- **量能看趋势不看单日**
- **位置永远第一**：同样是"放量涨"，低位=建仓、高位=派发
- **基本面兜底**：量价解决"什么时候"，基本面解决"能不能买"
- **阈值必须回测**：本模块默认值来自手册（A股日线），换周期需重新标定
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

# ══════════════════════════ 基础取值 ══════════════════════════


def _f(v, d: float = 0.0) -> float:
    try:
        x = float(v)
        return x if x == x else d          # 过滤 NaN
    except (TypeError, ValueError):
        return d


def _series(snaps: List[dict], key: str, win: Optional[int] = None) -> List[float]:
    arr = [_f(s.get(key)) for s in (snaps or [])]
    return arr[-win:] if (win and win > 0) else arr


def _ma(xs: List[float], win: int) -> float:
    seg = [x for x in xs[-win:] if x > 0] if win > 0 else []
    return sum(seg) / len(seg) if seg else 0.0


def _max(xs: List[float], win: int) -> float:
    seg = xs[-win:] if win > 0 else xs
    return max(seg) if seg else 0.0


def _min(xs: List[float], win: int) -> float:
    seg = xs[-win:] if win > 0 else xs
    return min(seg) if seg else 0.0


# ══════════════════════════ §3 量价指标 ══════════════════════════

def rel_volume(snaps: List[dict], win: int = 20) -> float:
    """相对量比 = 当日量 / 近 win 日均量。

    **和自己比，不和别的票比**（手册 3.1）—— 不同市值股票的量级无可比性。
    返回 0 表示数据不足。
    """
    vols = _series(snaps, "volume")
    if len(vols) < 2:
        return 0.0
    base = _ma(vols[:-1], win)
    return (vols[-1] / base) if base > 0 else 0.0


def rel_volume_quantile(snaps: List[dict], win: int = 60) -> float:
    """20日量能分位 = 当日量 / 近 win 日最大量（手册 3.1 进阶）。

    用分位而非倍数，可避免不同市值票的量级差异。
    """
    vols = _series(snaps, "volume", win)
    if len(vols) < 2:
        return 0.0
    mx = max(vols[:-1]) if vols[:-1] else 0.0
    return (vols[-1] / mx) if mx > 0 else 0.0


def obv_series(snaps: List[dict]) -> List[float]:
    """OBV 能量潮（手册 3.2）。把收盘价方向加权到成交量上。"""
    out, acc = [], 0.0
    prev = None
    for s in (snaps or []):
        c = _f(s.get("close"))
        v = _f(s.get("volume"))
        if prev is not None and c > 0:
            if c > prev:
                acc += v
            elif c < prev:
                acc -= v
        prev = c if c > 0 else prev
        out.append(acc)
    return out


def vwap(snaps: List[dict], win: int = 0) -> float:
    """成交量加权均价（手册 3.3）。win=0 表示全段。"""
    seg = snaps[-win:] if win > 0 else (snaps or [])
    num = den = 0.0
    for s in seg:
        # 典型价 = (H+L+C)/3，比单用收盘价更接近真实成交均价
        tp = (_f(s.get("high")) + _f(s.get("low")) + _f(s.get("close"))) / 3.0
        v = _f(s.get("volume"))
        num += tp * v
        den += v
    return (num / den) if den > 0 else 0.0


def clv(s: dict) -> float:
    """收盘价位置（手册 3.4）。收盘在高位→+1，低位→-1。"""
    h, l, c = _f(s.get("high")), _f(s.get("low")), _f(s.get("close"))
    rng = h - l
    if rng <= 0 or c <= 0:
        return 0.0
    return (2.0 * c - h - l) / rng


def ad_line(snaps: List[dict]) -> List[float]:
    """A/D 积累派发线（手册 3.4）。"""
    out, acc = [], 0.0
    for s in (snaps or []):
        acc += clv(s) * _f(s.get("volume"))
        out.append(acc)
    return out


def cmf(snaps: List[dict], win: int = 20) -> float:
    """蔡金资金流 CMF（手册 3.5）。>0.05 净流入，<-0.05 净流出。"""
    seg = snaps[-win:] if win > 0 else (snaps or [])
    num = den = 0.0
    for s in seg:
        v = _f(s.get("volume"))
        num += clv(s) * v
        den += v
    return (num / den) if den > 0 else 0.0


def price_efficiency(snaps: List[dict], win: int = 20) -> float:
    """量价效率 = 实体涨幅% / 相对量比（手册 3.6，威科夫「努力 vs 结果」）。

    - 量放 3 倍只涨 0.3% → 效率极低 → **努力无结果 = 滞涨 = 出货嫌疑**
    - 量放 1.5 倍涨 4% → 效率高 → 推进有效
    """
    last = (snaps or [])[-1] if snaps else None
    if not last:
        return 0.0
    o, c = _f(last.get("open")), _f(last.get("close"))
    if o <= 0:
        return 0.0
    body_pct = abs(c - o) / o * 100.0
    rv = rel_volume(snaps, win)
    return body_pct / rv if rv > 0 else 0.0


def obv_divergence(snaps: List[dict], lookback: int = 20) -> str:
    """OBV 顶/底背离（手册 3.2）。返回 top / bottom / none。"""
    if len(snaps or []) < lookback + 1:
        return "none"
    closes = _series(snaps, "close")
    obv = obv_series(snaps)
    if not closes or not obv:
        return "none"
    # 价创新高但 OBV 未创新高 → 顶背离（上涨无资金跟随）
    if closes[-1] >= _max(closes[:-1], lookback) and obv[-1] < _max(obv[:-1], lookback):
        return "top"
    # 价创新低但 OBV 未创新低 → 底背离（下跌无资金砸盘）
    if closes[-1] <= _min(closes[:-1], lookback) and obv[-1] > _min(obv[:-1], lookback):
        return "bottom"
    return "none"


def turnover_pct(s: dict) -> float:
    """换手率（优先用现成字段，缺失返回 0）。"""
    return _f(s.get("turnover") or s.get("turnoverRate") or s.get("turnover_rate"))


# ══════════════════════════ 位置判定（手册：位置第一）══════════════════════════

def position_of(snaps: List[dict], win: int = 60) -> str:
    """当前价在近 win 日区间里的位置 → high / mid / low。

    **位置先于量**（手册 §5 第 1 步）：同一个"放量涨"，
    低位叫建仓、高位叫派发，结论完全相反。
    """
    closes = _series(snaps, "close", win)
    if len(closes) < 10 or closes[-1] <= 0:
        return "mid"
    hi, lo = max(closes), min(closes)
    if hi <= lo:
        return "mid"
    p = (closes[-1] - lo) / (hi - lo)
    if p >= 0.75:
        return "high"
    if p <= 0.30:
        return "low"
    return "mid"


# ══════════════════════════ §6 三个池 ══════════════════════════

def low_absorption_pool(snaps: List[dict], turnover: float = 0.0) -> Tuple[bool, List[str]]:
    """低吸候选池（手册 6.1，偏左侧，位置优先）。返回 (是否通过, 未满足项)。

    8 条全部满足才通过。返回未满足项便于**归因**（"为什么这只没进池"）。
    """
    miss: List[str] = []
    if len(snaps or []) < 60:
        return False, ["数据不足60日"]
    closes = _series(snaps, "close")
    vols = _series(snaps, "volume")
    c = closes[-1]
    if c <= 0:
        return False, ["收盘价无效"]

    hi60 = _max(closes, 60)
    if not (c < hi60 * 0.85):
        miss.append("距60日高不足-15%（仍在高位）")
    ma60 = _ma(closes, 60)
    if ma60 > 0 and not (c > ma60 * 1.02):
        miss.append("未站上60日线")
    ma20, ma60b = _ma(closes, 20), _ma(closes, 60)
    if ma20 > 0 and ma60b > 0 and not (ma20 > ma60b):
        miss.append("20日线下穿60日线（中期趋势坏）")
    rv = rel_volume(snaps, 20)
    if not (0.7 <= rv <= 1.2):
        miss.append("相对量比不在0.7~1.2（%.2f）" % rv)
    obv = obv_series(snaps)
    if len(obv) >= 30 and not (obv[-1] > min(obv[-30:])):
        miss.append("OBV未中期上行")
    # RSI 需要外部算好传入更准；这里不重算，交给调用方追加
    return (len(miss) == 0), miss


def breakout_pool(snaps: List[dict]) -> Tuple[bool, List[str]]:
    """突破确认池（手册 6.2，偏右侧，跟随）。"""
    miss: List[str] = []
    if len(snaps or []) < 21:
        return False, ["数据不足21日"]
    closes = _series(snaps, "close")
    last = snaps[-1]
    c, o = _f(last.get("close")), _f(last.get("open"))
    if c <= 0 or o <= 0:
        return False, ["价格无效"]

    if not (c >= _max(closes[:-1], 20)):
        miss.append("未创20日新高")
    rv = rel_volume(snaps, 20)
    if not (1.5 <= rv <= 3.0):
        miss.append("相对量比不在1.5~3.0（%.2f）" % rv)
    body = abs(c - o) / o * 100.0
    if not (body > 3.0):
        miss.append("实体涨幅不足3%%（%.2f%%）" % body)
    upper = (_f(last.get("high")) - max(c, o)) / o * 100.0
    if not (upper < body * 0.3):
        miss.append("长上影（%.2f%%）" % upper)
    vw = vwap(snaps, 20)
    if vw > 0 and not (c > vw):
        miss.append("未站上VWAP")
    obv = obv_series(snaps)
    if len(obv) >= 20 and not (obv[-1] >= max(obv[-20:])):
        miss.append("OBV未同步新高")
    return (len(miss) == 0), miss


def distribution_warning(snaps: List[dict], rsi: float = 0.0) -> List[str]:
    """派发预警（手册 6.3，任一满足即预警）。"""
    sig: List[str] = []
    if len(snaps or []) < 21:
        return sig
    last = snaps[-1]
    o, c, h = _f(last.get("open")), _f(last.get("close")), _f(last.get("high"))
    rv = rel_volume(snaps, 20)
    body = abs(c - o) / o * 100.0 if o > 0 else 0.0

    if rv > 3.0 and body < 1.0:
        sig.append("放量滞涨（量比%.1f 实体%.1f%%）" % (rv, body))
    if obv_divergence(snaps, 20) == "top":
        sig.append("OBV顶背离")
    if rv < 0.7 and rsi > 70:
        sig.append("缩量冲高（量比%.2f RSI%.0f）" % (rv, rsi))
    upper = (h - max(c, o)) / o * 100.0 if o > 0 else 0.0
    if rv > 2.0 and upper > body and body > 5.0:
        sig.append("放量涨停炸板/长上影")
    hi, lo = _f(last.get("high")), _f(last.get("low"))
    if lo > 0 and (hi - lo) / lo > 0.08:
        # 振幅大 + 收盘在全日偏低位置
        if hi > lo and (c - lo) / (hi - lo) < 0.35:
            sig.append("振幅>8%且收在低位（派发）")
    return sig


# ══════════════════════════ 基本面质量闸门（文档1 + 手册 6.4）══════════════════════════

def profit_trend(pf: Dict) -> Dict:
    """利润趋势判定（文档1 的核心）。

    ## 为什么必须看利润趋势，而不只是 PE/PB

    > **PE 是基于过去 12 个月利润的滞后指标**。若利润正在下滑，
    > 现在的低 PE 只是"前期利润基数还在"造成的假象；
    > 后续利润继续下修时，PE 会被动重新抬升 —— **低估值会"假象化"**。

    典型形态（拓普集团）：营收 +9.78%、归母净利 -21.03%、扣非 -21.87%、
    **Q2 同比 -35.47%（比上半年整体更差）** → 典型"增收不增利"且**在加速恶化**。

    @param pf 基本面 dict，支持字段：
              ystz(营收同比%) sjltz(净利同比%) kf(扣非同比%)
              q2(单季同比%) roe(ROE%) pe pb peg
    @return {flag: good|warn|bad, reasons: [...], 关键数值}
    """
    rev = _f(pf.get("ystz"), None) if pf.get("ystz") is not None else None
    net = _f(pf.get("sjltz"), None) if pf.get("sjltz") is not None else None
    kf = _f(pf.get("kf"), None) if pf.get("kf") is not None else None
    q2 = _f(pf.get("q2"), None) if pf.get("q2") is not None else None
    roe = _f(pf.get("roe"), None) if pf.get("roe") is not None else None

    reasons: List[str] = []
    flag = "good"

    # ① 净利大幅负增长 → 直接 bad
    if net is not None and net <= -30:
        flag = "bad"
        reasons.append("净利同比 %.1f%%（≤-30%%）" % net)
    elif net is not None and net < 0:
        flag = "bad" if flag == "good" else flag
        reasons.append("净利同比 %.1f%%（负增长）" % net)

    # ② 增收不增利：营收↑ 净利↓
    if rev is not None and net is not None and rev > 0 > net:
        flag = "bad" if flag == "good" else flag
        reasons.append("增收不增利（营收%+.1f%% / 净利%+.1f%%）" % (rev, net))

    # ③ 单季加速恶化（Q2 比整体更差）→ 最危险
    if q2 is not None and net is not None and q2 < net - 5:
        flag = "bad"
        reasons.append("单季加速下滑（Q2 %.1f%% < 整体 %.1f%%）" % (q2, net))

    # ④ 扣非更差（主业更烂）
    if kf is not None and net is not None and kf < net - 3:
        flag = "bad" if flag == "good" else flag
        reasons.append("扣非更差（扣非%.1f%% < 净利%.1f%%）" % (kf, net))

    # ⑤ ROE 过低/为负
    if roe is not None and roe < 0:
        flag = "bad"
        reasons.append("ROE %.1f%%（为负）" % roe)
    elif roe is not None and roe < 3:
        if flag == "good":
            flag = "warn"
        reasons.append("ROE %.1f%%（<3%%）" % roe)

    if flag == "good" and not reasons:
        reasons.append("利润趋势健康")
    return {"flag": flag, "reasons": reasons,
            "rev": rev, "net": net, "kf": kf, "q2": q2, "roe": roe}


def peg_valid(pe: float, growth: float) -> Tuple[bool, str]:
    """PEG 有效性（文档1：**PEG 为负 = 利润负增长，这就是核心矛盾**）。

    PEG = PE ÷ 利润增速%。增速 ≤0 时 PEG 无意义（甚至为负），
    此时**不能用"PEG 很低"当利好** —— 那是分母为负造成的假象。
    """
    if pe <= 0:
        return False, "PE≤0（亏损或无有效PE）"
    if growth is None or growth <= 0:
        return False, "利润增速≤0（%.2f%%）→ PEG无意义/为负，属估值陷阱" % _f(growth)
    return True, "PE%.1f / 增速%.1f%% → PEG≈%.2f" % (pe, growth, pe / growth)


def debt_risk(fund: Dict) -> Tuple[str, List[str]]:
    """债务风险（文档1：万科借/市值 882%、保利 1635.9% → "不是低估，是债务压顶"）。"""
    reasons: List[str] = []
    lv = "ok"
    borrow_ratio = _f(fund.get("borrow_to_cap"), None) if fund.get("borrow_to_cap") is not None else None
    debt_asset = _f(fund.get("debt_to_asset"), None) if fund.get("debt_to_asset") is not None else None

    if borrow_ratio is not None:
        if borrow_ratio > 100:
            lv = "veto"
            reasons.append("借款/市值 %.0f%%（>100%% 高杠杆高危）" % borrow_ratio)
        elif borrow_ratio > 50:
            lv = "warn"
            reasons.append("借款/市值 %.0f%%" % borrow_ratio)
    if debt_asset is not None and debt_asset > 70:
        lv = "veto"
        reasons.append("资产负债率 %.0f%%（>70%%）" % debt_asset)
    return lv, reasons


def fundamental_gate(pf: Dict, fund: Optional[Dict] = None) -> Dict:
    """基本面总闸门（文档1 + 手册 6.4）。

    @return {"verdict": pass|warn|veto, "reasons": [...], "detail": {...}}
      veto = 直接划掉（基本面否决）
      warn = 可进池但降级/标注
      pass = 正常
    """
    fund = fund or {}
    reasons: List[str] = []
    verdict = "pass"

    pt = profit_trend(pf)
    if pt["flag"] == "bad":
        verdict = "veto"
        reasons.extend(["利润：" + r for r in pt["reasons"]])
    elif pt["flag"] == "warn":
        if verdict == "pass":
            verdict = "warn"
        reasons.extend(["利润：" + r for r in pt["reasons"]])

    # ★ 增速缺省回退到「净利同比」（sjltz）—— 否则会把净利正增长的票
    #   误判成"增速≤0 的估值陷阱"（2026-09-22 实测：华友钴业 净利+29% 被误报）。
    growth = pf.get("growth")
    if growth is None:
        growth = pf.get("sjltz")
    ok, msg = peg_valid(_f(pf.get("pe")), growth)
    if not ok:
        # PEG 无效不算 veto（周期股/反转股本就可能），但必须 warn
        if verdict == "pass":
            verdict = "warn"
        reasons.append("估值：" + msg)

    dlv, dreasons = debt_risk(fund)
    if dlv == "veto":
        verdict = "veto"
        reasons.extend(["债务：" + r for r in dreasons])
    elif dlv == "warn" and verdict == "pass":
        verdict = "warn"
        reasons.extend(["债务：" + r for r in dreasons])

    roe = _f(pf.get("roe"), None) if pf.get("roe") is not None else None
    if roe is not None and roe < 3:
        if verdict == "pass":
            verdict = "warn"
        reasons.append("ROE %.1f%%（手册硬过滤 <3%%）" % roe)
    net = _f(pf.get("sjltz"), None) if pf.get("sjltz") is not None else None
    if net is not None and net < -30:
        verdict = "veto"
        reasons.append("净利同比 %.1f%%（手册硬过滤 <-30%%）" % net)
    da = _f(fund.get("debt_to_asset"), None) if fund.get("debt_to_asset") is not None else None
    if da is not None and da > 70:
        verdict = "veto"
        reasons.append("资产负债率 %.0f%%（手册硬过滤 >70%%）" % da)

    return {"verdict": verdict, "reasons": reasons, "detail": {"profit": pt}}


# ══════════════════════════ 「主力还在不在」判定 ══════════════════════════

def main_force_presence(snaps: List[dict], chip: Optional[Dict] = None,
                        main_cost: float = 0.0, lookback: int = 20) -> Dict:
    """判断**主力资金是否还在场**（用户第 1 问）。

    ## 思路：三个维度交叉，不靠单一信号

    单看"主力成本"会误判 —— 主力成本是**历史**大成交日的加权价，
    它只说明"主力当初在哪儿进的"，不说明"现在还在不在"。
    所以必须叠加**量能结构**与**资金流**来交叉验证：

    | # | 维度 | 在场的证据 | 离场的证据 |
    |---|---|---|---|
    | ① | **价格 vs 主力成本** | 现价在成本上方（主力浮盈，没理由走）| 现价远低于成本（深套，多半已撤或躺平）|
    | ② | **近期大成交日的量价配合** | 仍有放量日且**收在成本上方**（主力在运作）| 有放量但**收在成本下方**（放量出货嫌疑）|
    | ③ | **资金流方向（CMF）** | CMF > 0.05 净流入 | CMF < -0.05 净流出 |
    | ④ | **OBV 趋势** | OBV 中期上行 | OBV 下行 |
    | ⑤ | **量能活跃度** | 相对量比正常（有人玩）| 极度缩量（没人管了）|

    @param chip `_chip_dist.summary()` 的结果；不传时可用 main_cost 直接给
    @return {"score":0~100, "verdict":在场/观察/已走, "reasons":[...], "detail":{...}}
    """
    if not snaps:
        return {"score": 0, "verdict": "无数据", "reasons": ["无日线数据"], "detail": {}}
    if not main_cost and chip:
        main_cost = _f((chip or {}).get("main_cost"))
    last = _f(snaps[-1].get("close"))
    score = 0
    reasons: List[str] = []

    # ① 价格 vs 主力成本（30）
    if main_cost > 0 and last > 0:
        dev = (last / main_cost - 1.0) * 100.0
        if dev >= 0:
            score += 30
            reasons.append("现价在主力成本上方 %+.1f%%（主力浮盈）" % dev)
        elif dev >= -5:
            score += 18
            reasons.append("现价略低于主力成本 %+.1f%%（成本区附近）" % dev)
        else:
            score += 8
            reasons.append("现价低于主力成本 %+.1f%%（主力深套/可能已撤）" % dev)
    else:
        score += 10
        reasons.append("无主力成本数据（该项按中性计）")

    # ② 近期大成交日的量价配合（25）
    seg = snaps[-lookback:] if lookback > 0 else snaps
    vols = [_f(s.get("volume")) for s in seg]
    vol_ma = _ma(vols, len(vols)) if vols else 0.0
    big_days = []
    for s in seg:
        v = _f(s.get("volume"))
        c = _f(s.get("close"))
        if vol_ma > 0 and v >= vol_ma * 1.5 and c > 0:
            big_days.append((v, c))
    if big_days:
        above = sum(1 for _v, c in big_days if (main_cost <= 0 or c >= main_cost))
        if above:
            score += 25
            reasons.append("近%d日 %d 个放量日，其中 %d 个收在主力成本上方（主力在运作）"
                           % (len(seg), len(big_days), above))
        else:
            score += 10
            reasons.append("近%d日 %d 个放量日但**均收在主力成本下方**（放量出货嫌疑）"
                           % (len(seg), len(big_days)))
    else:
        score += 5
        reasons.append("近%d日无放量日（主力活跃度低）" % len(seg))

    # ③ CMF（20）
    c_mf = cmf(snaps, 20)
    if c_mf > 0.05:
        score += 20
        reasons.append("CMF %.3f 资金净流入" % c_mf)
    elif c_mf > 0:
        score += 10
        reasons.append("CMF %.3f 略偏流入" % c_mf)
    elif c_mf > -0.05:
        score += 4
        reasons.append("CMF %.3f 略偏流出" % c_mf)
    else:
        reasons.append("CMF %.3f 资金净流出" % c_mf)

    # ④ OBV 趋势（15）
    obv = obv_series(snaps)
    if len(obv) >= 30:
        if obv[-1] > _ma(obv, 10) and _ma(obv, 10) > _ma(obv, 30):
            score += 15
            reasons.append("OBV 短中期均上行（资金持续进场）")
        elif obv[-1] > _ma(obv, 30):
            score += 8
            reasons.append("OBV 在中期均线上（偏多但未加速）")
        else:
            reasons.append("OBV 下行（资金在撤）")

    # ⑤ 量能活跃度（10）
    rv = rel_volume(snaps, 20)
    if rv >= 1.0:
        score += 10
        reasons.append("相对量比 %.2f（活跃）" % rv)
    elif rv >= 0.6:
        score += 6
        reasons.append("相对量比 %.2f（正常偏缩）" % rv)
    else:
        score += 2
        reasons.append("相对量比 %.2f（极度缩量）" % rv)

    score = int(max(0, min(100, score)))
    if score >= 70:
        verdict = "主力在场"
    elif score >= 45:
        verdict = "疑似撤退·观察"
    else:
        verdict = "主力已走"
    return {
        "score": score, "verdict": verdict, "reasons": reasons,
        "detail": {"main_cost": round(main_cost, 3), "close": round(last, 3),
                   "cmf": round(c_mf, 4), "rel_vol": round(rv, 2),
                   "big_days": len(big_days), "lookback": len(seg)},
    }


# ══════════════════════════ 机构扫货（吸筹）检测 ══════════════════════════

def clv_series(snaps: List[dict]) -> List[float]:
    """CLV 序列（收盘在高位→+1，低位→-1）。吸筹判据之一。"""
    return [clv(s) for s in (snaps or [])]


def institutional_accumulation(snaps: List[dict], lookback: int = 20) -> Dict:
    """检测**机构是否在扫货（吸筹）**。

    ## 有算法吗 —— 有，而且是成熟且互相印证的四个

    | 算法 | 干什么 | 本项目 |
    |---|---|---|
    | **A/D 线**（Chaikin 累积/派发）| 把收盘位置加权到成交量上，**专门用来识别吸筹/派发** | 本函数主判据 |
    | **CMF**（蔡金资金流）| A/D 的归一化滚动版，跨票可比 | 已实现 `cmf()` |
    | **OBV** | 收盘方向加权成交量，看趋势与背离 | 已实现 |
    | **VWAP 偏离** | 机构执行基准；价在 VWAP 上方=日内强势 | 已实现 `vwap()` |

    再加上 **Wyckoff 吸筹阶段**的量价特征（低位、温和放量、缩量回调、
    收盘持续在高位）作为结构确认。

    ## ★ 核心难点：吸筹与派发**长得几乎一样**，唯一区别是位置

    同样是"放量 + 收盘在高位"：
    - **低位** → 吸筹（机构在收）
    - **高位** → 派发（机构在倒）

    所以**位置必须作为第一判据**，且权重最高；高位时本函数会直接反向
    判定为 `distribution`（派发），而不是给一个"中性"分让人误读。

    @return {"score","phase"(accumulation/distribution/neutral),"reasons","detail"}
    """
    if len(snaps or []) < max(25, lookback + 5):
        return {"score": 0, "phase": "无数据", "reasons": ["样本不足"], "detail": {}}

    score = 0
    reasons: List[str] = []
    pos = position_of(snaps, 60)

    # ① 位置（25）—— 第一判据，权重最高
    if pos == "low":
        score += 25
        reasons.append("位置：低位（吸筹只发生在低位）")
    elif pos == "mid":
        score += 12
        reasons.append("位置：中部（非典型吸筹区）")
    else:
        score += 3
        reasons.append("位置：高位 —— 此处的放量更可能是**派发**而非吸筹")

    # ② A/D 线上行（20）
    ad = ad_line(snaps)
    if len(ad) >= 20:
        ad5, ad20 = _ma(ad, 5), _ma(ad, 20)
        if ad[-1] > ad5 > ad20:
            score += 20
            reasons.append("A/D 线短中期均上行（累积中）")
        elif ad[-1] > ad20:
            score += 10
            reasons.append("A/D 在中期均线上（偏累积）")
        else:
            reasons.append("A/D 线走平/下行（未见累积）")

    # ③ CMF（15）
    c_mf = cmf(snaps, 20)
    if c_mf > 0.05:
        score += 15
        reasons.append("CMF %.3f 资金净流入" % c_mf)
    elif c_mf > 0:
        score += 8
        reasons.append("CMF %.3f 略偏流入" % c_mf)
    else:
        reasons.append("CMF %.3f 净流出（不支持吸筹）" % c_mf)

    # ④ 收盘位置 CLV 持续偏正（15）—— 机构收筹的典型痕迹：
    #    盘中压着买、尾盘收上来，收盘常在全日偏高位置
    cl = clv_series(snaps[-5:])
    avg_clv = sum(cl) / len(cl) if cl else 0.0
    if avg_clv > 0.2:
        score += 15
        reasons.append("近5日收盘平均在当日高位（CLV %+.2f，尾盘承接明显）" % avg_clv)
    elif avg_clv > 0:
        score += 7
        reasons.append("近5日收盘略偏高（CLV %+.2f）" % avg_clv)
    else:
        reasons.append("近5日收盘偏低（CLV %+.2f，抛压占优）" % avg_clv)

    # ⑤ 缩量回调（15）—— 上涨放量、回调缩量 = 没人愿意卖
    seg = snaps[-lookback:]
    up_v, dn_v = [], []
    for i in range(1, len(seg)):
        c0 = _f(seg[i - 1].get("close"))
        c1 = _f(seg[i].get("close"))
        v = _f(seg[i].get("volume"))
        if c0 <= 0:
            continue
        (up_v if c1 > c0 else dn_v).append(v)
    if up_v and dn_v:
        if _ma(dn_v, len(dn_v)) < _ma(up_v, len(up_v)):
            score += 15
            reasons.append("回调缩量、上涨放量（卖压枯竭）")
        else:
            reasons.append("回调量能不小于上涨量（卖压仍在）")

    # ⑥ 温和放量非天量（10）—— 机构收筹要"不惊动市场"；天量多是派发或情绪盘
    rv = rel_volume(snaps, 20)
    if 1.2 <= rv <= 2.5:
        score += 10
        reasons.append("温和放量（量比 %.2f，符合机构慢慢收）" % rv)
    elif rv < 1.2:
        score += 4
        reasons.append("量能未放大（量比 %.2f）" % rv)
    else:
        reasons.append("量能过大（量比 %.2f，天量更像派发/情绪盘）" % rv)

    score = int(max(0, min(100, score)))

    # ★ 高位 + 资金流出/收盘偏低 → 直接判派发，而不是给中性分
    if pos == "high" and (c_mf < 0 or avg_clv < 0):
        phase = "distribution"
        reasons.append("⇒ 高位 + 资金流出/收盘偏低：**判定为派发（出货）**，非吸筹")
    elif score >= 65:
        phase = "accumulation"
    elif score >= 40:
        phase = "watch"
    else:
        phase = "neutral"

    return {
        "score": score, "phase": phase, "reasons": reasons,
        "detail": {"pos": pos, "cmf": round(c_mf, 4), "avg_clv": round(avg_clv, 3),
                   "rel_vol": round(rv, 2),
                   "ad_up": (len(ad) >= 20 and ad[-1] > _ma(ad, 20))},
    }


# ══════════════════════════ 「买入后能否顺利抛出」统计 ══════════════════════════

def suggest_buy_price(snaps: List[dict], main_cost: float = 0.0) -> Dict:
    """给出一个**偏保守的买入价参考**（不预测涨跌，只定位"有承接的价位"）。

    思路（用户第 3 问的直接落地）：
      - **VWAP(20)** = 近 20 日的成交量加权均价 → 这段时间市场的平均持仓成本
      - **主力成本** = 成交量前 30% 大成交日的加权价（项目已有 `_chip_dist`）
      - **近 20 日低点** → 下方支撑

    取这几者的**较低区间**作为参考：买在多数人的成本之下，
    才有"次日不割肉"的空间。

    @return {price, vwap20, main_cost, low20, note}
    """
    if not snaps:
        return {"price": 0.0, "note": "无数据"}
    c = _f(snaps[-1].get("close"))
    vw = vwap(snaps, 20)
    lows = [_f(s.get("low")) for s in snaps[-20:]]
    low20 = min([x for x in lows if x > 0] or [0.0])
    cands = [x for x in (vw, main_cost, low20) if x > 0]
    price = min(cands) if cands else c
    return {
        "price": round(price, 3), "vwap20": round(vw, 3),
        "main_cost": round(main_cost, 3), "low20": round(low20, 3),
        "last": round(c, 3),
        "note": "参考买点 = min(VWAP20, 主力成本, 20日低点)；买在多数人成本之下才留出次日空间",
    }


def next_day_exit_stats(snaps: List[dict], buy_price: float = 0.0,
                        fee_pct: float = 0.10, window: int = 250,
                        near_pct: float = 0.0) -> Dict:
    """**次日「顺利抛出（至少不割肉）」的历史概率**。

    ## 回答用户第 3 问

    > 「能否根据历史交易波动（比如平均每天成交量比较大的价格、最高价、最低价等），
    >  判断我们买入后以什么价格买入、第二天能够顺利抛出、至少不需要割肉？」

    ## 口径（刻意只看"能不能走"，不看"能不能赚"）

    判定：次日 **high ≥ 买入价 × (1 + fee_pct)** → 视为"可顺利抛出"
    （覆盖双边费用后不亏）。

    为什么用 high 而不是 close：
    **能不能走** 取决于盘中是否触及过那个价（可成交），
    而 close 只代表收盘那一刻 —— 用 close 会系统性低估可卖出机会。
    （与项目 `_intraday.tradable_highs` 的「可成交最高价」口径同源：
     那里还额外剔除"人手速来不及卖"的瞬时尖刺，本函数是日K近似版。）

    @param buy_price 仅用于 `near_pct` 过滤；0 = 用 `suggest_buy_price` 的参考价
    @param fee_pct   双边费用%（含佣金+印花税+滑点）。**你免5，按实际填**，默认 0.10%
    @param window    回看多少个交易日
    @param near_pct  >0 时只统计收盘价与 buy_price 相差在 ±near_pct% 内的日子
                     （价位分布更贴近，但样本变少）；0 = 全部历史，样本最多最稳
    @return {n, prob, avg_next_high_pct, ...}；样本不足返回 n=0
    """
    if len(snaps or []) < 30:
        return {"n": 0, "prob": 0.0, "note": "样本不足30日"}
    if buy_price <= 0:
        buy_price = suggest_buy_price(snaps).get("price") or 0.0
    if buy_price <= 0:
        return {"n": 0, "prob": 0.0, "note": "无法给出参考买入价"}

    seg = snaps[-window:] if window > 0 else snaps
    ratio = 1.0 + fee_pct / 100.0

    # ★ 成本必须**逐样本**取当日收盘价，不能用全局 buy_price。
    #   第一版就写错了：拿历史低价日的次日高点去比"今天的参考买入价"，
    #   算出「次日最高平均 -8.26%、概率 2.8%」这种荒谬结果 ——
    #   因为那些样本日本身价格就远低于今天。
    hit = 0          # 次日 high ≥ 当日成本×ratio（可顺利抛出）
    closes_ok = 0    # 更严格：次日 close 也在成本之上
    tot = 0
    gains = []       # 次日 high 相对当日成本的涨幅%
    for i in range(len(seg) - 1):
        c = _f(seg[i].get("close"))
        if c <= 0:
            continue
        # 可选：只保留收盘价与参考买入价接近的日子（限定价位分布）
        if near_pct > 0 and buy_price > 0:
            if abs(c - buy_price) / buy_price * 100.0 > near_pct:
                continue
        nh = _f(seg[i + 1].get("high"))
        nc = _f(seg[i + 1].get("close"))
        if nh <= 0:
            continue
        need_i = c * ratio
        tot += 1
        if nh >= need_i:
            hit += 1
        if nc >= need_i:
            closes_ok += 1
        gains.append((nh / c - 1.0) * 100.0)

    if tot == 0:
        return {"n": 0, "prob": 0.0, "buy_price": round(buy_price, 3),
                "note": "历史上没有出现过该买入价附近的情形（可能买点过低）"}
    return {
        "n": tot,
        "prob": round(hit / tot * 100.0, 1),                 # 次日可顺利抛出（不割肉）概率%
        "prob_close": round(closes_ok / tot * 100.0, 1),      # 更严格：次日收盘仍在成本之上%
        "avg_next_high_pct": round(sum(gains) / len(gains), 2),
        "best_next_high_pct": round(max(gains), 2),
        "worst_next_high_pct": round(min(gains), 2),
        "buy_price": round(buy_price, 3),
        "fee_pct": fee_pct,
        "note": "概率基于历史同价位情形统计，非预测；样本<30 不可信",
    }


# ══════════════════════════ 综合：是否"今天能碰" ══════════════════════════

def can_touch(snaps: List[dict], pf: Optional[Dict] = None, fund: Optional[Dict] = None,
              rsi: float = 0.0, market_bearish: bool = False) -> Dict:
    """综合判定「这只票今天能不能碰」（文档1 的口径）。

    文档1 的判定顺序：
      1. 基本面否决 → 直接划掉
      2. 「绿转红 + 顶背离」→ **诱多高发区，不是买点**（顶背离=涨势动能衰竭，
         逆着它低吸是和自己的系统对赌）
      3. 大盘顶背离 → 不加仓，新开仓只能小仓位试仓

    @return {"ok": bool, "level": ok|watch|veto, "reasons": [...]}
    """
    pf = pf or {}
    reasons: List[str] = []
    level = "ok"

    g = fundamental_gate(pf, fund or {})
    if g["verdict"] == "veto":
        return {"ok": False, "level": "veto",
                "reasons": ["基本面否决"] + g["reasons"]}
    if g["verdict"] == "warn":
        level = "watch"
        reasons.extend(g["reasons"])

    warn = distribution_warning(snaps, rsi=rsi)
    if warn:
        level = "watch" if level == "ok" else level
        reasons.extend(["派发预警：" + w for w in warn])
    if obv_divergence(snaps, 20) == "top":
        # ★ 文档1：顶背离 + 低位"绿转红"是最大陷阱，不是买点
        level = "watch" if level == "ok" else level
        reasons.append("顶背离：涨势动能衰竭，逆势低吸等于和系统对赌")

    if market_bearish:
        level = "watch" if level == "ok" else level
        reasons.append("大盘 BEARISH/顶背离：不加仓，新开仓仅小仓位试仓")

    return {"ok": level == "ok", "level": level, "reasons": reasons}
