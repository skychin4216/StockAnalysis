# -*- coding: utf-8 -*-
"""成交可行性 + 交易成本模型 —— 出处：qlib `qlib/backtest/exchange.py :: Exchange`

## 解决什么问题
回测里"按任意价都能成交"是最大的乐观来源。qlib 的 Exchange 把
**涨跌停不能成交 / 停牌不可交易 / 滑点 / 佣金印花税 / 最小交易单位** 都建模进去。
本模块是它的本仓库精简版，供 `_full_cycle_backtest.simulate_trade` 统一调用。

## 口径（A 股）
- 涨跌幅限制：主板 ±10%；创业板 300/301 与科创板 688/689 ±20%；北交所 8/4 开头 ±30%
- **买入不可成交**：开盘价已在涨停（`open >= 涨停价`，你抢不到）或当日停牌（volume<=0）
- **卖出不可成交**：开盘价已在跌停（`open <= 跌停价`，卖不掉）或停牌 → 顺延到下一可成交日
- 成本：佣金 万 2.5（最低 5 元）+ 印花税 卖出 0.05% + 过户费 0.001%（双边）+ 滑点单边 0.1%
  （印花税 2023-08-28 起减半为 0.05%；佣金/印花税可被 `backtest_params.json.fee` 覆盖）

## 开关
`BT_EXCHANGE=0` 可关掉（复现历史"任意价成交 + 无成本"口径）；默认开启。
关掉时 `apply()` 原样返回，`buyable()/sellable()` 恒 True。
"""
import os

ENABLED = os.environ.get("BT_EXCHANGE", "1") not in ("0", "off", "false", "False")

COMMISSION_RATE = 0.00025      # 万 2.5
COMMISSION_MIN = 5.0           # 单笔最低 5 元
STAMP_TAX = 0.0005             # 卖出印花税 0.05%（2023-08-28 减半后）
TRANSFER_FEE = 0.00001         # 过户费 0.001%（沪深双边）
SLIPPAGE = 0.001               # 单边滑点 0.1%
LOT_SIZE = 100                 # A 股一手 100 股


def _bare(code):
    c = str(code or "").lower()
    return c[2:] if len(c) > 6 else c


def limit_pct(code):
    """涨跌幅限制（小数）。ST 股无法从代码判断，按普通主板 10% 处理（保守度略低）。"""
    b = _bare(code)
    if b.startswith(("300", "301", "688", "689")):
        return 0.20
    if b.startswith(("8", "4")):
        return 0.30
    return 0.10


def limit_prices(prev_close, code):
    """(涨停价, 跌停价)，按交易所规则四舍五入到分。"""
    if not prev_close or prev_close <= 0:
        return None, None
    p = limit_pct(code)
    return round(prev_close * (1 + p), 2), round(prev_close * (1 - p), 2)


def buyable(day, prev_close, code):
    """能否在今日开盘买入 → (bool, reason)。"""
    if not ENABLED:
        return True, ""
    if not day:
        return False, "无数据"
    if float(day.get("volume") or 0) <= 0:
        return False, "停牌"
    op = float(day.get("open") or 0)
    if op <= 0:
        return False, "无开盘价"
    up, _ = limit_prices(prev_close, code)
    if up and op >= up - 1e-6:
        return False, "开盘涨停"
    return True, ""


def sellable(day, prev_close, code):
    """能否在今日开盘/盘中卖出 → (bool, reason)。"""
    if not ENABLED:
        return True, ""
    if not day:
        return False, "无数据"
    if float(day.get("volume") or 0) <= 0:
        return False, "停牌"
    op = float(day.get("open") or 0)
    if op <= 0:
        return False, "无开盘价"
    _, dn = limit_prices(prev_close, code)
    if dn and op <= dn + 1e-6:
        return False, "开盘跌停"
    return True, ""


def fees(entry, exit_px, qty=LOT_SIZE * 10):
    """双边费用（元）。qty 默认 1000 股（10 手）—— 费率按金额、佣金有 5 元下限，故须给量。"""
    buy_amt = entry * qty
    sell_amt = exit_px * qty
    f = max(COMMISSION_MIN, buy_amt * COMMISSION_RATE) + buy_amt * TRANSFER_FEE
    f += max(COMMISSION_MIN, sell_amt * COMMISSION_RATE) + sell_amt * STAMP_TAX
    f += sell_amt * TRANSFER_FEE
    return f


def apply(entry, exit_px, code="", qty=LOT_SIZE * 10, gross_ret=None):
    """把毛收益换成**净收益**（含滑点+费用）。返回 (net_ret%, cost_pct)。

    口径：**在毛收益上减去成本百分点**，而不是用 (exit/entry-1) 重算 ——
    因为中/长线的 `ret` 里含做T收益（现金账户），重算会把它丢掉（2026-10-28 踩过）。
    滑点单边 0.1% → 双边约 -0.2%；费用约 0.15%（佣金万2.5+印花税0.05%+过户费）。
    """
    if not ENABLED or not entry or entry <= 0 or exit_px is None:
        return gross_ret, 0.0
    eff_in = entry * (1 + SLIPPAGE)
    eff_out = exit_px * (1 - SLIPPAGE)
    slip_cost = ((eff_out / eff_in) - (exit_px / entry)) * 100      # 负数
    fee_cost = fees(eff_in, eff_out, qty) / (eff_in * qty) * 100     # 正数
    cost_pct = -slip_cost + fee_cost
    g = gross_ret if gross_ret is not None else (exit_px / entry - 1) * 100
    if g is None:
        return None, round(cost_pct, 3)
    return g - cost_pct, round(cost_pct, 3)
