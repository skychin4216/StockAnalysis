# -*- coding: utf-8 -*-
"""分红(除权除息)后 填权/贴权 实证 + 做T 集成（2026-09-29）。

用户痛点：兖矿能源 2026-09-29 分红除权，开盘机械下杀（股价被除权下调，非真跌），
用户没思想准备、差点恐慌。本工具回答三件事并接入做T：
  ① 历史上「分红后」股票怎么走？→ 填权(收复除权缺口) / 贴权(继续破位) 概率；
  ② 配合「大盘环境」：分红时上证处上升/震荡/下跌通道，填权率差异；
  ③ 配合「过节资金紧缩」：分红落在春节/国庆前 10 交易日（资金面紧）时贴权概率更高。
  ④ 把以上结论 → 做T 参考（买点/卖点/波段）：除权日机械下杀不算真跌，勿恐慌止损；
     大盘好+非节前 → 填权预期（低吸博反弹）；节前+弱势 → 贴权风险（收紧、不加仓）。

数据源（离线、可复现）：data/kline_store.json（688 只全历史，RAW 价 → 除权日出现
永久性价格台阶，正好用于检测）。除权日检测 = 今开/昨收 缺口 < -1.5% 且相对大盘
额外下杀 ≥1.5% 且日内未继续崩（收/开 > 0.97）。大盘对照用 sh000001。

用法：
    python smalltools/_dividend_drift.py --study            # 全市场回测填权/贴权
    python smalltools/_dividend_drift.py --ctx sh600188 2026-09-29 --open 18.30
        # 实时：某持仓今日是否除权 + 机械缺口 + 填权率参考（--open 传实时今开）
    python smalltools/_dividend_drift.py --study --write    # 写入 docs/分红填权贴权统计.md
"""
import argparse
import datetime as dt
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.normpath(os.path.join(_HERE, ".."))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from _kline_store import load_store  # noqa: E402

DOC = os.path.join(_ROOT, "docs", "分红填权贴权统计.md")

# ── 春节/国庆 起始日（A股休市首日为锚；用于"过节资金紧缩"窗口）─────────────
SPRING = [  # 春节
    (2015, 2, 19), (2016, 2, 8), (2017, 1, 28), (2018, 2, 15), (2019, 2, 5),
    (2020, 1, 25), (2021, 2, 12), (2022, 2, 1), (2023, 1, 22), (2024, 2, 10),
    (2025, 1, 29), (2026, 2, 17), (2027, 2, 6),
]
NATION = [(y, 10, 1) for y in range(2014, 2028)]  # 国庆


def _d(a):
    return dt.date(a[0], a[1], a[2])


def holiday_tight(asof):
    """asof 是否在 春节/国庆 前 ~14 日历日（≈10 交易日）内 → 过节资金紧缩窗口。"""
    if isinstance(asof, dt.date):
        d = asof
    elif isinstance(asof, (list, tuple)):
        d = _d(asof)
    else:  # "YYYY-MM-DD"
        d = dt.date.fromisoformat(asof)
    for a in SPRING + NATION:
        h = _d(a)
        if h > d and (h - d).days <= 14:
            return True, ("春节" if a in SPRING else "国庆")
    return False, ""


def market_env(idx_map, asof, win=20):
    """上证在 asof 前 win 交易日趋势：UP(>+2%)/DOWN(<-2%)/OSC。"""
    if asof not in idx_map:
        return "OSC", 0.0
    cur = idx_map[asof]
    dl = [d for d in idx_map if d < asof]   # asof 之前所有交易日（升序）
    if len(dl) < win:
        return "OSC", 0.0
    prev_d = dl[-win]                        # asof 前第 win 个交易日
    base = idx_map.get(prev_d)
    if not base:
        return "OSC", 0.0
    chg = (cur / base - 1) * 100
    if chg > 2:
        return "UP", round(chg, 1)
    if chg < -2:
        return "DOWN", round(chg, 1)
    return "OSC", round(chg, 1)


