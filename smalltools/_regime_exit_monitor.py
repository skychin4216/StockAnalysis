# -*- coding: utf-8 -*-
"""大盘变盘「提前止损」自动判定（2026-09-29）。

把 `smalltools/_regime_exit_bt.py` 的 19 万样本结论落成**运行时可调用的判定**，
让「变盘转折点 + 仅亏损时了结」全自动执行，不需要人工判断。

## 实证依据（2020-01 ~ 2026-09，19.0 万样本，同一批入场对照出场）
  基线(不看大盘)          胜率48.4 期望+0.40 盈亏比1.24
  变盘就砍(不论盈亏)      胜率47.3 期望+0.27 盈亏比1.26   ← 证伪：把赢家也砍，期望反而降
  仅亏损时砍              胜率39.6 期望+0.33 盈亏比1.76
  转折点+仅亏损           胜率46.1 期望+0.41 盈亏比1.37
  +科创50偏离斜率         胜率41.6 期望+0.41 盈亏比1.67   ← 采用形态
  +恐慌不砍               胜率41.8 期望+0.43 盈亏比1.66

## 信号（全部只用当日及之前数据，无未来函数）
  ① 顶背离刚出现：A/D divergence 由非 TOP 变 TOP（涨势动能衰竭）
  ② 大盘刚转空头：MA20/MA60 regime 由非 BEAR 变 BEAR
  ③ 科创50 相对上证累计偏离的 20 日斜率 <= -阈值（科技偏离快速收敛）
  ④ 恐慌(跌停密集)日 → 不砍在地板上（数据证伪逆向砍仓）

用法：
  python smalltools/_regime_exit_monitor.py --once          # 打印当日变盘状态
  python smalltools/_regime_exit_monitor.py --once --json
  python smalltools/_regime_exit_monitor.py --push          # 触发时推送
"""
import argparse
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

import _market_env as ME  # noqa: E402


def _idx_snaps(code):
    """指数日K：优先 data/_index_market.json（四指数齐全且带实时补丁），
    fallback kline_store（无 sh000300）。"""
    try:
        import _index_market_chart as imc
        c = (imc._load_cache() or {}).get("codes") or {}
        sn = (c.get(code) or {}).get("snaps") or []
        if sn:
            return sorted(sn, key=lambda s: s["date"])
    except Exception:  # noqa: BLE001
        pass
    try:
        from _kline_store import load_store
        sn = load_store().get(code, {}).get("snaps") or []
        return sorted(sn, key=lambda s: s["date"])
    except Exception:  # noqa: BLE001
        return []


def _dev_slope_vs(sh, tc, slope_days):
    """tech 相对 base 的累计偏离 20 日斜率（起点归一化，单位：百分点）。"""
    dsh = {s["date"]: s["close"] for s in sh if s.get("close")}
    dtc = {s["date"]: s["close"] for s in tc if s.get("close")}
    common = sorted(set(dsh) & set(dtc))
    if len(common) <= slope_days:
        return 0.0
    b0, k0 = dsh[common[0]], dtc[common[0]]
    def dev(d):
        return dtc[d] / k0 * 100.0 - dsh[d] / b0 * 100.0
    try:
        return dev(common[-1]) - dev(common[-1 - slope_days])
    except Exception:  # noqa: BLE001
        return 0.0


# 科技判定（行业 + 名称双口径，互为补充）：主板科技股改跟科创50 变盘信号。
# 回测（19万样本，科技子集 26661）：主板科技由「跟上证」改「跟科创50」后
#   盈亏比 1.41→1.61、期望 +0.03，代价是提前了结率 10.5%→18.5%（更多震荡假信号）。
TECH_IND_KW = ["半导体", "消费电子", "元件", "光学光电子", "其他电子", "电子",
               "计算机", "通信", "软件", "集成电路", "芯片", "LED", "面板",
               "PCB", "MLCC", "功率", "电子化学品"]
TECH_NAME_KW = ["半导体", "微电", "芯片", "集成", "光模块", "存储", "封测",
                "算力", "IDC", "信息", "兆易", "士兰", "英维克"]


def is_tech(industry, name):
    ind = industry or ""
    nm = name or ""
    if any(k in ind for k in TECH_IND_KW):
        return True
    if any(k in nm for k in TECH_NAME_KW):
        return True
    return False


