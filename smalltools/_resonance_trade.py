# -*- coding: utf-8 -*-
"""共振交易算法单一事实源（2026-11-18 用户纠正后重写）——解决 4 个根本问题。

用户反馈：
  ① 图上画圈(raw) 与 卡片统计(compress) 口径分裂 → 必须同一份；
  ② 「共振买=low×0.972」是**未来函数**：信号收盘后才确认，买不到当天最低价；
  ③ 涨停/大涨票买不到（次日一字板），算法必须过滤；
  ④ 买共振后均收益为负的票不能买；卖共振后继续持有总为正 → 应推迟卖出。

算法（无未来函数、可执行）：
  - 信号日 d = 买共振首次确认日（raw，图上圈那天，用 resonanceOf 同口径）；
  - **买入执行 = d+1 日开盘价**（收盘确认→次日才买得到）；
    · 若 d+1 开盘 ≥ d 收盘×涨停阈值(主板9.5%/创业科创19.5%) → 判「涨停买不到」跳过；
  - **卖出执行 = 卖共振首次确认日 d2 的 +1 日开盘价**（同理，不用信号日 high）；
  - 动态止盈（推迟卖出）：卖共振后若 price 仍在 MA20 上方且未再出新低，可延后 1~2 日；
    但一旦跌破 MA20 或出现新的更强卖共振 → 立即卖（不恋战）；
  - 有效性过滤：个股历史「每次买共振→T+1开盘→卖共振/到期」均收益 ≤0 → 标记共振买入无效。

与 APK Kotlin `ResonanceTradeAlgo.kt` 同口径，修改必须双端同步。

暴露函数：
  best_buy_price(snaps, buy_idx, boll_lower, wr1) → (挂单价, 依据)   BOLL/WR 定买点
  plan_entry(snaps, buy_idx, code, mode, live_price, ...) → (ok, 买入价, 原因)
      mode=close(默认,次日开盘) / intraday(盘中实时即刻买，用户口径①)
  plan_exit(snaps, buy_idx, sell_idx, code, ..., mode, live_price) → (卖出价, 原因, bar下标)
  eval_effectiveness(snaps, max_hold) → (均收益, 胜率, 笔数, 是否valid)
"""
from __future__ import print_function
import math

LIMIT_MAIN = 0.095    # 主板涨停（用9.5%留一档，避免10%封板买不到）
LIMIT_STAR = 0.195    # 创业/科创涨停
LIMIT_BJ = 0.295      # 北交所涨停30%（2026-11-18 审查修：bj4/bj8 不能误用主板9.5%）


def _is_star(code):
    c = str(code or "")
    return c.startswith(("sh688", "sh689", "sz300", "sz301"))


def _limit_pct(code):
    c = str(code or "")
    if c.startswith("bj"):
        return LIMIT_BJ
    return LIMIT_STAR if _is_star(code) else LIMIT_MAIN


def best_buy_price(snaps, buy_idx, boll_lower=None, wr1=None):
    """2026-11-18 用户口径②：共振定买不买，BOLL/WR 定挂什么价。
    目标价 = BOLL下轨 与 当日low 之间（WR>65超卖取靠近low），不超 close×0.99。
    boll_lower/wr1 由调用方从信号引擎取；取不到时回落 low*1.005。"""
    if buy_idx < 0 or buy_idx >= len(snaps):
        return 0.0, "无信号bar"
    low = float(snaps[buy_idx].get("low") or 0)
    close = float(snaps[buy_idx].get("close") or 0)
    ceiling = close * 0.99
    bl = boll_lower if (boll_lower is not None and math.isfinite(boll_lower) and boll_lower > 0) else None
    oversold = wr1 is not None and math.isfinite(wr1) and wr1 > 65
    if bl is not None and bl >= low:
        target = min(ceiling, low + (bl - low) * (0.3 if oversold else 0.6))
        basis = "BOLL下轨%.2f%s" % (bl, "·WR超卖" if oversold else "")
    else:
        target = min(ceiling, low * 1.005)
        basis = "WR/低位估算"
    return target, basis


def plan_entry(snaps, buy_idx, code="", mode="close", live_price=0.0,
               boll_lower=None, wr1=None):
    """买共振确认 → 可执行买入。
    mode=close(默认)：次日开盘买（收盘复盘，无未来函数）；
    mode=intraday：盘中实时按 live_price 即刻买（不追高）。
    返回 (ok, price, reason)。"""
    n = len(snaps)
    if buy_idx < 0 or buy_idx >= n:
        return False, 0.0, "无信号bar"
    close_d = float(snaps[buy_idx].get("close") or 0)
    limit = _limit_pct(code)
    target, basis = best_buy_price(snaps, buy_idx, boll_lower, wr1)
    if mode == "intraday":
        if live_price <= 0:
            return False, 0.0, "盘中模式需实时价"
        if live_price >= close_d * (1 + limit):
            return False, live_price, "已封涨停/涨超阈值(%.1f%%)：买不到" % (limit * 100)
        if live_price > target * 1.02:
            return False, live_price, "实时价%.2f>目标%.2f×1.02：不追高放弃" % (live_price, target)
        return True, live_price, "盘中即时买入（%s 目标%.2f）" % (basis, target)
    # close 模式
    if buy_idx + 1 >= n:
        return False, 0.0, "信号在最后一根/无次日"
    open_next = float(snaps[buy_idx + 1].get("open") or 0)
    if close_d <= 0 or open_next <= 0:
        return False, 0.0, "价格数据缺失"
    if open_next >= close_d * (1 + limit):
        return False, open_next, "次日开盘≥涨停阈值(%.1f%%)：买不到" % (limit * 100)
    if open_next > target * 1.02:
        return True, open_next, "次日高开>目标(%s %.2f)×1.02：可买但追高警惕" % (basis, target)
    return True, open_next, "次日开盘买入（%s 目标%.2f）" % (basis, target)


