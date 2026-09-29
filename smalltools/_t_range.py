# -*- coding: utf-8 -*-
"""做T 次日交易范围预测 + 早盘情绪修正（2026-09-25 新增）

## 它解决什么问题
用户原话：「前一个交易日需要做预测一个交易范围，但是第二天要根据大盘高开低开
以及环境情绪来决定」。

现有 `_t_decision.decide(prev_close, open_, state)` 是**开盘后**决策（必须有 open_），
给的是「正T/反T/观望 + 买卖区」。本模块补的是它前面那一步：

  T-1 收盘后 → predict_range() 预测次日 [低, 高] 交易范围 → 落盘计划
  T  日开盘  → refine() 用「大盘缺口 + 板块 + 情绪」修正范围 → 调用 _t_decision 定方向

## 预测口径（不用未来函数，只用截至 T-1 的数据）
近 N 日（默认 20）真实振幅 amp = (high - low) / prev_close，取**中位数**（抗单边毛刺）；
再算振幅中「开盘价之上」的占比 up_share = (high - open) / (high - low)，用来把振幅
不对称地分配到上下两侧 —— 这样预测出的高低点不是简单对称 ±amp，而是贴合该票
惯有的日内形态（高开票通常上影大、低开票通常下影大）。

## 情绪修正（T 日早盘实际发生后才可用）
  market_gap  大盘（上证）开盘涨跌幅%
  sector_chg  个股所属板块开盘涨跌幅%
  breadth     涨跌家数比（>1 表示涨多跌少；None=未知）
情绪档 PANIC/WEAK/NEUTRAL/STRONG/EUPHORIA 影响两件事：
  1. 区间整体平移（情绪好→重心上移）
  2. 区间宽度缩放（恐慌/亢奋都放大波动，平静收窄）
最后交 `_t_decision.decide()` 定方向，本模块只负责「价位区间」。

## 用法
  python smalltools/_t_range.py 601001                      # T-1：预测次日范围
  python smalltools/_t_range.py 601001 --save               # 落盘 data/t_plans/
  python smalltools/_t_range.py 601001 --open 9.85 --market-gap -0.8 --sector -1.2
                                                            # T 日：带开盘/情绪修正
  python smalltools/_t_range.py --plan                      # 列出已落盘的计划
"""
import argparse
import json
import os
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

REPO_ROOT = os.path.dirname(HERE)
PLAN_DIR = os.path.join(REPO_ROOT, "data", "t_plans")

# 做T单边成本（印花税+佣金+滑点），振幅不足以覆盖则不该做
COST_PCT = 0.30
# 情绪档 → (重心平移系数, 宽度缩放)
MOOD_SCALE = {
    "PANIC":    (-0.45, 1.25),
    "WEAK":     (-0.20, 1.10),
    "NEUTRAL":  (0.00, 1.00),
    "STRONG":   (+0.20, 1.10),
    "EUPHORIA": (+0.40, 1.25),
}


def full_code(code):
    """6 位裸代码 → sh/sz 前缀（kline_store / 腾讯源口径）。"""
    c = (code or "").strip()
    if c.startswith(("sh", "sz", "bj")):
        return c
    if len(c) == 6 and c.isdigit():
        return ("sh" if c[0] in "56" else ("bj" if c[0] in "48" else "sz")) + c
    return c


def snaps_of(code, days=160):
    try:
        from _review_tools import _Bars
        return (_Bars().snaps(full_code(code)) or [])[-days:]
    except Exception:  # noqa: BLE001
        return []


def _median(xs):
    xs = sorted(xs)
    n = len(xs)
    if not n:
        return 0.0
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2.0