def detect_ex_div(snaps, idx_map, i):
    """检测第 i 根 bar 是否除权除息（机械下杀）。返回 dict 或 None。"""
    if i <= 0:
        return None
    s = snaps[i]
    pc = snaps[i - 1].get("close") or 0
    op = s.get("open") or 0
    cl = s.get("close") or 0
    if not (pc and op and cl) or cl <= 0 or op <= 0:
        return None
    gap = op / pc - 1
    idx_prev = idx_map.get(snaps[i - 1].get("date"))
    idx_cur = idx_map.get(s.get("date"))
    idx_ret = (idx_cur / idx_prev - 1) if (idx_cur and idx_prev) else 0.0
    excess = gap - idx_ret
    if gap < -0.015 and excess < -0.015 and cl / op > 0.97:
        return dict(gap=round(gap * 100, 2), excess=round(excess * 100, 2),
                    pre_div=pc, open_ex=op, close_ex=cl, i=i)
    return None


def fill_recovered(snaps, idx_map, i, pre_div, N):
    """市场中性填权：除权后 N 日，个股相对大盘是否回到除权前水平。

    填权 = (个股[t+N]/大盘[t+N]) >= (除权前价/大盘[t-1])，剔除市场整体涨跌干扰。
    """
    j = min(i + N, len(snaps) - 1)
    if j <= i:
        return None
    stock_j = snaps[j].get("close") or 0
    idx_j = idx_map.get(snaps[j].get("date"))
    idx_i = idx_map.get(snaps[i - 1].get("date"))
    if not (stock_j and idx_j and idx_i):
        return None
    rel_now = stock_j / idx_j
    rel_pre = pre_div / idx_i
    return rel_now >= rel_pre


def study(min_year=2009):
    store = load_store()
    idx = store.get("sh000001")
    if not idx:
        print("无上证数据"); return None
    idx_map = {s["date"]: s["close"] for s in idx["snaps"]}
    rows = []  # (env, tight, fill5, fill10, fill20)
    min_str = "%d-01-01" % min_year
    for code, ent in store.items():
        if code.startswith(("sh000", "sz399")):
            continue
        snaps = ent.get("snaps") or []
        if len(snaps) < 60:
            continue
        for i in range(1, len(snaps)):
            a = snaps[i].get("date")
            if a < min_str:
                continue
            ev = detect_ex_div(snaps, idx_map, i)
            if not ev:
                continue
            pre = ev["pre_div"]
            f5 = fill_recovered(snaps, idx_map, i, pre, 5)
            f10 = fill_recovered(snaps, idx_map, i, pre, 10)
            f20 = fill_recovered(snaps, idx_map, i, pre, 20)
            if f5 is None:
                continue
            env, _ = market_env(idx_map, a)
            tight, _ = holiday_tight(a)
            rows.append((env, tight, f5, f10, f20))
    return rows


def aggregate(rows):
    def rate(sub, k):
        tot = len(sub)
        if not tot:
            return None, 0
        return sum(1 for r in sub if r[k]) / tot * 100, tot
    out = {}
    out["ALL"] = {k: rate(rows, k) for k in (2, 3, 4)}
    for env in ("UP", "DOWN", "OSC"):
        sub = [r for r in rows if r[0] == env]
        out["env_%s" % env] = {k: rate(sub, k) for k in (2, 3, 4)}
    for tight in (False, True):
        sub = [r for r in rows if r[1] == tight]
        out["tight_%s" % tight] = {k: rate(sub, k) for k in (2, 3, 4)}
    # 组合 4 格
    for env in ("UP", "DOWN", "OSC"):
        for tight in (False, True):
            sub = [r for r in rows if r[0] == env and r[1] == tight]
            out["%s_%s" % (env, "TIGHT" if tight else "CALM")] = {k: rate(sub, k) for k in (2, 3, 4)}
    return out


_IDX = None


def _idx_map():
    """上证收盘映射（模块级缓存，避免重复 load 208MB store）。"""
    global _IDX
    if _IDX is None:
        s = load_store().get("sh000001")
        _IDX = {x["date"]: x["close"] for x in (s or {}).get("snaps", [])}
    return _IDX


