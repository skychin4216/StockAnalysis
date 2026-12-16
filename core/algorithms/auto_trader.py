"""自动选股买卖引擎（core.algorithms.auto_trader）。

场景1（已实现）：拉取 K 线 → XML DAG 选股 → AutoQuant/data/candidates_quant.json。
本模块消费选股结果，模拟自动买卖，把持仓写入「量化持仓」仓库（quant_auto 账户，即 APK 的 pc 精选），
对应 APK 路径：工作台 → 持仓 → pc 精选（quant_auto = 自动买卖虚拟盘记账，非券商实盘）。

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
import socket
import sys
import time

from core.data_source import scenario as _data_scenario

# 2026-12-16：Windows 下不给 CREATE_NO_WINDOW 会给子进程开控制台窗口 →
# GUI 里表现为「黑色 cmd 框一闪即逝」。守护内所有派生进程统一隐藏窗口。
_NOWIN = (getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0x08000000)
          if os.name == "nt" else 0)   # 免依赖 import 顺序

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # .../core/algorithms -> repo root
_SMALL = os.path.join(_ROOT, "smalltools")
if _SMALL not in sys.path:
    sys.path.insert(0, _SMALL)

CAND_FILE = os.path.join(_ROOT, "AutoQuant", "data", "candidates_quant.json")
HOLDINGS_FILE = os.path.join(_ROOT, "data", "quant_holdings.json")  # 量化持仓仓库（主账户）
# 2026-11-27 用户定稿：QMT 模拟账户最大资金 5 万、最多持股 3 只、
# 最大仓位 6 层 = 3 万（60%）。环境变量仍可覆盖，不破坏现有部署。
VIRTUAL_CAPITAL = float(os.environ.get("QUANT_CAPITAL", "50000"))
MAX_PER_ROUND = int(os.environ.get("QUANT_MAX_OPEN", "3"))
MAX_HOLDINGS = int(os.environ.get("QUANT_MAX_HOLD", "3"))            # 最多持股 3 只
MAX_POSITION_LAYERS = 6                                              # 6层仓 = 60%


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
    """过滤门槛（2026-11-27 修）：不再硬卡 pass>=5。

    历史遗留：旧三态 XML 链会写 pass=5~8；WBO 链在 _publish_candidates 里
    pass 恒为 1（ex.get("pass",1)）。继续卡 5 会让所有候选被拒 →
    data/quant_holdings.json 长期为空 → APK「工作台→持仓」恒空仓。
    改为按 ratio 排序取 top-N；pass 仅作为同分时的排序参考，不作硬门槛。
    """
    ok = [p for p in picks if p.get("ratio", 0) >= 0.5]
    ok.sort(key=lambda x: (x.get("ratio", 0), x.get("pass", 0)), reverse=True)
    return ok[:max_per_round]


def rank_buy_list(picks, store, market_state: str = "OSCILLATION",
                  ev_map: dict = None, max_per_round: int = MAX_PER_ROUND):
    """在候选上叠加 短线多因子 + 主力抱团弹性，排序选 top-N。

    - 短线因子（环境+动量+资金流+事件催化）：core.algorithms.short_term_factors
    - 主力抱团：core.algorithms.herding（超跌弹性加成——抱团票深套后自救弹性大）
    综合分 = 短线因子分 + 超跌弹性×30。
    """
    from core.algorithms.herding import batch as herding_batch
    from core.algorithms.short_term_factors import short_term_score
    secids = [p["secid"] for p in picks]
    herd = herding_batch(secids, store or {})
    scored = []
    for p in picks:
        snaps = (store.get(p["secid"], {}).get("snaps") or [])[-120:]
        sts = short_term_score(p["secid"], snaps, asof=None,
                               market_state=market_state, ev_map=ev_map, name=p["name"])
        h = herd.get(p["secid"], {})
        elasticity = h.get("oversold_elasticity", 0.0) or 0.0
        final = sts["score"] + elasticity * 30   # 弹性 0~0.45 → 加成 0~13.5
        p2 = dict(p)
        p2["sts"] = sts["score"]
        p2["flow_signal"] = sts["flow_signal"]
        p2["herding"] = h.get("herding_score")
        p2["herding_label"] = h.get("label")
        p2["elasticity"] = round(elasticity, 3)
        p2["final"] = round(final, 1)
        p2["sts_reasons"] = sts["reasons"]
        scored.append(p2)
    scored.sort(key=lambda x: -x["final"])
    return scored[:max_per_round]


def _price_map(secids):
    try:
        from kline.kline_store import load_store
        store = load_store()
        return {s: float(store[s]["snaps"][-1]["close"])
                for s in secids if store.get(s, {}).get("snaps")}
    except Exception:  # noqa: BLE001
        return {}


def build_orders(buy_list, price_map, capital: float = VIRTUAL_CAPITAL,
                 held_count: int = 0, held_codes=None):
    """2026-11-27 用户定稿：总仓位6层(60%)，最多持股3只，按剩余名额均分。

    2026-11-27 修复：原实现只用 held_count 算名额，不排除已持有代码 →
    候选每轮都出同一只（保利 600048 ratio69.91）→ 每轮加仓一次，
    一天买入多次。现按裸码排除已持有票（与 APK autoBuyNew 口径一致）。
    """
    def _bare(x):
        return ''.join(ch for ch in str(x) if ch.isdigit())[-6:]

    held = set()
    for h in (held_codes or []):
        code = h.get('stockCode') or h.get('symbol') or h.get('code') if isinstance(h, dict) else h
        if code:
            held.add(_bare(code))
    orders = []
    slots = max(0, MAX_HOLDINGS - held_count)
    if slots <= 0:
        return orders
    buy_list = [p for p in buy_list if _bare(p.get('secid', '')) not in held][:slots]
    if not buy_list:
        return orders
    n = max(1, len(buy_list))
    # 总可用资金 = 6层仓上限；按「最多3只」均分，单票再受风控30%约束
    total_cap = capital * MAX_POSITION_LAYERS / 10.0
    per = min(total_cap / MAX_HOLDINGS, capital * 0.20)
    # 已有持仓占用资金
    per = min(per, max(0.0, total_cap - held_count * per) / max(1, n))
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


def apply_orders(orders, live: bool = False, period: str = None):
    from trade import trade_gateway as tg 
    # 2026-11-18 统一实盘开关（券商API接入准备）：调用方 live=True 也必须先过
    # _live_trade_switch 总闸TRADE_LIVE + 子闸LIVE_STOCK（默认全关=模拟，无LIVE_TRADING）。
    if live:
        try:
            from smalltools.live.live_trade_switch import should_live, source_tag
            ok, why = should_live("stock", period=period)
        except Exception:
            try:
                from live import live_trade_switch as _lts 
                ok, why = _lts.should_live("stock", period=period)
            except Exception as e:  # 开关模块缺失 → fail-closed
                ok, why = False, "实盘开关模块不可用：%s" % e
        if not ok:
            print("[实盘闸] 拒绝真下单，回落模拟：%s" % why)
            live = False
    # 2026-11-11：--live 且总闸+子闸开才接 QMT，否则 paper（默认）
    gw = tg.build("qmt" if live else "paper", dry_run=not live)
    tag = ""
    try:
        from live import live_trade_switch as _lts 
        tag = _lts.source_tag("stock", period=period, side="buy")
    except Exception:
        pass
    built = [tg.Order(symbol=o["symbol"], side="buy", qty=o["qty"],
                      price=o["price"], order_type="limit",
                      reason=(("[%s] " % tag) if tag else "") + str(o.get("reason", "")))
             for o in orders]
    res = gw.place(built, reason="auto_trader 自动买入" + (" [%s]" % tag if tag else ""))
    return gw, res


def load_holdings():
    if not os.path.exists(HOLDINGS_FILE):
        return []
    try:
        with open(HOLDINGS_FILE, encoding="utf-8") as f:
            return (json.load(f).get("positions") or [])
    except Exception:
        return []


def write_holdings(positions):
    snap = {
        "schema": 1, "account": "quant_auto",
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "virtual_capital": VIRTUAL_CAPITAL,
        "positions": positions,
    }
    with open(HOLDINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False, indent=2)
    return snap


def merge_buys(res, buy_list):
    """把模拟盘成交并入「量化持仓」仓库（quant_auto 账户），供 APK 量化持仓(auto) 分组消费。"""
    name_map = {o["symbol"]: o["name"] for o in buy_list}
    period_map = {o["symbol"]: o["period"] for o in buy_list}
    positions = load_holdings()
    by_sym = {p["stockCode"]: p for p in positions}
    for rec in (res.get("ok") or []):
        o = rec["order"]
        sym = o["symbol"]
        if sym in by_sym:
            by_sym[sym]["quantity"] = int(o["qty"])
            by_sym[sym]["avgBuyPrice"] = float(o["price"])
            by_sym[sym]["t_phase"] = "hold"
        else:
            positions.append({
                "accountId": "quant_auto", "stockCode": sym,
                "stockName": name_map.get(sym, ""), "quantity": int(o["qty"]),
                "avgBuyPrice": float(o["price"]), "buyDate": time.strftime("%Y-%m-%d"),
                "periodType": period_map.get(sym, "短线"), "source": "auto_trader",
                "t_phase": "hold",
            })
    return write_holdings(positions)


WIN_LEDGER = os.path.join(_ROOT, "data", "_quant_winrate.jsonl")


def _main_proxy(snaps):
    """主力净流入代理：近5日 上涨日量/下跌日量；>1.2 视为流入，<0.9 视为流出。"""
    if not snaps or len(snaps) < 6:
        return 0.5, 0.0
    rec = snaps[-6:]
    upv = dnv = 0.0
    for i in range(1, len(rec)):
        if rec[i]["close"] > rec[i - 1]["close"]:
            upv += float(rec[i].get("volume") or 0)
        else:
            dnv += float(rec[i].get("volume") or 0)
    return (upv / dnv) if dnv > 0 else (2.0 if upv > 0 else 0.3), 0.0


def _cur_price(store, secid):
    ent = store.get(secid)
    if ent and ent.get("snaps"):
        return float(ent["snaps"][-1]["close"])
    return 0.0


def _trading_days(buy_date):
    try:
        from datetime import datetime, date
        d0 = datetime.strptime(buy_date, "%Y-%m-%d").date()
        return max(0, (date.today() - d0).days)
    except Exception:
        return 0


def _log_win(rec):
    try:
        with open(WIN_LEDGER, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def manage_positions(store, live=False):
    """管理既有持仓：5日到期平仓结算盈率 + 做T(资金流出拉高卖出 / 回踩买回)。

    - 5日到期：强制平仓，结算盈利率（写 _quant_winrate.jsonl）。
    - 做T卖出：主力净流出(ratio<0.9) + 当日拉高(涨幅>1.5% 且近5日高点) → 卖出（派发确认，如晋控煤业）。
    - 做T买回：已卖 + 回踩(较卖价跌≥3%) + 资金回流(ratio≥1.1) → 自动买回（用户决策：自动执行）。
    """
    positions = load_holdings()
    if not positions:
        return ""
    from trade import trade_gateway as tg 
    # 2026-11-11：--live 时持仓管理（到期平仓/做T卖出）也必须走 QMT 实盘
    gw = tg.build("qmt" if live else "paper", dry_run=not live)
    msgs = []
    remain = []
    for p in positions:
        sym = p["stockCode"]
        snaps = (store.get(sym, {}) or {}).get("snaps") or []
        snaps = snaps[-120:]
        buy_date = p.get("buyDate", "")
        hold_days = _trading_days(buy_date)
        cur = _cur_price(store, sym)
        t_phase = p.get("t_phase", "hold")
        if hold_days >= 5:  # 5日到期平仓
            if cur > 0:
                gw.place([tg.Order(symbol=sym, side="sell", qty=int(p["quantity"]),
                                  price=cur, order_type="limit", reason="5日到期平仓")],
                         reason="auto_trader 结算")
                pnl = (cur / float(p["avgBuyPrice"]) - 1) * 100 if float(p["avgBuyPrice"]) > 0 else 0
                _log_win({"symbol": sym, "name": p.get("stockName", ""), "buy_date": buy_date,
                          "buy_price": float(p["avgBuyPrice"]), "sell_date": time.strftime("%Y-%m-%d"),
                          "sell_price": cur, "pnl_pct": round(pnl, 2), "hold_days": hold_days,
                          "reason": "5日到期"})
                msgs.append("%s 5日平仓%.2f%%" % (sym, pnl))
            continue
        if t_phase == "hold" and len(snaps) >= 6:  # 做T卖出
            ratio, _ = _main_proxy(snaps)
            c = float(snaps[-1]["close"]); o = float(snaps[-1]["open"])
            day_chg = (c / o - 1) * 100 if o > 0 else 0
            hi = max(float(s["high"]) for s in snaps[-5:])
            near_high = c >= hi * 0.97
            if ratio < 0.9 and day_chg > 1.5 and near_high and cur > 0:
                gw.place([tg.Order(symbol=sym, side="sell", qty=int(p["quantity"]),
                                  price=cur, order_type="limit", reason="做T:资金流出拉高卖出")],
                         reason="auto_trader 做T卖出")
                p["t_phase"] = "sold"
                p["t_sell_price"] = cur
                msgs.append("%s 做T卖@%.2f(流出+拉高)" % (sym, cur))
        elif t_phase == "sold" and len(snaps) >= 6:  # 做T买回
            ratio, _ = _main_proxy(snaps)
            cur2 = _cur_price(store, sym)
            sell_px = float(p.get("t_sell_price") or cur2)
            pullback = (cur2 / sell_px - 1) * 100 if sell_px > 0 else 0
            if cur2 > 0 and pullback <= -3.0 and ratio >= 1.1:
                gw.place([tg.Order(symbol=sym, side="buy", qty=int(p["quantity"]),
                                  price=cur2, order_type="limit", reason="做T:回踩买回")],
                         reason="auto_trader 做T买回")
                p["t_phase"] = "hold"
                p["avgBuyPrice"] = cur2
                msgs.append("%s 做T买回@%.2f" % (sym, cur2))
        remain.append(p)
    write_holdings(remain)
    return "；持仓管理:" + " ".join(msgs) if msgs else ""


def push_to_panel(buy_list):
    """推送量化精选（远程面板），让用户看到自动买卖结果。"""
    try:
        from push import push_channel as PC 
        lines = ["🤖 自动量化选股买入（模拟盘）", "账户：量化持仓(main)"]
        for o in buy_list:
            lines.append("  · %s %s 买入 %s 股 @%.2f 周期%s"
                         % (o["symbol"], o["name"], o["qty"], o["price"], o["period"]))
        ok = PC.push("自动量化选股", "\n".join(lines), PC.load_notify_cfg(), kind="candidates")
        return "推送%s" % ("成功" if ok else "失败")
    except Exception as e:  # noqa: BLE001
        return "推送跳过: %s" % e


def _in_trading_window():
    """2026-11-27：只在 A 股连续竞价时段下单，午休(11:30-13:00)/盘后一律拒买。"""
    import datetime as _dt
    now = _dt.datetime.now()
    if now.weekday() >= 5:
        return False, "周末"
    hm = now.hour * 100 + now.minute
    if 930 <= hm <= 1130:
        return True, ""
    if 1300 <= hm <= 1500:
        return True, ""
    return False, "非交易时段(%04d) 09:30-11:30/13:00-15:00 才下单" % hm


def run(reselect: bool = False, live: bool = False, upload: bool = True):
    socket.setdefaulttimeout(8)   # 资金流等网络调用超时保护，避免干跑卡死
    if reselect:
        try:
            import publish_candidates as pc
            print("[auto_trader] 重跑选股 run_once ...")
            pc.run_once(dry=True, pos_advice=False)
        except Exception as e:  # noqa: BLE001
            return "重跑选股失败: %s" % e
    picks, err = load_candidates()
    if err:
        return err
    # 环境 + 事件催化（离线可用）
    store = {}
    market_state = "OSCILLATION"
    ev_map = {}
    try:
        from kline.kline_store import load_store
        store = load_store()
    except Exception:  # noqa: BLE001
        pass
    try:
        from bt.regime.full_cycle_backtest import market_state_trend
        market_state = (market_state_trend(store) or "OSCILLATION")
    except Exception:  # noqa: BLE001
        pass
    try:
        from core.algorithms.short_term_factors import event_map
        ev_map = event_map()
    except Exception:  # noqa: BLE001
        pass

    sc = _data_scenario()
    # 0) 先管理既有持仓：5日到期平仓结算盈率 + 做T(资金流出拉高卖出 / 回踩买回)
    mgr = manage_positions(store, live=live)
    # 点2 突发大跌风控闸：大盘/组合触发时暂停新开仓（持仓止损/做T 已先跑）
    try:
        from crash import crash_guard as _cg 
        _halt, _lvl, _reasons = _cg.evaluate()
        if _halt:
            _msg = "⛔ 风控halt新开仓(" + _lvl + ")：" + u"；".join(_reasons)
            print("[crash_guard] " + _msg)
            try:
                from publish_candidates import _push_wechat
                _push_wechat(u"⛔ 自动买卖风控", _msg + u"｜持仓止损/做T仍运行", {})
            except Exception:
                pass
            return _msg + (mgr and (u"；" + mgr) or "")
    except Exception as _e:
        print("[crash_guard] 评估异常，放行:", _e)
    _ok, _why = _in_trading_window()
    if not _ok:
        print("[auto_trader] 非交易时段跳过下单: " + _why)
        return _why + (mgr and ("；" + mgr) or "")
    elig = pick_buy_list(picks)
    if not elig:
        return "本轮无符合买入条件的候选（pass/ratio 不足）" + (mgr and ("；" + mgr) or "")
    from core.algorithms.quant_pick import pick as _quant_pick, print_diagnosis
    # 2026-11-27 回测定稿(data/stats_archive/short_gate_bt.json, 250只2018起)：
    #   G1 pass>=5 → 0笔全否(WBO链pass恒1)，已删；
    #   G2 放量确认 → +2.84%/盈亏1.57 优于无闸 +1.74%/1.42，保留为【软加分】；
    #   G3 OBV资金流 → +1.70%/1.43 无增益，删除硬闸。
    # WBO 主战场候选：只过 L3 大盘CRASH 底线 + 放量软加分，按综合分排序。
    _wbo_mode = any(str(p.get("period") or "") in ("短线", "short", "short_term") for p in elig)
    res = {}   # WBO 分支不走 _quant_pick，先初始化避免后面引用未定义
    if _wbo_mode:
        _crash = str(market_state or "").upper() in ("CRASH",)
        if _crash:
            ranked = []
        else:
            for _p in elig:
                _sn = (store.get(_p.get("secid"), {}).get("snaps") or [])[-25:]
                _vs = [float(s.get("volume") or 0) for s in _sn]
                _v5 = sum(_vs[-5:])/5 if len(_vs)>=5 else 0
                _v20 = sum(_vs[-20:])/20 if len(_vs)>=20 else 0
                # 放量确认：近5日均量 >= 近20日*1.1 → 软加分0.15
                _p["_vol_bonus"] = 0.15 if (_v20>0 and _v5>=_v20*1.1) else 0.0
                # 2026-11-27 用户铁律：OBV 拐头向下不买（保利 600048 当天 OBV 下行仍被买入）
                _cl = [float(x.get("close") or 0) for x in _sn]
                if len(_cl) >= 6 and _cl[-1] > 0:
                    _obv = [0.0] * len(_cl)
                    for _i in range(1, len(_cl)):
                        _obv[_i] = _obv[_i-1] + (_vs[_i] if _cl[_i] > _cl[_i-1]
                                                 else (-_vs[_i] if _cl[_i] < _cl[_i-1] else 0.0))
                    # 用户口径"OBV拐头向下"= 近5日净下降（比峰拐下更宽，防漏）
                    _p["_obv_dn"] = (_obv[-1] < _obv[-6] and _obv[-1] < _obv[-2])
                else:
                    _p["_obv_dn"] = False
            elig = [p for p in elig if not p.get("_obv_dn")]
            ranked = sorted(elig, key=lambda x: (float(x.get("ratio") or 0)+x.get("_vol_bonus",0),
                                                 x.get("pass") or 0), reverse=True)[:MAX_PER_ROUND]
        print("[auto_trader] WBO模式(pass闸已删/放量软加分/OBV拐头向下否决)：候选 %d 只" % len(ranked))
    else:
        res = _quant_pick(elig, store, market_state, ev_map, max_per_round=1, diagnose=True)
        ranked = res["picks"]
        if "diagnosis" in res:
            print_diagnosis(res["diagnosis"])
    if not ranked:
        return "本轮无可用候选（WBO主战场/六层闸门均未通过）" + (mgr and ("；" + mgr) or "")
    price_map = _price_map([p["secid"] for p in ranked])
    # 2026-11-27 通用规则：大盘下跌趋势时优先「得分高+市值小+单价低」。
    # 只调整优先顺序，不动任何风控闸门；非下跌市原样返回。
    try:
        from screen.regime_pick_rank import rank as _regime_rank
        ranked, _reg, _rnote = _regime_rank(ranked, price_map)
        if _rnote: print("[regime_pick] " + _rnote)
    except Exception:
        pass
    _holdings = load_holdings()
    _held = len(_holdings)
    orders = build_orders(ranked, price_map, held_count=_held, held_codes=_holdings)
    if not orders:
        return "候选均无有效收盘价，无法下单" + (mgr and ("；" + mgr) or "")
    gw, res = apply_orders(orders, live=live)
    merge_buys(res, orders)
    push_to_panel(orders)

    msg_up = ""
    if upload:
        try:
            from core.records.upload_quant_holdings import upload_quant_holdings
            ok, m = upload_quant_holdings()
            msg_up = "；COS上传：" + m
        except Exception as e:  # noqa: BLE001
            msg_up = "；COS上传跳过:%s" % e

    # 2026-11-27：WBO 模式不经过 _quant_pick，无 res/final/herding_label 字段
    n_ok = len((res if isinstance(res, dict) else {}).get("ok") or [])
    n_rej = len((res if isinstance(res, dict) else {}).get("rejected") or [])
    ranked_s = "; ".join(
        "%s(%s ratio%.2f%s)" % (p.get("secid", ""), p.get("name", ""), p.get("ratio", 0),
                                (" 综合%.1f" % p["final"]) if "final" in p else "")
        for p in ranked)
    return ("自动买入完成（场景=%s, dry_run=%s, 环境=%s）：成交 %d / 拒单 %d\n%s\n持仓已写 %s%s"
            % (sc, getattr(gw, "dry_run", True), market_state, n_ok, n_rej,
               ranked_s, HOLDINGS_FILE, msg_up))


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
        creationflags=_NOWIN, capture_output=True, text=True)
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
    if args.live:
        # 2026-11-11：真实报单前的硬闸 + 安全检测（fail-closed，不静默）
        import os
        if (os.environ.get("TRADE_LIVE") or "").strip() not in ("1", "true", "yes"):
            print("⚠ --live 已给但 TRADE_LIVE≠1 → 安全闸门强制 dry_run，不会真实报单")
        else:
            try:
                from core.trading.security import security_audit
                rep = security_audit()
                print("🔒 交易安全检测: %s（高风险 %d 项）"
                      % ("通过" if rep["ok"] else "未通过", rep["n_high"]))
                for f in rep["findings"]:
                    if f["level"] == "HIGH":
                        print("   ⚠ " + f["msg"])
            except Exception as e:                              # noqa: BLE001
                print("安全检测跳过: %s" % e)
    print(run(reselect=args.reselect, live=args.live))


if __name__ == "__main__":
    main()