def predict_range(snaps, lookback=20, ex_div_gap=None):
    """T-1 预测次日交易范围（纯历史统计，无未来函数）。

    返回 dict：base(昨收) / pred_low / pred_high / amp_pct / up_share / enough

    ex_div_gap：除权除息日的机械缺口（= 实时今开/kline_store末根昨收 - 1，负值）。
        提供时，最后一根 bar 的前收是被除权抬高的价，改用今开作基准去失真，
        避免除权日振幅被虚假放大、range 失真。
    """
    if len(snaps) < lookback + 2:
        return None
    amps, ups = [], []
    last_i = len(snaps) - 1
    for i in range(len(snaps) - lookback, len(snaps)):
        b, p = snaps[i], snaps[i - 1]
        try:
            hi = float(b.get("high") or 0)
            lo = float(b.get("low") or 0)
            op = float(b.get("open") or 0)
            pc = float(p.get("close") or 0)
        except (TypeError, ValueError):
            continue
        if not (hi and lo and pc) or hi <= lo:
            continue
        pc_use = op if (ex_div_gap is not None and i == last_i) else pc
        amps.append((hi - lo) / pc_use * 100)
        ups.append((hi - op) / (hi - lo) if op else 0.5)
    if not amps:
        return None
    amp = _median(amps)
    up = sum(ups) / len(ups)
    base = float(snaps[-1].get("close") or 0)
    if not base:
        return None
    up = min(max(up, 0.15), 0.85)   # 防极端
    return {
        "base": round(base, 3),
        "pred_low": round(base * (1 - amp * (1 - up) / 100), 3),
        "pred_high": round(base * (1 + amp * up / 100), 3),
        "amp_pct": round(amp, 2),
        "up_share": round(up, 3),
        "enough": amp >= COST_PCT * 2,   # 振幅至少 2 倍成本才值得做T
        "asof": str(snaps[-1].get("date") or ""),
    }


def mood_of(market_gap=0.0, sector_chg=0.0, breadth=None):
    """大盘缺口 + 板块 + 涨跌家数比 → 情绪档 + 说明。"""
    score = 0.0
    if market_gap <= -1.5:
        score -= 1.0
    elif market_gap <= -0.5:
        score -= 0.5
    elif market_gap >= 1.5:
        score += 1.0
    elif market_gap >= 0.5:
        score += 0.5
    if sector_chg <= -2.0:
        score -= 0.6
    elif sector_chg >= 2.0:
        score += 0.6
    if breadth:
        if breadth >= 2.0:
            score += 0.5
        elif breadth <= 0.5:
            score -= 0.5
    score = max(-1.6, min(1.6, score))
    if score <= -1.0:
        name = "PANIC"
    elif score <= -0.3:
        name = "WEAK"
    elif score < 0.3:
        name = "NEUTRAL"
    elif score < 1.0:
        name = "STRONG"
    else:
        name = "EUPHORIA"
    return {"mood": name, "score": round(score, 2),
            "note": "大盘%+.2f%% 板块%+.2f%%" % (market_gap, sector_chg)}


def apply_mood(rng, mood):
    """把情绪平移/缩放应用到预测区间。"""
    shift, widen = MOOD_SCALE.get(mood["mood"], (0.0, 1.0))
    amp = rng["amp_pct"] * widen
    base = rng["base"]
    up = rng["up_share"]
    # 情绪好 → 重心上移（按振幅的比例平移）
    center = base * (1 + shift * amp / 100)
    return {
        "pred_low": round(center * (1 - amp * (1 - up) / 100), 3),
        "pred_high": round(center * (1 + amp * up / 100), 3),
        "amp_pct": round(amp, 2),
        "shift_pct": round(shift * rng["amp_pct"], 2),
        "widen": widen,
    }


def tiers(rng, n=3):
    """把范围切成低吸档/高抛档（做T挂单参考）。

    低吸档落在区间**下半部**（pred_low→中位，递增），高抛档落在**上半部**
    （中位→pred_high，递增），两者不重叠：buy 最高档 < sell 最低档。
    """
    lo, hi = rng["pred_low"], rng["pred_high"]
    mid = (lo + hi) / 2.0
    span_b = (mid - lo) / (n + 1)
    span_s = (hi - mid) / (n + 1)
    return {
        "buy_tiers": [round(lo + span_b * (i + 1), 3) for i in range(n)],
        "sell_tiers": [round(mid + span_s * (i + 1), 3) for i in range(n)],
    }


def refine(rng, stock_open, market_gap=0.0, sector_chg=0.0, breadth=None,
           state="OSCILLATION", slot=""):
    """T 日早盘修正：情绪 → 区间；再交 _t_decision 定方向。"""
    mood = mood_of(market_gap, sector_chg, breadth)
    adj = apply_mood(rng, mood)
    out = dict(mood, **adj)
    try:
        from _t_decision import decide
        ex_div = False
        try:
            from _dividend_drift import ex_div_check
            ctx = ex_div_check(full_code(code), snaps)
            ex_div = bool(ctx.get("is_ex_div"))
        except Exception:
            pass
        d = decide(rng["base"], stock_open, state=state, slot=slot,
                   amplitude_ok=adj["amp_pct"] >= COST_PCT * 2, ex_div=ex_div)
        out["decision"] = d
    except Exception as e:  # noqa: BLE001
        out["decision"] = {"error": "%s: %s" % (type(e).__name__, e)}
    out.update(tiers(adj))
    return out