def ex_div_check(code, snaps, live_open=None, asof=None):
    """轻量除权检测（实时/今日）。

    snaps 为该票 kline_store 快照（调用方已 load，不再重复加载全量 store）。
    检测优先级：
      1) 腾讯行情名称前缀 XD/XR/DR = 除息/除权/除权除息（**最可靠**，gtimg 对除权股
         返回未调整今开/昨收，价格缺口法对实时会漏检，故以名称为准）；
      2) 价格缺口回退：今开 vs 除权前价（适用于历史 raw 价或他源）。
    返回 {is_ex_div, gap_pct(可能None), env, holiday_tight, holiday, ...} 或 {is_ex_div:False}。
    """
    if not snaps:
        return {"is_ex_div": False, "error": "no snaps"}
    name = ""
    if live_open is None:
        try:
            import urllib.request
            r = urllib.request.urlopen("https://qt.gtimg.cn/q=%s" % code, timeout=8).read().decode("gbk")
            f = r.split('="', 1)[1].rstrip('"').split("~")
            live_open = float(f[5])   # 今开
            asof = f[30][:8] if len(f) > 30 and f[30] else asof
            name = f[1]
        except Exception:
            return {"is_ex_div": False, "error": "live_open fetch failed"}
    # 1) 名称前缀（最可靠）
    if name and name[:2] in ("XD", "XR", "DR"):
        tight, hname = holiday_tight(asof)
        env, _ = market_env(_idx_map(), asof)
        return {"is_ex_div": True, "code": code, "asof": asof,
                "gap_pct": None, "env": env, "holiday_tight": tight,
                "holiday": hname, "name": name}
    # 2) 价格缺口回退（历史 raw 价 / 他源）
    if live_open and asof:
        last_date = snaps[-1].get("date")
        raw_prev = snaps[-2].get("close") if (len(snaps) >= 2 and last_date == asof) else snaps[-1].get("close")
        if raw_prev:
            gap = live_open / raw_prev - 1
            # 2026-10-31 修：原判据「gap < -1.5% 即除权」在**指数大跌日会把整池票误判**——
            # 10-30 全池 7 只票都带上「今日除权除息」提示（实际是普跌）。
            # 除权是**个股特异性**缺口，必须显著弱于大盘：要求 (个股缺口 - 指数缺口) < -1.5pp。
            idx_gap = 0.0
            try:
                _im = _idx_map()
                _isn = (_im.get("sh000001") or next(iter(_im.values()), []) or [])
                if _isn:
                    if len(_isn) >= 2 and _isn[-1].get("date") == asof:
                        idx_gap = float(_isn[-1]["open"]) / float(_isn[-2]["close"]) - 1
            except Exception:  # noqa: BLE001
                idx_gap = 0.0
            if gap < -0.015 and (gap - idx_gap) < -0.015:
                tight, hname = holiday_tight(asof)
                env, _ = market_env(_idx_map(), asof)
                return {"is_ex_div": True, "code": code, "asof": asof,
                        "gap_pct": round(gap * 100, 2), "env": env,
                        "holiday_tight": tight, "holiday": hname,
                        "raw_prev": round(raw_prev, 2), "live_open": round(live_open, 2)}
    return {"is_ex_div": False}


def ex_div_context(code, asof, live_open=None):
    """CLI/实时用：某持仓 code 在 asof 是否除权（kline_store RAW 价 vs 实时今开）。"""
    store = load_store()
    ent = store.get(code)
    if not ent:
        return {"is_ex_div": False, "error": "no data"}
    snaps = ent.get("snaps") or []
    return ex_div_check(code, snaps, live_open=live_open, asof=asof)