def board_of(code, industry="", name=""):
    """按 代码前缀 + 行业/名称双口径 判定所属板块，决定跟随哪类指数 regime。

    688/689→科创板(跟科创50)；300/301→创业板(跟创业板指)；
    其余主板：科技行业/科技名称 → 跟科创50(科创50 相对上证偏离斜率)，
             非科技           → 跟上证(顶背离/转空)。

    2026-10-04 升级：主板科技股改跟随科技变盘（此前一律跟上证，会漏砍科技顶）。
    """
    c = (code or "").replace(".", "")
    if c.startswith("688") or c.startswith("689"):
        return "kc"
    if c.startswith("300") or c.startswith("301"):
        return "cyb"
    # 主板：科技 → 跟科创50
    if is_tech(industry, name):
        return "kc"
    return "main"


def regime_state(asof=None, slope_days=20, base="sh000001", tech="sh000688", cyb="sz399006"):
    """当日大盘变盘状态（只用当日及之前数据）。

    返回 dict：date / div / prev_div / rgm / prev_rgm / dev_slope(科创50) /
              dev_slope_cyb(创业板) / panic / turn_topdiv / turn_bear / turn_any
    """
    sh = _idx_snaps(base)
    if not sh:
        return {}
    if asof:
        sh = [s for s in sh if s["date"] <= asof] or sh
    if len(sh) < 65:
        return {}

    div = ME.divergence(sh, 20)
    rgm = ME.regime(sh)
    prev_div = ME.divergence(sh[:-1], 20) if len(sh) > 25 else "NONE"
    prev_rgm = ME.regime(sh[:-1]) if len(sh) > 61 else "CHOP"

    turn_topdiv = (div == "TOP" and prev_div != "TOP")
    turn_bear = (rgm == "BEAR" and prev_rgm != "BEAR")

    dev_slope = _dev_slope_vs(sh, _idx_snaps(tech), slope_days)
    dev_slope_cyb = _dev_slope_vs(sh, _idx_snaps(cyb), slope_days)

    # 涨跌停密度（恐慌判定）
    panic = False
    try:
        from _limit_stats import signal_from_cache
        from _kline_store import load_store
        sig = signal_from_cache(load_store(), sh[-1]["date"])
        if sig and sig.get("regime") == "panic":
            panic = True
    except Exception:  # noqa: BLE001
        panic = False

    return {
        "date": sh[-1]["date"],
        "div": div, "prev_div": prev_div, "rgm": rgm, "prev_rgm": prev_rgm,
        "dev_slope": round(dev_slope, 2), "dev_slope_cyb": round(dev_slope_cyb, 2),
        "panic": panic,
        "turn_topdiv": bool(turn_topdiv), "turn_bear": bool(turn_bear),
        "turn_any": bool(turn_topdiv or turn_bear),
    }


def should_exit(pnl_pct, st, board="main", use_topdiv=True, use_bear=True,
                dev_slope_thr=6.0, panic_hold=True):
    """是否应提前了结。返回 (bool, reason)。

    核心：① 必须持仓已亏损才砍（赢家让利润奔跑）；② 只在转折点触发；
          ③ 恐慌日不砍在地板上；④ 按板块选信号（2026-10-03 修，2026-10-04 扩）：
             主板科技(半导体/消费电子/计算机/通信/…) → 科创50 相对上证偏离斜率；
             科创板(688/689)   → 科创50 相对上证偏离斜率；
             创业板(300/301)   → 创业板 相对上证偏离斜率；
             主板非科技(其余)  → 上证 regime（顶背离/转空），不用科技偏离。
    """
    if not st:
        return False, "大盘数据不足"
    if pnl_pct is None:
        return False, "未知盈亏"
    if pnl_pct >= 0:
        return False, "持仓盈利，不砍（让利润奔跑）"
    if panic_hold and st.get("panic"):
        return False, "恐慌日不砍在地板上（数据：panic→未来反弹概率高）"
    reasons = []
    if board == "kc":
        if dev_slope_thr and st.get("dev_slope", 0.0) <= -dev_slope_thr:
            reasons.append("科创50偏离快速收敛(%.1f)" % st["dev_slope"])
    elif board == "cyb":
        if dev_slope_thr and st.get("dev_slope_cyb", 0.0) <= -dev_slope_thr:
            reasons.append("创业板偏离快速收敛(%.1f)" % st["dev_slope_cyb"])
    else:  # 主板：仅用上证 regime 转折点（顶背离/转空），科技偏离不砍主板票
        if use_topdiv and st.get("turn_topdiv"):
            reasons.append("顶背离刚出现")
        if use_bear and st.get("turn_bear"):
            reasons.append("大盘刚转空头")
    if not reasons:
        return False, "无变盘转折点信号"
    return True, "；".join(reasons)


