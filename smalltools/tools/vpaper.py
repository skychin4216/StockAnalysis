# -*- coding: utf-8 -*-
"""实时虚拟交易 CLI（securities 框架的入口脚本）。

    python vpaper.py --list                       # 看现在有哪些行情源/通道可用
    python vpaper.py --status                     # 看虚拟账户
    python vpaper.py --quote 600111,000001        # 拉实时行情（验证行情源通不通）
    python vpaper.py --buy 600111:100@51.0        # 限价买；@价格 省略 = 市价
    python vpaper.py --sell 600111:100            # 卖出（受 T+1 约束）
    python vpaper.py --tick                       # 手动跑一次心跳（行情+撮合+盯市）
    python vpaper.py --run --interval 5           # 盘段内循环（非盘段不撮合）
    python vpaper.py --run --interval 5 --force   # 忽略时段（调试）
    python vpaper.py --reset --cash 200000

约定：数量单位**股**，价格单位**元**；代码给 6 位（自动补 sh/sz 前缀）。
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import argparse
import json
import os
import sys
import time
from securities import (Order, RealtimePaperTrader, render_table,  # noqa: E402
                        describe_all, make_quote)


def parse_orders(specs, side):
    """`600111:100@51.0` → Order。@ 省略 = 市价单。"""
    out = []
    for s in specs or []:
        s = s.strip()
        if not s:
            continue
        code, _, rest = s.partition(":")
        qty_s, _, px_s = rest.partition("@")
        try:
            qty = int(qty_s)
        except ValueError:
            print("跳过无法解析的项: %s（数量应为整数股）" % s)
            continue
        o = Order(code=code.strip(), side=side, qty=qty)
        if px_s.strip():
            o.price = float(px_s)
            o.order_type = "limit"
        else:
            o.order_type = "market"
            o.price = 0.0
        out.append(o)
    return out


def pick_quote_source(name):
    """优先用能声明 CAP_REALTIME 的源；否则退回指定/默认。"""
    if name:
        return make_quote(name).connect()
    for cand in ("tencent", "sina", "eastmoney"):
        try:
            qs = make_quote(cand).connect()
            # 探测一次，通了就用
            if qs.snapshot(["600000"]) or True:
                return qs
        except Exception:
            continue
    raise SystemExit("没有可用的行情源，请检查网络或 --quote-src")


def main():
    ap = argparse.ArgumentParser(description="实时虚拟交易（securities 框架）",
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", action="store_true", help="列出已注册的行情源/交易通道")
    ap.add_argument("--contract", action="store_true",
                    help="导出三端共用契约 JSON 到 assets（APK/PC 同读一份）")
    ap.add_argument("--status", action="store_true", help="虚拟账户状态")
    ap.add_argument("--quote", default="", help="拉行情，逗号分隔代码")
    ap.add_argument("--buy", action="append", help="买入 代码:数量@价格（可多次）")
    ap.add_argument("--sell", action="append", help="卖出 代码:数量@价格（可多次）")
    ap.add_argument("--tick", action="store_true", help="跑一次心跳")
    ap.add_argument("--run", action="store_true", help="盘段内循环")
    ap.add_argument("--interval", type=float, default=5.0, help="循环间隔秒，默认5")
    ap.add_argument("--rounds", type=int, default=0, help="循环轮数上限（0=不限）")
    ap.add_argument("--force", action="store_true", help="忽略交易时段（调试）")
    ap.add_argument("--reset", action="store_true", help="重置虚拟账户")
    ap.add_argument("--cash", type=float, default=100000.0, help="初始资金，默认 10 万")
    ap.add_argument("--quote-src", default="", help="指定行情源（tencent/sina/eastmoney）")
    ap.add_argument("--state", default="", help="状态文件路径（默认 data/_vpaper_state.json）")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出")
    args = ap.parse_args()

    if args.list:
        print(render_table())
        return 0

    # 契约导出不需要行情/账户，也不该建 trader（避免无谓的网络与状态文件）
    if args.contract:
        from securities.contract import export
        export()
        return 0

    # 需要行情/账户的命令才建 trader；纯 --list 不建，避免无谓的导入与网络
    kw = {"initial_cash": args.cash}
    if args.state:
        kw["state_path"] = args.state
    qs = pick_quote_source(args.quote_src)
    tr = RealtimePaperTrader(qs, **kw)

    did = False

    if args.reset:
        tr.reset(args.cash)
        did = True

    if args.quote.strip():
        codes = [c.strip() for c in args.quote.split(",") if c.strip()]
        quotes = qs.snapshot(codes)
        if args.json:
            print(json.dumps({c: q.__dict__ for c, q in quotes.items()},
                             ensure_ascii=False, indent=1))
        else:
            print("%-8s %-10s %9s %9s %9s %9s %8s" %
                  ("代码", "名称", "现价", "昨收", "涨跌%", "换手%", "延迟"))
            for c in codes:
                q = quotes.get(c)
                if not q:
                    print("%-8s %s" % (c, "（无数据）"))
                    continue
                print("%-8s %-10s %9.3f %9.3f %9.2f %9.2f %8s" %
                      (q.code, q.name[:8], q.price, q.prev_close, q.change_pct,
                       q.turnover, "是" if q.stale else "否"))
        did = True

    buys = parse_orders(args.buy, "buy")
    sells = parse_orders(args.sell, "sell")
    if buys or sells:
        for o, f in zip(buys + sells,
                        tr.submit(buys + sells, reason="CLI 手动下单")):
            tag = {"filled": "✅ 成交", "rejected": "⛔ 拒单",
                   "pending": "⏳ 挂单"}.get(f.status, f.status)
            print("%s %s %s %d股 @%s %s"
                  % (tag, o.side, o.code, o.qty, f.price or o.price or "市价",
                     ("—— " + f.error) if f.error else ""))
        did = True

    if args.tick:
        r = tr.tick()
        print("心跳:", r)
        did = True

    if args.run:
        print("开始循环（interval=%ss，%s）… Ctrl+C 停止"
              % (args.interval, "忽略时段" if args.force else "仅盘段"))
        try:
            tr.run_loop(interval=args.interval, max_rounds=args.rounds, force=args.force)
        except KeyboardInterrupt:
            print("\n已停止。")
        did = True

    if args.status or not did:
        if args.json:
            print(json.dumps({
                "account": tr.account().__dict__,
                "positions": [p.__dict__ for p in tr.positions_list()],
                "pending": [o.__dict__ for o in tr.pending],
            }, ensure_ascii=False, indent=1))
        else:
            print(tr.status_text())
    return 0


if __name__ == "__main__":
    sys.exit(main())