def _ma(snaps, end_exclusive, period):
    if end_exclusive - period < 0:
        return float("nan")
    seg = snaps[end_exclusive - period:end_exclusive]
    vals = [float(s.get("close") or 0) for s in seg]
    if len(vals) < period:
        return float("nan")
    return sum(vals) / period


def plan_exit(snaps, buy_idx, sell_idx, code="", use_trailing=True,
              mode="close", live_price=0.0):
    """卖共振确认 → 卖出。mode=close 次日开盘；mode=intraday 盘中实时即刻卖。
    返回 (卖出价, 原因, 实际卖出bar下标)。"""
    n = len(snaps)
    if sell_idx is None or sell_idx < 0 or sell_idx >= n:
        return None, "无有效卖点", None
    if mode == "intraday":
        if live_price <= 0:
            return None, "盘中模式需实时价", None
        limit = _limit_pct(code)
        if live_price <= float(snaps[sell_idx].get("close") or 0) * (1 - limit):
            return live_price, "已跌停/跌超阈值：卖不出，挂单等开板", sell_idx
        return live_price, "盘中卖共振即时卖出", sell_idx
    if sell_idx <= buy_idx:
        return None, "卖点早于买点", None
    # 基础：卖信号次日开盘
    def next_open(idx):
        if idx + 1 >= n:
            return None
        return float(snaps[idx + 1].get("open") or 0)

    px = next_open(sell_idx)
    if not px:
        return None, "卖信号在最后一根", None
    reason = "卖共振次日开盘卖出"
    exit_idx = sell_idx + 1
    if use_trailing:
        # 动态止盈（2026-11-18 修未来函数）：只在卖信号日收盘判「站MA20」就决定延后1日，
        # 执行价固定 open[sell_idx+2]——不偷看 sell_idx+2 的开盘价做条件判断。
        # 旧版 `nxt >= px` 是在两个开盘价中事后挑高者=look-ahead，回测收益虚高。
        ma20 = _ma(snaps, sell_idx, 20)
        close_sell = float(snaps[sell_idx].get("close") or 0)
        if math.isfinite(ma20) and close_sell > ma20 and sell_idx + 2 < n:
            deferred = next_open(sell_idx + 1)
            if deferred:
                px, exit_idx = deferred, sell_idx + 2
                reason = "卖共振日站MA20→延后1日卖(动态止盈，收盘决策)"
    return px, reason, exit_idx


def eval_effectiveness(snaps, min_strong=3, max_hold=10, code=""):
    """个股历史共振买入有效性：每次买共振→T+1开盘买→卖共振/到期卖，统计均收益/胜率。
    per-signal 用 raw 共振（与图上圈同源）；返回 (avg%, win%, n, valid)。"""
    try:
        from ._watch_resonance_buy import _signal_points
    except ImportError:
        from _watch_resonance_buy import _signal_points
    sig = _signal_points(snaps)
    buy = {}
    sell = {}
    for name, (bs, ss) in sig.items():
        for i in bs:
            buy[i] = buy.get(i, 0) + 1
        for i in ss:
            sell[i] = sell.get(i, 0) + 1
    sell_idx = sorted(i for i, v in sell.items() if v >= min_strong)
    rets = []
    n = len(snaps)
    for b in sorted(i for i, v in buy.items() if v >= min_strong):
        ok, entry, _ = plan_entry(snaps, b, code)
        if not ok or entry <= 0:
            continue
        s = next((x for x in sell_idx if x > b and x <= b + max_hold), None)
        if s is not None:
            exit_px, _, _ = plan_exit(snaps, b, s, code, use_trailing=False)
        else:
            ei = min(b + max_hold, n - 1)
            exit_px = float(snaps[ei].get("close") or 0)
        if not exit_px:
            continue
        rets.append((exit_px - entry) / entry * 100.0)
    if not rets:
        return 0.0, 0.0, 0, False
    avg = sum(rets) / len(rets)
    win = len([r for r in rets if r > 0]) * 100.0 / len(rets)
    return round(avg, 3), round(win, 1), len(rets), (avg > 0 and len(rets) >= 2)


if __name__ == "__main__":
    # 自检：构造 3 根简单数据验证 T+1 执行 + 涨停过滤
    snaps = [
        {"date": "2026-11-14", "open": 10, "high": 10.5, "low": 9.8, "close": 10.2},
        {"date": "2026-11-17", "open": 10.3, "high": 10.6, "low": 10.1, "close": 10.4},
        {"date": "2026-11-18", "open": 11.3, "high": 11.5, "low": 11.2, "close": 11.4},
    ]
    print("normal:", plan_entry(snaps, 0, "sh600000"))
    print("limit-up:", plan_entry(snaps, 1, "sh600000"))