def build_plan(code, lookback=20):
    """T-1 生成次日做T计划（预测范围 + 分档 + 除权提示）。"""
    snaps = snaps_of(code)
    rng = predict_range(snaps, lookback)
    if not rng:
        return {"error": "K线不足（需 %d+ 日）" % (lookback + 2), "code": full_code(code)}
    plan = dict(rng)
    plan.update(tiers(rng))
    plan["code"] = full_code(code)
    plan["name"] = (snaps[-1].get("name") if snaps else "") or ""
    plan["created_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    # 除权除息检测（2026-09-29）：除权日机械下杀非真跌，不恐慌止损；做T摊成本为主
    try:
        from _dividend_drift import ex_div_check
        ctx = ex_div_check(full_code(code), snaps) if snaps else {}
        if ctx.get("is_ex_div"):
            g = ctx.get("gap_pct")
            gstr = ("机械下杀 %.2f%%" % g) if g is not None else "机械下杀(分红除权)"
            plan["ex_div"] = {k: ctx[k] for k in ("gap_pct", "env", "holiday_tight", "holiday")}
            plan["ex_div_note"] = (
                "⚠️ 今日除权除息(%s)：%s（昨收已被交易所下调，非真跌）—"
                "不恐慌止损/反T；做T以高抛低吸摊成本为主（填权率≈43%%非稳赚%s），%s"
                % (ctx.get("name", "XD"), gstr,
                   "·节前资金紧控仓" if ctx["holiday_tight"] else "",
                   "弱势市等企稳再加" if ctx["env"] == "DOWN" else "大盘转强可低吸等填权"))
    except Exception:
        pass
    return plan


def save_plan(plan):
    os.makedirs(PLAN_DIR, exist_ok=True)
    p = os.path.join(PLAN_DIR, "%s.json" % datetime.now().strftime("%Y-%m-%d"))
    try:
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
        else:
            data = {}
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("plans", {})
    if isinstance(data["plans"], dict):
        data["plans"][plan["code"]] = plan
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return p


def save_batch(plans):
    """批量计划**全量覆盖**当日 plans。

    2026-09-25：单票 `save_plan` 是 merge 语义，批量跑完只会把新票塞进去，
    **已清仓的票永远留在文件里**（隆平高科/海南橡胶踩坑）。
    故批量模式最后以本次结果整体覆盖一次。
    """
    os.makedirs(PLAN_DIR, exist_ok=True)
    p = os.path.join(PLAN_DIR, "%s.json" % datetime.now().strftime("%Y-%m-%d"))
    data = {"date": datetime.now().strftime("%Y-%m-%d"), "plans": plans}
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return p


def list_plans(date=None):
    date = date or datetime.now().strftime("%Y-%m-%d")
    p = os.path.join(PLAN_DIR, "%s.json" % date)
    if not os.path.exists(p):
        return {}
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f).get("plans") or {}
    except (OSError, ValueError):
        return {}


def holdings_paths():
    """实仓文件候选路径（本仓库优先，另兼容 StockAnalysis 工作副本）。"""
    cands = [os.path.join(REPO_ROOT, "data", "_holdings.json"),
             r"E:\Android\StockAnalysis\data\_holdings.json"]
    return [p for p in cands if os.path.exists(p)]


def batch(codes=None, holdings=None, lookback=20, save=True, log=print):
    """对一批票（或全部持仓）批量生成 T-1 次日做T计划。

    收盘后跑一次，次日开盘前即可查（落 data/t_plans/YYYY-MM-DD.json）。
    """
    if not codes:
        p = holdings or (holdings_paths() or [None])[0]
        if not p or not os.path.exists(p):
            return {"error": "找不到 _holdings.json（用 --holdings 指定）"}
        try:
            with open(p, encoding="utf-8") as f:
                # 2026-09-25：只取 qty>0 的持仓（文件里曾有 qty=0 的僵尸条目
                # 如隆平高科/海南橡胶，会被误当成持仓出做T计划）
                codes = []
                for h in json.load(f):
                    if not h.get("code"):
                        continue
                    try:
                        qty = float(h.get("qty") or 0)
                    except (TypeError, ValueError):
                        qty = 0.0
                    if qty > 0:
                        codes.append(h.get("code"))
        except (OSError, ValueError) as e:
            return {"error": "读持仓失败: %s" % e}
    out = {}
    for c in codes:
        plan = build_plan(c, lookback)
        if plan.get("error"):
            out[full_code(c)] = plan
            log("  %-9s ✗ %s" % (full_code(c), plan["error"]))
            continue
        if save:
            save_plan(plan)
        out[full_code(c)] = plan
        log("  %-9s %.2f ~ %.2f  (振幅%.2f%%, %s)"
            % (full_code(c), plan["pred_low"], plan["pred_high"], plan["amp_pct"],
               "够" if plan["enough"] else "不足"))
    # 全量覆盖一次，剔除已清仓票的旧计划（merge 会残留）
    if save and out:
        p = save_batch(out)
        log("  已全量覆盖落盘 → %s" % p)
    return out


