"""自动选股买卖引擎（core.algorithms.auto_trader）。

场景1（已实现）：拉取 K 线 → XML DAG 选股 → AutoQuant/data/candidates_quant.json。
本模块消费选股结果，模拟自动买卖，把持仓写入「量化持仓」仓库（real_positions 主账户等价物），
对应 APK 路径：量化选股 → 我的工作台 → 实仓 → 量化持仓（main 账户 = 自动买卖仓库）。

场景2 架构（本仓库）：券商 API 实时数据 + 真实交易 走 core.broker_api。
  真实券商未接入前，交易通道用 paper 模拟盘（_trade_gateway.PaperGateway，含风控+落盘），
  行情源用 securities.make_quote('tencent') 实时回退。接入真实券商后
  get_trade_channel('live_broker') 即切真盘，本文件代码不变。

用法：
  python -m core.algorithms.auto_trader --dry-run          # 模拟买入（默认，不真实报单）
  python -m core.algorithms.auto_trader --reselect --dry-run   # 先重跑选股再买卖
  python -m core.algorithms.auto_trader --live            # 真实报单（需券商接入 + TRADE_LIVE=1）
  python -m core.algorithms.auto_trader --install-task    # 注册每个交易日 09:25 自动运行（Windows 计划任务）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # .../core/algorithms -> repo root
_SMALL = os.path.join(_ROOT, "smalltools")
if _SMALL not in sys.path:
    sys.path.insert(0, _SMALL)

CAND_FILE = os.path.join(_ROOT, "AutoQuant", "data", "candidates_quant.json")
HOLDINGS_FILE = os.path.join(_ROOT, "data", "_quant_holdings.json")  # 量化持仓仓库（主账户）
VIRTUAL_CAPITAL = float(os.environ.get("QUANT_CAPITAL", "100000"))   # 模拟盘虚拟资金
MAX_PER_ROUND = int(os.environ.get("QUANT_MAX_OPEN", "5"))           # 单轮最多开仓（与 MAX_OPEN_PER_ROUND 一致）


def load_candidates(path: str = CAND_FILE):
    """读取当日选股产物。返回 (picks, error)。"""
    if not os.path.exists(path):
        return None, "candidates_quant.json 不存在（先跑选股：--reselect）"
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    picks = []
    for period, items in data.get("groups", {}).items():
        for it in items:
            picks.append({
                "secid": it.get("secid", ""),
                "name": it.get("name", ""),
                "period": period,
                "signal_period": it.get("signal_period", period),
                "ratio": float(it.get("ratio") or 0),
                "pass": int(it.get("pass") or 0),
                "tech": it.get("tech", ""),
            })
    return picks, None


def pick_buy_list(picks, max_per_round: int = MAX_PER_ROUND, min_pass: int = 5):
    """各周期 ratio 最高票，单轮上限 max_per_round；pass<min_pass 不买。"""
    elig = [p for p in picks if p["ratio"] >= 0.5 and p["pass"] >= min_pass]
    elig.sort(key=lambda p: -p["ratio"])
    return elig[:max_per_round]


def _price_map(secids):
    try:
        from _kline_store import load_store
        store = load_store()
        return {s: float(store[s]["snaps"][-1]["close"])
                for s in secids if store.get(s, {}).get("snaps")}
    except Exception:  # noqa: BLE001
        return {}


def build_orders(buy_list, price_map, capital: float = VIRTUAL_CAPITAL):
    orders = []
    n = max(1, len(buy_list))
    per = capital / n
    for p in buy_list:
        price = price_map.get(p["secid"]) or 0.0
        if price <= 0:
            continue
        qty = max(100, int(per / price / 100) * 100)
        orders.append({
            "symbol": p["secid"], "name": p["name"],
            "side": "buy", "qty": qty, "price": round(price, 2),
            "period": p["period"], "ratio": p["ratio"],
            "reason": "自动量化选股 周期%s 评分%.2f" % (p["period"], p["ratio"]),
        })
    return orders


def apply_orders(orders, live: bool = False):
    import _trade_gateway as tg
    gw = tg.build("paper", dry_run=not live)
    built = [tg.Order(symbol=o["symbol"], side="buy", qty=o["qty"],
                      price=o["price"], order_type="limit", reason=o["reason"])
             for o in orders]
    res = gw.place(built, reason="auto_trader 自动买入")
    return gw, res


def snapshot_holdings(res, buy_list):
    """把模拟盘成交写成「量化持仓」仓库（主账户），供 APK 量化持仓 tab 消费。"""
    name_map = {o["symbol"]: o["name"] for o in buy_list}
    period_map = {o["symbol"]: o["period"] for o in buy_list}
    rows = []
    for rec in (res.get("ok") or []):
        o = rec["order"]
        rows.append({
            "accountId": "main",
            "stockCode": o["symbol"],
            "stockName": name_map.get(o["symbol"], ""),
            "quantity": int(o["qty"]),
            "avgBuyPrice": float(o["price"]),
            "buyDate": time.strftime("%Y-%m-%d"),
            "periodType": period_map.get(o["symbol"], "短线"),
            "source": "auto_trader",
        })
    snap = {
        "schema": 1, "account": "main",
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "virtual_capital": VIRTUAL_CAPITAL,
        "positions": rows,
    }
    with open(HOLDINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False, indent=2)
    return snap


def push_to_panel(buy_list):
    """推送量化精选（远程面板），让用户看到自动买卖结果。"""
    try:
        import push_channel as PC
        lines = ["🤖 自动量化选股买入（模拟盘）", "账户：量化持仓(main)"]
        for o in buy_list:
            lines.append("  · %s %s 买入 %s 股 @%.2f 周期%s"
                         % (o["symbol"], o["name"], o["qty"], o["price"], o["period"]))
        ok = PC.push("自动量化选股", "\n".join(lines), PC.load_notify_cfg(), kind="candidates")
        return "推送%s" % ("成功" if ok else "失败")
    except Exception as e:  # noqa: BLE001
        return "推送跳过: %s" % e


def run(reselect: bool = False, live: bool = False):
    if reselect:
        try:
            import _publish_candidates as pc
            print("[auto_trader] 重跑选股 run_once ...")
            pc.run_once(dry=True, pos_advice=False)
        except Exception as e:  # noqa: BLE001
            return "重跑选股失败: %s" % e
    picks, err = load_candidates()
    if err:
        return err
    buy = pick_buy_list(picks)
    if not buy:
        return "本轮无符合买入条件的候选（pass/ratio 不足）"
    price_map = _price_map([p["secid"] for p in buy])
    orders = build_orders(buy, price_map)
    if not orders:
        return "候选均无有效收盘价，无法下单"
    gw, res = apply_orders(orders, live=live)
    snap = snapshot_holdings(res, orders)
    push = push_to_panel(orders)
    n_ok = len(res.get("ok") or [])
    n_rej = len(res.get("rejected") or [])
    return ("自动买入完成（dry_run=%s）：成交 %d / 拒单 %d\n持仓已写入 %s\n%s\n%s"
            % (getattr(gw, "dry_run", True), n_ok, n_rej, HOLDINGS_FILE,
               json.dumps([o["symbol"] for o in orders], ensure_ascii=False), push))


def install_task():
    """注册 Windows 计划任务：每个交易日 09:25 自动运行（消费当日选股）。"""
    py = sys.executable
    script = os.path.join(_ROOT, "core", "algorithms", "auto_trader.py")
    task_cmd = '"%s" -m core.algorithms.auto_trader --dry-run' % py
    # schtasks 需要 /TR 为完整命令；用 cmd /c 切到仓库目录再跑模块
    tr = 'cmd /c "cd /d %s && %s"' % (_ROOT, task_cmd)
    import subprocess
    p = subprocess.run(
        ["schtasks", "/Create", "/TN", "AlphaQuant_AutoTrade",
         "/TR", tr, "/SC", "WEEKLY", "/D", "MON,TUE,WED,THU,FRI",
         "/ST", "09:25", "/F"],
        capture_output=True, text=True)
    return "schtasks 退出码=%d\n%s" % (p.returncode, (p.stdout or "") + (p.stderr or ""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", default=True, help="模拟盘（默认）")
    ap.add_argument("--live", action="store_true", help="真实报单（需券商接入+TRADE_LIVE=1）")
    ap.add_argument("--reselect", action="store_true", help="先重跑选股再买卖")
    ap.add_argument("--install-task", action="store_true", help="注册交易日 09:25 计划任务")
    args = ap.parse_args()
    if args.install_task:
        print(install_task())
        return
    print(run(reselect=args.reselect, live=args.live))


if __name__ == "__main__":
    main()
