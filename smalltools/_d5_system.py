# -*- coding: utf-8 -*-
"""D+5 正增长短线交易体系 —— 强势股缩量回调低吸。

依据 `E:\\Android\\选股思路\\D5正增长短线交易体系.md` 实现，供回测(_bt_d5.py)与
选股主链(usecase_pipeline 的 d5_pullback 节点)共用同一份口径。

分层（前一层不过关就不进入下一层）：
  ① 大盘环境闸：指数 > MA20 + 市场 breadth(站上MA20占比) → 不合格当日不新开仓
  ② 板块：近5日动量前 topN → 取前 maxSectors；板块内过半成分站上 MA20
  ③ 个股：趋势成立(MA20向上 且 收盘>MA60) + 20日涨幅前 percentile 且 ≤ maxGain20
          + 缩量回调(回调幅度 ≤ 前段涨幅 maxPullbackRatio，回调日均量 < 5日均量)
  ④ 买点：止跌K线(长下影/十字星/阳包阴) → 次日放量阳线(收盘>前一日高点、量>前量)
          且 高开 ≤ maxGapUp → 次日收盘买入
  ⑤ 卖出：价格止损(-3%) > 时间止损(D+2仍亏减半 / D+3仍亏清仓) > 止盈(+3%减半 / +5%清仓)
          D+5 无条件清仓

成功口径：净收益 > +1%（扣 COST 摩擦成本）。文档明确：低于此值的"账面正收益"不计成功。
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

COST = 0.2            # 买+卖 摩擦成本(%) 合计（佣金+过户+印花+滑点）
IDX_CODE = "sh000001"

# 默认参数（对应文档 §4 各层阈值）
DEF = dict(
    idxMa=20,             # ① 大盘 MA 周期
    breadthMin=0.30,      # ① 全池站上 MA20 占比下限（ breadth 代理，替代"涨停家数>50"）
    topSectors=10,        # ② 取动量前 10 板块
    maxSectors=3,         # ② 同时跟踪不超过 3 个板块
    sectorMaRatio=0.5,    # ② 板块内站上 MA20 成分占比下限
    maFast=10, maMid=20, maSlow=60,   # ③ 均线
    gainPercentile=0.20,  # ③ 20日涨幅位于前 20%
    maxGain20=30.0,       # ③ 20日内涨幅上限(%，§5.2 不买连续大涨后的票)
    maxPullbackRatio=0.5, # ③ 回调幅度 ≤ 前段涨幅的 50%
    volShrink=1.0,        # ③ 回调日均量 < 5日均量 × volShrink
    minAmount=2e8,        # ③ 日成交额下限(元)
    maxGapUp=2.0,         # ④ 开盘高开上限(%)
    entryMode="t1_close", # ④ 买入时点: t_close=止跌K线日收盘低吸 / t1_open=次日开盘(不高开就买,§6)
                          #            t1_close=次日放量阳线确认收盘买(§4.4)
    stopLoss=-3.0,        # ⑤ 价格止损(%)
    tp1=3.0,              # ⑤ 止盈减半(%)
    tp2=5.0,              # ⑤ 止盈清仓(%)
    maxHold=5,            # ⑤ 最多持有交易日（超短=3 / 短线=5；不是必须持有满，是上限）
    winPct=1.0,           # 成功口径（用户 2026-09-27 定）：卖出价/买入价 ≥ 1.01 算成功
                          #   用户口径：首选 1.02 倍（1万赚200）；若胜率过低则放宽到 1.01 倍。
                          #   实测（全历史 1819 笔，较高位卖）：1.02 倍仅 31.8%，1.01 倍 59.6%
                          #   → 按用户授权取 1.01 倍。改 --win-pct 2 可回到 1.02 倍。
    exitAt="close",       # 卖出价模型（用于到期清仓 / 时间止损等主动卖出）：
                          #   close=收盘价（保守基准）
                          #   mid  =(最高+收盘)/2（用户实际：预测后提前挂单，卖在当日较高位置）
                          #   high =当日最高（乐观上限，需预测极准才成立）
)


# ══════════════════ 基础工具 ══════════════════
def norm(code):
    c = str(code or "")
    return c[2:] if c[:2] in ("sh", "sz") else c


def ma(cl, n):
    """cl 为收盘价序列（按时间升序），返回最后 n 日均值；不足返回 None。"""
    if len(cl) < n:
        return None
    return sum(cl[-n:]) / n


def _o(s):
    return float(s.get("open") or 0)


def _h(s):
    return float(s.get("high") or 0)


def _l(s):
    return float(s.get("low") or 0)


def _c(s):
    return float(s.get("close") or 0)


def _v(s):
    return float(s.get("volume") or 0)


def exit_price(day, mode="close"):
    """主动卖出价的成交价模型。

    close = 收盘价（保守基准，不依赖任何预测能力）
    mid   = (最高 + 收盘)/2 —— 对应"预测次日波动区间后提前挂单，卖在当日较高位置"
    high  = 当日最高（乐观上限，只有预测极准时才成立，仅作敏感度参考）
    """
    c, h = _c(day), _h(day)
    if mode == "high":
        return h
    if mode == "mid":
        return (h + c) / 2.0
    return c


# ══════════════════ ① 大盘环境闸 ══════════════════
def market_env(cache, asof, breadth_codes=None, p=None):
    """返回 (ok, reason)。breadth_codes 为用于统计 breadth 的个股代码列表。"""
    p = p or DEF
    idx_snaps = (cache.get(IDX_CODE) or {}).get("snaps") or []
    idx = [s for s in idx_snaps if s["date"] <= asof]
    if len(idx) < p["idxMa"] + 5:
        return False, "指数数据不足"
    cl = [_c(s) for s in idx]
    ma_n = ma(cl, p["idxMa"])
    if ma_n is None or cl[-1] < ma_n:
        return False, "指数<%d日线" % p["idxMa"]
    # breadth 代理（文档"涨停家数>50/跌停<10"的可用替代）
    if breadth_codes:
        up = tot = 0
        for c in breadth_codes:
            sn = (cache.get(c) or {}).get("snaps") or []
            sub = [s for s in sn if s["date"] <= asof]
            if len(sub) < p["maMid"]:
                continue
            tot += 1
            ccl = [_c(s) for s in sub]
            m = ma(ccl, p["maMid"])
            if m and ccl[-1] > m:
                up += 1
        if tot >= 20 and up / max(tot, 1) < p["breadthMin"]:
            return False, "breadth%.0f%%<%.0f%%" % (up / max(tot, 1) * 100,
                                                    p["breadthMin"] * 100)
    return True, "OK"


# ══════════════════ ② 板块 ══════════════════
def sector_rank(cache, asof, sec2codes, p=None):
    """返回 [(板块, 5日动量均值%)] 降序，仅保留成分站上 MA20 占比达标的板块。"""
    p = p or DEF
    out = []
    for sec, codes in (sec2codes or {}).items():
        moms, above, tot = [], 0, 0
        for c in codes:
            sn = _snaps_asof(cache, c, asof)
            if len(sn) < p["maMid"] or len(sn) < 6:
                continue
            tot += 1
            ccl = [_c(s) for s in sn]
            m = ma(ccl, p["maMid"])
            if m and ccl[-1] > m:
                above += 1
            prev = ccl[-6]
            if prev:
                moms.append((ccl[-1] / prev - 1.0) * 100)
        if not moms or tot < 3:
            continue
        if above / max(tot, 1) < p["sectorMaRatio"]:
            continue
        out.append((sec, sum(moms) / len(moms)))
    out.sort(key=lambda x: -x[1])
    return out[:p["topSectors"]]


def _snaps_asof(cache, code, asof):
    sn = (cache.get(code) or {}).get("snaps") or []
    return [s for s in sn if s["date"] <= asof]


# ══════════════════ ③ 个股筛选 ══════════════════
def trend_ok(sn, p=None):
    """趋势成立：MA20 向上 且 收盘 > MA60。"""
    p = p or DEF
    if len(sn) < p["maSlow"] + 6:
        return False
    ccl = [_c(s) for s in sn]
    ma20 = ma(ccl, p["maMid"])
    ma20_prev = ma(ccl[:-5], p["maMid"])
    ma60 = ma(ccl, p["maSlow"])
    if not (ma20 and ma20_prev and ma60):
        return False
    return (ma20 > ma20_prev) and (ccl[-1] > ma60)


def pullback_ok(sn, p=None):
    """缩量回调：回调幅度 ≤ 前段涨幅 maxPullbackRatio，且回调日均量 < 5日均量。

    前段涨幅 = 近 lookback 内最高收盘 - 其之前的低点；回调幅度 = 最高收盘 - 当前收盘。
    """
    p = p or DEF
    look = 20
    if len(sn) < p["maSlow"] + look:
        return False
    ccl = [_c(s) for s in sn]
    win = ccl[-look:]
    hi = max(win)
    hi_i = len(ccl) - look + win.index(hi)
    # 该高点之前的低点（前段涨幅起点）
    seg = ccl[max(0, hi_i - look):hi_i + 1]
    if len(seg) < 3:
        return False
    lo = min(seg)
    rise = hi - lo
    pull = hi - ccl[-1]
    if rise <= 0 or pull <= 0:
        return False                       # 非"上涨后回调"形态
    if pull > rise * p["maxPullbackRatio"]:
        return False                       # 回调过深，趋势可能已坏
    # 缩量：回调段（高点之后）日均量 < 高点前 5 日均量
    vols = [_v(s) for s in sn]
    pre = vols[max(0, hi_i - 5):hi_i]
    post = vols[hi_i:]
    if not pre or not post:
        return False
    if sum(post) / len(post) >= (sum(pre) / len(pre)) * p["volShrink"]:
        return False
    return True


def gain20(sn):
    """近20日涨幅%。"""
    if len(sn) < 21:
        return None
    prev = _c(sn[-21])
    return (_c(sn[-1]) / prev - 1.0) * 100 if prev else None


# ══════════════════ ④ 买点 ══════════════════
def is_stop_fall_kline(prev, s):
    """止跌K线：长下影 / 十字星 / 阳包阴。"""
    o, h, l, c = _o(s), _h(s), _l(s), _c(s)
    rng = h - l
    body = abs(c - o)
    if rng <= 0:
        return False
    lower = min(o, c) - l
    # 长下影：下影 ≥ 2×实体 且 下影占全幅 ≥ 40%
    if body > 0 and lower >= 2 * body and lower / rng >= 0.4:
        return True
    # 十字星：实体占全幅 ≤ 10%
    if body / rng <= 0.1:
        return True
    # 阳包阴
    if prev and _c(prev) < _o(prev) and c > o and c >= _o(prev) and o <= _c(prev):
        return True
    return False


def confirm_day(prev, s, p=None):
    """次日放量阳线确认：收盘 > 前一日高点、量 > 前量、高开 ≤ maxGapUp。"""
    p = p or DEF
    if not prev:
        return False
    prev_close = _c(prev)
    if prev_close <= 0:
        return False
    if _o(s) > prev_close * (1 + p["maxGapUp"] / 100.0):
        return False                        # 高开>2% 放弃（防止买在情绪高点）
    if _c(s) <= _h(prev):
        return False                        # 收盘未高于前一日高点
    if _v(s) <= _v(prev):
        return False                        # 未放量
    return True


# ══════════════════ ⑤ D+5 卖出纪律 ══════════════════
def simulate_d5(snaps, entry_idx, entry, p=None, start_k=1):
    """按文档纪律模拟出场。

    entry_idx=买入日下标，entry=买入价。
    start_k=1 → 收盘价买入（D+1 从次日起算）；start_k=0 → 开盘价买入（当日剩余时间即可触发止损）。
    返回 dict(ret=净收益%, days=持仓天数, reason=离场原因)。
    优先级：价格止损 > 时间止损 > 止盈；D+5 无条件清仓。
    """
    p = p or DEF
    mh = int(p.get("maxHold", 5))      # 最多持有交易日（超短3 / 短线5）
    em = str(p.get("exitAt") or "close")   # 卖出价模型 close/mid/high
    qty = 1.0
    realized = 0.0
    halved = False
    stop_px = entry * (1 + p["stopLoss"] / 100.0)
    tp1_px = entry * (1 + p["tp1"] / 100.0)
    tp2_px = entry * (1 + p["tp2"] / 100.0)
    last_k = 0
    for k in range(start_k, mh + 1):
        j = entry_idx + k
        if j >= len(snaps):
            break
        d = snaps[j]
        last_k = k
        # ① 价格止损（最高优先级）
        if _l(d) <= stop_px:
            px = _o(d) if _o(d) <= stop_px else stop_px
            realized += qty * (px / entry - 1) * 100
            return dict(ret=realized - COST, days=k, reason="价格止损")
        # ② 止盈：+5% 清仓 / +3% 减半
        if qty > 0 and _h(d) >= tp2_px:
            realized += qty * p["tp2"]
            return dict(ret=realized - COST, days=k, reason="止盈+5%")
        if qty > 0 and not halved and _h(d) >= tp1_px:
            realized += 0.5 * p["tp1"]
            qty -= 0.5
            halved = True
            stop_px = entry          # §4.5：+3% 减半后，剩余仓位止损上移至成本价
        # ③ 时间止损 / 止损上移（按当日收盘判定）
        if qty > 0:
            pnl = (exit_price(d, em) / entry - 1) * 100
            # §4.5：D+2 已盈利 → 止损上移至成本价，锁定不亏
            if k == 2 and pnl > 0:
                stop_px = max(stop_px, entry)
            if k == 2 and pnl < 0:
                realized += qty * 0.5 * pnl      # D+2 未转强 → 减半
                qty -= qty * 0.5
            if k == 3 and qty > 0 and pnl < 0:
                realized += qty * pnl            # D+3 仍亏 → 清仓
                return dict(ret=realized - COST, days=k, reason="时间止损D+3")
        # ④ 到期无条件清仓（超短 D+3 / 短线 D+5）
        if k == mh and qty > 0:
            realized += qty * ((exit_price(d, em) / entry - 1) * 100)
            return dict(ret=realized - COST, days=k, reason="D+%d清仓" % mh)
    if qty > 0:
        j = min(entry_idx + mh, len(snaps) - 1)
        realized += qty * ((exit_price(snaps[j], em) / entry - 1) * 100)
        return dict(ret=realized - COST, days=last_k or mh, reason="D+%d清仓" % mh)
    return dict(ret=realized - COST, days=last_k or mh, reason="已平仓")
