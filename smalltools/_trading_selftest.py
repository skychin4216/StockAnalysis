# -*- coding: utf-8 -*-
"""统一交易接口自测（2026-10-31）。

覆盖三条链路 + 撮合规则，全部用临时账户（不污染 data/_vpaper_state.json），
`paper` 模式会写 data/_paper_account.json，脚本前后自动备份/还原。

用法：
    python smalltools/_trading_selftest.py            # 全部用例
    python smalltools/_trading_selftest.py -v         # 打印每步细节
退出码：0 = 全通过，1 = 有失败。
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (HERE, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import trading_api as T                                  # noqa: E402
from securities.models import Order, Quote                # noqa: E402

_PASS, _FAIL = [], []
_VERBOSE = "-v" in sys.argv


def check(name: str, cond: bool, detail="") -> None:
    (_PASS if cond else _FAIL).append(name)
    if cond:
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s   -> %s" % (name, detail))


def _tmp(name: str) -> str:
    return os.path.join(tempfile.mkdtemp(prefix="tapi_"), name)


def _q(code: str, px: float, prev: float) -> Quote:
    return Quote(code=code, name="测试股", price=px, prev_close=prev,
                 high=px, low=px, ts=time.time())


# ══════════════ 1. virtual：撮合规则 ══════════════

def test_virtual():
    print("\n[1] virtual 通道（实时价撮合 / T+1 / 涨跌停 / 费用）")
    st = _tmp("vpaper.json")
    ch = T.open_channel("virtual", dry_run=True, quote_source=None,
                        initial_cash=100000.0, state_path=st)
    q = {"px": 30.0, "prev": 29.5}
    ch._t._quote_one = lambda code: _q(code, q["px"], q["prev"])

    # 1.1 买入成交
    f = ch.submit([Order(code="600141", side="buy", qty=1000, price=30.0)],
                  reason="selftest")[0]
    check("买入成交 filled", f.status == "filled", "%s %s" % (f.status, f.error))
    check("成交价=市场价 30.0", abs(f.price - 30.0) < 1e-6, f.price)
    check("买入有费用", f.fee >= 0, f.fee)

    # 1.2 持仓与 T+1
    pos = {p.code: p for p in ch.positions()}
    p = pos.get("600141")
    check("持仓 1000 股", p is not None and p.qty == 1000, p and p.qty)
    check("T+1：当日买入 available=0", p is not None and p.available == 0, p and p.available)

    # 1.3 当日卖出被拒
    f = ch.submit([Order(code="600141", side="sell", qty=1000, price=30.0)])[0]
    check("当日卖出被拒（T+1）", f.status == "rejected" and "T+1" in f.error,
          "%s %s" % (f.status, f.error))

    # 1.4 涨停买不到
    q["px"] = round(29.5 * 1.10, 2)
    f = ch.submit([Order(code="600141", side="buy", qty=100, price=q["px"])])[0]
    check("涨停买入被拒", f.status == "rejected" and "涨停" in f.error,
          "%s %s" % (f.status, f.error))

    # 1.5 限价未穿越 → 挂单
    q["px"] = 30.5
    f = ch.submit([Order(code="600141", side="buy", qty=100, price=30.0)])[0]
    check("限价未穿越 → pending", f.status == "pending", "%s %s" % (f.status, f.error))
    ch._t.pending.clear()          # 清挂单，避免影响后面的成交/资金断言

    # 1.6 资金不足（价格回落到限价内才会走到资金校验）
    q["px"] = 30.0
    f = ch.submit([Order(code="600141", side="buy", qty=10_000_000, price=30.0)])[0]
    check("资金不足被拒", f.status == "rejected" and "资金不足" in f.error,
          "%s %s" % (f.status, f.error))

    # 1.7 隔日解禁（改买入日期后 tick；tick 需要行情源，注入 fake snapshot）
    class _FakeQs:
        def snapshot(self, codes):
            return {c: _q(c, q["px"], q["prev"]) for c in codes}

    ch._t.qs = _FakeQs()
    ch._t.buy_dates["600141"] = "2000-01-01"
    ch._t.tick(extra_codes=["600141"])
    p = {x.code: x for x in ch.positions()}.get("600141")
    check("隔日解禁 available=1000", p is not None and p.available == 1000, p and p.available)

    # 1.8 跌停卖不掉
    def setpx(px: float):
        """改价 + 同步 last_quotes（避免撮合读到 tick 缓存的旧价）。"""
        q["px"] = px
        ch._t.last_quotes["600141"] = _q("600141", px, q["prev"])

    setpx(round(29.5 * 0.90, 2))
    f = ch.submit([Order(code="600141", side="sell", qty=100, price=q["px"])])[0]
    check("跌停卖出被拒", f.status == "rejected" and "跌停" in f.error,
          "%s %s" % (f.status, f.error))

    # 1.9 正常卖出（含印花税）
    setpx(31.0)
    cash0 = ch.account().cash
    f = ch.submit([Order(code="600141", side="sell", qty=1000, price=31.0)])[0]
    check("卖出成交 filled", f.status == "filled", "%s %s" % (f.status, f.error))
    check("卖出费用>0（佣金+印花税+过户费）", f.fee > 0, f.fee)
    check("卖出后现金增加", ch.account().cash > cash0, (cash0, ch.account().cash))
    left = {x.code: x for x in ch.positions()}.get("600141")
    check("清仓后持仓消失", left is None or left.qty == 0, left and left.qty)

    # 1.10 账户结构
    acc = ch.account()
    check("account.total = cash + 市值", abs(acc.total - (acc.cash + acc.market_value)) < 0.05,
          (acc.total, acc.cash, acc.market_value))
    check("snapshot 结构完整", set(T.snapshot("virtual", channel=ch).keys()) >=
          {"mode", "account", "positions", "ts"})


# ══════════════ 2. paper：纯记账通道 ══════════════

def test_paper():
    print("\n[2] paper 通道（纯记账，历史兼容）")
    state = os.path.join(ROOT, "data", "_paper_account.json")
    bak = state + ".selftest.bak"
    had = os.path.isfile(state)
    if had:
        shutil.copy2(state, bak)
    try:
        ch = T.open_channel("paper", dry_run=True)
        f = ch.submit([Order(code="600141", side="buy", qty=100, price=30.0)])[0]
        check("paper 买入 accepted", f.status in ("filled", "pending"), "%s %s" % (f.status, f.error))
        pos = ch.positions()
        check("paper 持仓可查", isinstance(pos, list))
        acc = ch.account()
        check("paper 账户可查", acc is not None and acc.cash >= 0, acc and acc.cash)
    finally:
        if had:
            shutil.move(bak, state)
        elif os.path.isfile(state):
            os.remove(state)


# ══════════════ 3. live：真实通道（dry_run / 安全闸） ══════════════

def test_live():
    print("\n[3] live 通道（安全闸 + 适配器）")
    log = _tmp("orders.jsonl")
    ch = T.open_channel("live", dry_run=True, log_path=log)
    d = ch.describe()
    check("describe 含 adapter", "adapter" in d, d)
    f = ch.submit([Order(code="600141", side="buy", qty=100, price=30.0)])[0]
    check("dry_run 走 FakeBrokerAdapter 成交", f.status == "filled" and f.dry_run is True,
          "%s %s" % (f.status, f.error))
    check("成交回执带 order_ref", bool(f.order_ref), f.order_ref)
    check("订单日志已落盘", os.path.isfile(log) and os.path.getsize(log) > 0)
    check("持仓可查", isinstance(ch.positions(), list))

    # 安全闸：非 dry_run 且没有 TRADE_LIVE → 整批拒单
    old = os.environ.pop("TRADE_LIVE", None)
    try:
        ch2 = T.open_channel("live", dry_run=False, log_path=log)
        f2 = ch2.submit([Order(code="600141", side="buy", qty=100, price=30.0)])[0]
        check("无 TRADE_LIVE 时真实报单被拒", f2.status == "rejected" and "TRADE_LIVE" in f2.error,
              "%s %s" % (f2.status, f2.error))
        check("拒单返回数量与入参一一对应", f2.qty == 100, f2.qty)
    finally:
        if old is not None:
            os.environ["TRADE_LIVE"] = old

    # 未知模式必须报错（不静默回退）
    try:
        T.open_channel("crypto")
        check("未知 mode 抛错", False, "未抛错")
    except ValueError:
        check("未知 mode 抛错", True)


# ══════════════ 4. 统一校验 ══════════════

def test_validate():
    print("\n[4] 订单校验（三模式共用）")
    for mode in ("virtual", "paper", "live"):
        ch = T.open_channel(mode, dry_run=True, quote_source=None,
                            state_path=_tmp("v.json")) if mode == "virtual" else \
             (T.open_channel("paper", dry_run=True) if mode == "paper"
              else T.open_channel("live", dry_run=True, log_path=_tmp("o.jsonl")))
        f = ch.submit([Order(code="600141", side="buy", qty=0, price=30.0)])[0]
        check("%s: qty=0 被拒" % mode, f.status == "rejected" and "qty" in f.error,
              "%s %s" % (f.status, f.error))


def main() -> int:
    print("=" * 68)
    print("统一交易接口自测（virtual / paper / live）")
    print("=" * 68)
    for fn in (test_virtual, test_paper, test_live, test_validate):
        try:
            fn()
        except Exception:
            print("  ❌ %s 抛异常：" % fn.__name__)
            print(traceback.format_exc())
            _FAIL.append(fn.__name__)
            if _VERBOSE:
                raise
    print("\n" + "=" * 68)
    print("通过 %d 项，失败 %d 项" % (len(_PASS), len(_FAIL)))
    if _FAIL:
        print("失败用例：" + " / ".join(_FAIL))
        return 1
    print("全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