def evaluate(holdings, quotes, st=None, dev_slope_thr=6.0):
    """对持仓逐只判定。holdings 为 data/_holdings.json 结构，quotes 为 {code: {price..}}。

    返回 [{code, name, price, cost, pnl, exit, reason}]
    """
    st = st or regime_state()
    out = []
    for h in holdings or []:
        code = h.get("code") or h.get("stock_code") or ""
        if not code:
            continue
        cost = None
        # 2026-09-29：data/_holdings.json 的成本字段名是 **avg**（如 19.885）
        for k in ("avg", "avg_buy_price", "avg_cost", "cost", "buy_price", "price"):
            if h.get(k):
                try:
                    cost = float(h[k])
                    break
                except (TypeError, ValueError):
                    continue
        price = None
        q = (quotes or {}).get(code) or {}
        if q.get("price"):
            try:
                price = float(q["price"])
            except (TypeError, ValueError):
                price = None
        pnl = None
        if cost and price:
            pnl = (price / cost - 1.0) * 100.0
        ex, reason = should_exit(pnl, st,
                                 board=board_of(code, h.get("sector"), h.get("name")),
                                 dev_slope_thr=dev_slope_thr)
        out.append({
            "code": code, "name": h.get("name") or h.get("stock_name") or code,
            "price": price, "cost": cost, "pnl": (round(pnl, 2) if pnl is not None else None),
            "exit": bool(ex), "reason": reason,
        })
    return out


def main():
    ap = argparse.ArgumentParser(description="大盘变盘提前止损自动判定")
    ap.add_argument("--once", action="store_true", help="跑一次并打印")
    ap.add_argument("--json", action="store_true", help="JSON 输出")
    ap.add_argument("--push", action="store_true", help="触发时推送")
    ap.add_argument("--dev-slope-thr", type=float, default=6.0)
    ap.add_argument("--asof", default=None)
    args = ap.parse_args()

    st = regime_state(asof=args.asof)
    if not st:
        print("大盘数据不足，跳过")
        return 0
    holdings = []
    try:
        p = os.path.join(os.path.dirname(_HERE), "data", "_holdings.json")
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                holdings = json.load(f)
            if isinstance(holdings, dict):
                holdings = holdings.get("holdings") or holdings.get("positions") or []
    except Exception as e:  # noqa: BLE001
        print("读持仓失败: %s" % e)

    # 行情
    quotes = {}
    if holdings:
        try:
            import _holdings_flow_daemon as hfd
            for h in holdings:
                c = h.get("code") or ""
                if c:
                    q = hfd._tencent_one(c)
                    if q:
                        quotes[c] = q
        except Exception as e:  # noqa: BLE001
            print("拉行情失败: %s" % e)

    rows = evaluate(holdings, quotes, st, dev_slope_thr=args.dev_slope_thr)
    if args.json:
        print(json.dumps({"state": st, "rows": rows}, ensure_ascii=False, indent=1))
        return 0

    print("=== 大盘变盘状态 %s ===" % st["date"])
    print("  背离=%s(前%s)  大盘=%s(前%s)  科创50偏离斜率=%s  恐慌=%s"
          % (st["div"], st["prev_div"], st["rgm"], st["prev_rgm"],
             st["dev_slope"], st["panic"]))
    print("  转折点：顶背离刚现=%s  刚转空头=%s" % (st["turn_topdiv"], st["turn_bear"]))
    print("\n=== 持仓判定 ===")
    hits = 0
    for r in rows:
        flag = "🔴提前止损" if r["exit"] else "  持有"
        print("  %-10s %-8s 现价%s 成本%s 盈亏%s%%  %s  %s"
              % (r["code"], r["name"], r["price"], r["cost"], r["pnl"], flag, r["reason"]))
        if r["exit"]:
            hits += 1
    print("\n触发提前止损: %d 只" % hits)

    if args.push and hits:
        try:
            import push_channel
            cfg = push_channel.load_notify_cfg()
            lines = ["⚠️ 大盘变盘·提前止损 (%s)" % st["date"],
                     "背离%s→%s，大盘%s→%s，科创50偏离斜率%s"
                     % (st["prev_div"], st["div"], st["prev_rgm"], st["rgm"], st["dev_slope"]),
                     ""]
            for r in rows:
                if r["exit"]:
                    lines.append("🔴 %s(%s) 现价%s 成本%s 盈亏%.2f%% → %s"
                                 % (r["name"], r["code"], r["price"], r["cost"],
                                    r["pnl"] or 0.0, r["reason"]))
            lines.append("")
            lines.append("口径：变盘转折点 + 仅当持仓已亏损（19万样本：盈亏比1.24→1.67，期望不降）")
            ok = push_channel.push("\n".join(lines), cfg) if hasattr(push_channel, "push") else False
            print("推送: %s" % ("成功" if ok else "失败/无 push 接口"))
        except Exception as e:  # noqa: BLE001
            print("推送异常: %s" % e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