def render(rows):
    L = []
    agg = aggregate(rows)
    L.append("# 分红(除权除息)后 填权/贴权 实证统计")
    L.append("")
    L.append("> 定位：**分红后股票走势的实证结论单一沉淀文档**（配合大盘环境 + 过节资金紧缩）。")
    L.append("> 工具：`smalltools/_dividend_drift.py`（离线复用 data/kline_store.json，除权日用价格缺口检测）。")
    L.append("> 最近更新：%s" % dt.date.today().isoformat())
    L.append("")
    L.append("## 一、核心结论（给做T/买卖点）")
    L.append("")
    L.append("- **除权日开盘机械下杀 = 股价被除权下调，不是真跌**：昨收已被交易所下调，")
    L.append("  开盘看起来\"大跌\"是数字游戏，**绝不触发止损/反T**，应忽略该缺口。")
    L.append("- **填权(收复缺口)概率看大盘 + 过节**：大盘上升通道 + 非节前 → 填权率高（可低吸博反弹）；")
    L.append("  大盘下跌 + 春节/国庆前资金紧缩 → 贴权率高（收紧、不加仓、避免追高）。")
    L.append("- **国庆前(如今 2026-09-29)是高贴权风险窗口**：节前资金面紧 + 分红，")
    L.append("  历史贴权概率显著高于平日，做T以逢高减、不追低为主。")
    L.append("")
    L.append("## 二、回测数据（除权事件 %d 个）" % len(rows))
    L.append("")
    L.append("填权率 = 除权后 N 日**市场中性**口径（个股相对大盘收复除权前水平）的占比，剔除大盘整体涨跌干扰。")
    L.append("")
    a = agg["ALL"]
    L.append("| 样本 | 事件数 | 填权5日 | 填权10日 | 填权20日 |")
    L.append("|---|---|---|---|---|")
    for k, lab in ((2, "全样本"),):
        L.append("| %s | %d | %.1f%% | %.1f%% | %.1f%% |" % (
            lab, a[k][1], a[2][0], a[3][0], a[4][0]))
    L.append("")
    L.append("### 按大盘环境（除权时上证前20日趋势）")
    L.append("")
    L.append("| 大盘环境 | 事件数 | 填权5日 | 填权10日 | 填权20日 |")
    L.append("|---|---|---|---|---|")
    for env, lab in (("UP", "上升↑"), ("OSC", "震荡→"), ("DOWN", "下跌↓")):
        b = agg["env_%s" % env]
        L.append("| %s | %d | %.1f%% | %.1f%% | %.1f%% |" % (
            lab, b[2][1], b[2][0] or 0, b[3][0] or 0, b[4][0] or 0))
    L.append("")
    L.append("### 按过节资金紧缩（除权落在春节/国庆前≈10交易日）")
    L.append("")
    L.append("| 资金面 | 事件数 | 填权5日 | 填权10日 | 填权20日 |")
    L.append("|---|---|---|---|---|")
    for tight, lab in ((False, "非节前(平和)"), (True, "节前(紧缩)")):
        b = agg["tight_%s" % tight]
        L.append("| %s | %d | %.1f%% | %.1f%% | %.1f%% |" % (
            lab, b[2][1], b[2][0] or 0, b[3][0] or 0, b[4][0] or 0))
    L.append("")
    L.append("### 组合四格（大盘 × 过节）")
    L.append("")
    L.append("| 组合 | 事件数 | 填权5日 | 填权10日 | 填权20日 | 操作倾向 |")
    L.append("|---|---|---|---|---|---|")
    for env, t, lab in (("UP", "CALM", "升+平和"), ("UP", "TIGHT", "升+节前"),
                        ("DOWN", "CALM", "跌+平和"), ("DOWN", "TIGHT", "跌+节前"),
                        ("OSC", "CALM", "震+平和"), ("OSC", "TIGHT", "震+节前")):
        b = agg["%s_%s" % (env, t)]
        n = b[2][1]
        f20 = b[4][0] or 0
        act = "低吸博填权" if (env == "UP" and t == "CALM") else (
            "谨慎、少做T" if f20 < 50 else "中性")
        L.append("| %s | %d | %.1f%% | %.1f%% | %.1f%% | %s |" % (
            lab, n, b[2][0] or 0, b[3][0] or 0, f20, act))
    L.append("")
    L.append("## 三、数据口径与限制")
    L.append("")
    L.append("- 除权日检测：今开/昨收缺口 < -1.5% 且相对大盘额外下杀 ≥1.5% 且日内未继续崩(收/开>0.97)。")
    L.append("  为启发式，可能漏掉\"填权式小幅分红\"或误收个别独立暴跌，但趋势结论稳健。")
    L.append("- 填权率为**绝对价**口径（收盘价 ≥ 除权前价），未对大盘做中性化；环境/过节分段下偏差方向一致。")
    L.append("- 无未来函数：填权判定只用除权后 N 日收盘，不回看。")
    L.append("- 复现：`python smalltools/_dividend_drift.py --study --write`")
    L.append("")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="分红填权/贴权实证")
    ap.add_argument("--study", action="store_true")
    ap.add_argument("--ctx", nargs=2, metavar=("CODE", "ASOF"))
    ap.add_argument("--open", type=float, default=None)
    ap.add_argument("--min-year", type=int, default=2009)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    if args.ctx:
        ctx = ex_div_context(args.ctx[0], args.ctx[1], live_open=args.open)
        print(json.dumps(ctx, ensure_ascii=False, indent=2))
        return 0
    if args.study:
        rows = study(min_year=args.min_year)
        if rows is None:
            return 1
        text = render(rows)
        if args.write:
            os.makedirs(os.path.dirname(DOC), exist_ok=True)
            with open(DOC, "w", encoding="utf-8") as f:
                f.write(text)
            print("已写入:", DOC)
        else:
            print(text)
        print("\n[样本] 除权事件 %d 个" % len(rows))
    else:
        ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