def main():
    ap = argparse.ArgumentParser(description="做T 次日范围预测 + 早盘修正")
    ap.add_argument("code", nargs="?", default="")
    ap.add_argument("--lookback", type=int, default=20)
    ap.add_argument("--save", action="store_true", help="落盘 data/t_plans/")
    ap.add_argument("--open", type=float, default=0.0, help="T日实际开盘价（触发修正）")
    ap.add_argument("--market-gap", type=float, default=0.0, help="大盘开盘涨跌幅%")
    ap.add_argument("--sector", type=float, default=0.0, help="板块涨跌幅%")
    ap.add_argument("--breadth", type=float, default=0.0, help="涨跌家数比")
    ap.add_argument("--state", default="OSCILLATION",
                    choices=["BULLISH", "OSCILLATION", "BEARISH", "CRASH"])
    ap.add_argument("--slot", default="")
    ap.add_argument("--plan", action="store_true", help="列出已落盘计划")
    ap.add_argument("--batch", action="store_true", help="对全部持仓批量出次日计划")
    ap.add_argument("--codes", default="", help="逗号分隔代码，配合 --batch")
    ap.add_argument("--holdings", default="", help="实仓 json 路径（默认 data/_holdings.json）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if args.plan:
        print(json.dumps(list_plans(), ensure_ascii=False, indent=2))
        return
    if args.batch:
        codes = [c.strip() for c in args.codes.split(",") if c.strip()] or None
        print("\n【持仓次日做T范围】")
        out = batch(codes, args.holdings or None, args.lookback, True,
                    log=lambda s: print(s))
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        elif out.get("error"):
            print("  " + out["error"])
        return
    if not args.code:
        ap.error("需要 code，或 --plan / --batch")

    plan = build_plan(args.code, args.lookback)
    if plan.get("error"):
        print(json.dumps(plan, ensure_ascii=False))
        return

    if args.open > 0:
        plan["refined"] = refine(plan, args.open, args.market_gap, args.sector,
                                 args.breadth or None, args.state, args.slot)

    if args.save:
        plan["_saved"] = save_plan(plan)

    if args.json:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return

    r = plan
    print("\n【%s %s 次日做T范围】基准日 %s 昨收 %.2f"
          % (r["code"], r.get("name") or "", r["asof"], r["base"]))
    print("  预测区间  %.2f ~ %.2f   预期振幅 %.2f%%  上行占比 %.0f%%  %s"
          % (r["pred_low"], r["pred_high"], r["amp_pct"], r["up_share"] * 100,
             "✅振幅够" if r["enough"] else "⚠振幅不足(%.2f%%)" % COST_PCT))
    print("  低吸档    " + " / ".join(str(x) for x in r["buy_tiers"]))
    print("  高抛档    " + " / ".join(str(x) for x in r["sell_tiers"]))

    rf = r.get("refined")
    if rf:
        print("\n  ── 早盘修正（大盘%+.2f%% 板块%+.2f%%）──" % (args.market_gap, args.sector))
        print("  情绪 %s(%.2f) 重心%+.2f%% 宽度×%.2f"
              % (rf["mood"], rf["score"], rf["shift_pct"], rf["widen"]))
        print("  修正区间  %.2f ~ %.2f（振幅 %.2f%%）" % (rf["pred_low"], rf["pred_high"], rf["amp_pct"]))
        print("  低吸档    " + " / ".join(str(x) for x in rf["buy_tiers"]))
        print("  高抛档    " + " / ".join(str(x) for x in rf["sell_tiers"]))
        d = rf.get("decision") or {}
        if d.get("error"):
            print("  方向      (决策失败 %s)" % d["error"])
        else:
            print("  方向      %s  缺口%+.2f%%  置信%.2f" % (d["action"], d["gap_pct"], d["confidence"]))
            print("  执行      %s" % d["entry"])
            if d.get("buy_zone"):
                print("  买区 %.2f / 卖区 %.2f" % (d["buy_zone"], d["sell_zone"]))
            print("  依据      %s" % d["note"])
    if r.get("_saved"):
        print("\n  已落盘 → %s" % r["_saved"])


if __name__ == "__main__":
    main()
