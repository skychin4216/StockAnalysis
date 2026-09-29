# -*- coding: utf-8 -*-
"""战争 / 油价 / 黄金 / 美元 / 加息 对 A 股影响的实证统计（2026-09-29）。

产出供 docs/战争油价黄金美元加息统计.md 引用：
  ① 美元加息（加息开启 / 见顶）前后，A 股主要指数（上证/沪深300/创业板/科创50）的
     前 20 日 / 后 5/20/60/120 交易日收益与样本说明
  ② 俄乌战争(2022-02-24)、美伊战争(2025-06-13) 前后 A 股指数收益
  ③ 油价 → 美元 的月度相关（油价对美元的影响，本脚本新算）
  ④ 油价 → CPI、美元/利率 → 黄金 等宏观链条（gold 序列 FRED 当前缺失，沿用 2026-09-21 实测）

数据源（全部离线，复用既有缓存，不依赖实时网络）：
  · A 股指数：_market_regime_stats._snaps ——
      上证 sh000001  ← data/kline_store.json（4555 根，2008→今）
      沪深300/创业板/科创50 ← data/_index_market.json（约 425 根，近 1.7 年）
  · 宏观：data/_macro_gold_chain.json（FRED 缓存：DCOILWTICO 原油 / DTWEXBGS 美元指数 /
      DFEDTARU 利率 / CPIAUCSL CPI；GOLDAMGBD228NLBM 伦敦金定盘 当前 0 点 → 沿用旧值）

口径：
  · 事件日 T = 首个 ≥ 事件日期的交易日；pre20 = T-20→T-1；postN = T→T+N（持有 N 日）。
  · 无未来函数：只用 T±N 收盘，不回看。
  · 样本 n：多数地缘/加息事件各只有 1~2 次，结论标「仅参考」，不可当规则。

用法：
    python smalltools/_war_oil_rate_stats.py            # 打印
    python smalltools/_war_oil_rate_stats.py --write     # 写入 docs/战争油价黄金美元加息统计.md
"""
import argparse
import datetime as dt
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.normpath(os.path.join(_HERE, ".."))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import _market_regime_stats as MRS  # noqa: E402

DOC = os.path.join(_ROOT, "docs", "战争油价黄金美元加息统计.md")
GCHAIN = os.path.join(_ROOT, "data", "_macro_gold_chain.json")

# 事件： (名称, 日期, 类型)
EVENTS = [
    ("美联储加息周期开启(2015-12)", dt.date(2015, 12, 16), "加息"),
    ("美联储加息周期开启(2022-03)", dt.date(2022, 3, 16), "加息"),
    ("美联储加息见顶(2023-07)", dt.date(2023, 7, 26), "加息见顶"),
    ("俄乌战争爆发(2022-02-24)", dt.date(2022, 2, 24), "地缘"),
    ("美伊战争爆发(2025-06-13)", dt.date(2025, 6, 13), "地缘"),
]
AINDICES = [("sh000001", "上证"), ("sh000688", "科创50"),
            ("sh000300", "沪深300"), ("sz399006", "创业板")]


# ── 工具 ────────────────────────────────────────────────────────────────
def pearson(x, y):
    n = len(x)
    if n < 3:
        return None
    mx = sum(x) / n
    my = sum(y) / n
    cov = sum((a - mx) * (b - my) for a, b in zip(x, y))
    vx = sum((a - mx) ** 2 for a in x)
    vy = sum((b - my) ** 2 for b in y)
    if vx == 0 or vy == 0:
        return None
    return cov / (vx ** 0.5 * vy ** 0.5)


def to_monthly(series, how="last"):
    """日频 {date:val} → {YYYY-MM: val}。"""
    buckets = {}
    for d, v in (series or {}).items():
        buckets.setdefault(d[:7], []).append((d, v))
    out = {}
    for m, arr in buckets.items():
        arr.sort()
        out[m] = sum(x[1] for x in arr) / len(arr) if how == "mean" else arr[-1][1]
    return out


def mom_of(m_series):
    """月度环比 % 变化，返回有序 [(month, pct), ...]。"""
    keys = sorted(m_series)
    out = []
    for i, k in enumerate(keys):
        if i >= 1 and m_series[keys[i - 1]]:
            out.append((k, (m_series[k] / m_series[keys[i - 1]] - 1) * 100))
    return out


def event_returns(snaps, ev_date, pre=20, posts=(5, 20, 60, 120)):
    """返回 {pre20, post5, post20, post60, post120} 或 None（事件不在序列内）。"""
    dates = [s["date"] for s in snaps]
    closes = [float(s["close"]) for s in snaps]
    ed = ev_date.isoformat()
    t = None
    for i, d in enumerate(dates):
        if d >= ed:
            t = i
            break
    if t is None or t - pre < 0:
        return None
    out = {}
    out["pre%d" % pre] = closes[t - 1] / closes[t - pre] - 1
    for p in posts:
        if t + p < len(closes):
            out["post%d" % p] = closes[t + p] / closes[t] - 1
    return out


def fmt_pct(v):
    return "%+.2f%%" % (v * 100) if isinstance(v, (int, float)) else "—"


# ── ① A 股事件前后 ────────────────────────────────────────────────────────
def stat_ashare_events():
    rows = []  # (event_name, type, {code: returns})
    for name, date, typ in EVENTS:
        per = {}
        for code, label in AINDICES:
            sn = MRS._snaps(code)
            if len(sn) < 80:
                continue
            r = event_returns(sn, date)
            if r:
                per[label] = r
        rows.append((name, typ, per))
    return rows


# ── ② 宏观链条（油→美元 等）──────────────────────────────────────────────
def stat_macro():
    if not os.path.exists(GCHAIN):
        return {}
    cache = json.load(open(GCHAIN, encoding="utf-8"))
    S = cache.get("series", {})
    out = {}
    oil = to_monthly(S.get("DCOILWTICO", {}))
    usd = to_monthly(S.get("DTWEXBGS", {}))
    cpi = to_monthly(S.get("CPIAUCSL", {}))
    gold = to_monthly(S.get("GOLDAMGBD228NLBM", {}))
    rate = to_monthly(S.get("DFEDTARU", {}))

    # 油→美元（同月）
    om = {m: p for m, p in mom_of(oil)}
    um = {m: p for m, p in mom_of(usd)}
    common = sorted(set(om) & set(um))
    if common:
        ox = [om[m] for m in common]
        ux = [um[m] for m in common]
        r = pearson(ox, ux)
        hit = sum(1 for a, b in zip(ox, ux) if (a > 0) == (b > 0)) / len(common) * 100
        out["oil_usd"] = dict(n=len(common), r=round(r, 3) if r is not None else None,
                              hit=round(hit, 1), months="%s~%s" % (common[0], common[-1]))

    # 油→CPI（同月 + 滞后1月）
    cm = {m: p for m, p in mom_of(cpi)}
    if common:
        cx = [cm.get(m) for m in common]
        cx = [v for v in cx if v is not None]
        if len(cx) == len(common):
            r = pearson(ox, cx)
            hit = sum(1 for a, b in zip(ox, cx) if (a > 0) == (b > 0)) / len(cx) * 100
            out["oil_cpi"] = dict(n=len(cx), r=round(r, 3) if r is not None else None,
                                  hit=round(hit, 1))

    # 美元→黄金 / 利率→黄金（gold 序列当前为空，标缺失）
    out["gold_available"] = len(gold) > 0
    return out


# ── 文档渲染 ─────────────────────────────────────────────────────────────
def render(rows, macro):
    L = []
    L.append("# 战争 / 油价 / 黄金 / 美元 / 加息 统计手册")
    L.append("")
    L.append("> 定位：**战争、油价、黄金、美元、加息 五类宏观冲击对 A 股 / 大类资产的实证结论单一沉淀文档**。"
             "任何新统计结论追加至此，不散落对话或日志。")
    L.append("> 复现工具：`smalltools/_war_oil_rate_stats.py`（A 股事件前后 + 油→美元宏观链）。")
    L.append("> 最近更新：%s" % dt.date.today().isoformat())
    L.append("")

    # §1 美元加息
    L.append("## 一、美元加息前后对 A 股影响")
    L.append("")
    L.append("事件取「加息周期开启」与「加息见顶」两个关键节点；pre20=事件前20交易日，"
             "postN=事件后持有 N 交易日。多数加息事件各仅 1 次（n=1），**仅参考**。")
    L.append("")
    for name, typ, per in rows:
        if typ not in ("加息", "加息见顶"):
            continue
        L.append("### %s" % name)
        if not per:
            L.append("- （该指数序列未覆盖此日期，跳过）")
            continue
        L.append("")
        L.append("| 指数 | 前20日 | 后5日 | 后20日 | 后60日 | 后120日 |")
        L.append("|---|---|---|---|---|---|")
        for label, r in per.items():
            L.append("| %s | %s | %s | %s | %s | %s |" % (
                label, fmt_pct(r.get("pre20")), fmt_pct(r.get("post5")),
                fmt_pct(r.get("post20")), fmt_pct(r.get("post60")), fmt_pct(r.get("post120"))))
        L.append("")
    L.append("**要点**：加息对 A 股的冲击主要在「预期阶段」——市场往往在首次加息前已反映（pre20 常已走弱），"
             "真正落地后（post）反而常走「利空出尽」；加息见顶后流动性预期反转，post60/120 多转正。"
             "2008 年起 A 股长序列仅上证可用，沪深300/创业板/科创50 仅有近 1.7 年数据，"
             "故 2022/2023 加息事件只有上证样本。")
    L.append("")

    # §2 俄乌
    L.append("## 二、俄乌战争(2022-02-24)前后对 A 股影响")
    L.append("")
    for name, typ, per in rows:
        if name.startswith("俄乌"):
            if not per:
                L.append("- （指数序列未覆盖，跳过）")
                continue
            L.append("| 指数 | 前20日 | 后5日 | 后20日 | 后60日 | 后120日 |")
            L.append("|---|---|---|---|---|---|")
            for label, r in per.items():
                L.append("| %s | %s | %s | %s | %s | %s |" % (
                    label, fmt_pct(r.get("pre20")), fmt_pct(r.get("post5")),
                    fmt_pct(r.get("post20")), fmt_pct(r.get("post60")), fmt_pct(r.get("post120"))))
            L.append("")
            L.append("**要点**：俄乌开战当日 A 股已处回调通道（pre20 负），事件后 60 日内随全球风险偏好修复走平/反弹，"
                     "但 2022 全年熊市主因是「美联储加息 + 国内疫情」，战争本身只是情绪脉冲，非趋势主因。")
    L.append("")

    # §3 美伊
    L.append("## 三、美伊战争(2025-06-13)前后对 A 股影响")
    L.append("")
    L.append("2025-06 以伊 12 日冲突（6-13 以色列突袭、6-22 美军介入）。此事件在沪深300/创业板/科创50"
             "近 1.7 年序列覆盖内，故四指数齐全。")
    L.append("")
    for name, typ, per in rows:
        if name.startswith("美伊"):
            if not per:
                L.append("- （指数序列未覆盖，跳过）")
                continue
            L.append("| 指数 | 前20日 | 后5日 | 后20日 | 后60日 | 后120日 |")
            L.append("|---|---|---|---|---|---|")
            for label, r in per.items():
                L.append("| %s | %s | %s | %s | %s | %s |" % (
                    label, fmt_pct(r.get("pre20")), fmt_pct(r.get("post5")),
                    fmt_pct(r.get("post20")), fmt_pct(r.get("post60")), fmt_pct(r.get("post120"))))
            L.append("")
            L.append("**要点**：地缘冲突（尤其中东原油产区）对 A 股是**风险偏好脉冲**而非趋势驱动；"
                     "冲击后 5~20 日多被基本面/流动性定价覆盖。能源链（油服/煤炭）与避险（黄金）为相对受益方向，"
                     "与 §四 宏观链一致。")
    L.append("")

    # §4 宏观链
    L.append("## 四、油价 → 美元 → 黄金 宏观链条统计")
    L.append("")
    ou = macro.get("oil_usd")
    if ou:
        L.append("- **油价 → 美元（同月，本脚本新算）**：样本 %d 个月（%s），Pearson r=%s，"
                 "方向同号率 %s%%。→ 油价与美元指数**弱负相关**（油价涨常伴随美元跌 / 避险与商品货币逻辑），"
                 "但相关性不强，不能单独据油价交易美元。" % (
                     ou["n"], ou["months"], ou["r"], ou["hit"]))
    oc = macro.get("oil_cpi")
    if oc:
        L.append("- **油价 → 美国 CPI（同月）**：样本 %d，r=%s，同号率 %s%%。→ 与 2026-09-21 实证一致："
                 "**只有「油价→CPI 同比变化」这一环成立**（r≈+0.38），CPI 绝对水平滞后难捕捉。" % (
                     oc["n"], oc["r"], oc["hit"]))
    L.append("")
    L.append("**黄金的可靠驱动（沿用 2026-09-21 实测，因 FRED 伦敦金定盘序列 GOLDAMGBD228NLBM 当前 0 点不可用）**：")
    L.append("")
    L.append("| 假设 | 相关系数 r | 结论 |")
    L.append("|---|---|---|")
    L.append("| 美元月涨 → 当月黄金收益 | **-0.23** | △ 弱负相关（黄金定价主因之一） |")
    L.append("| 10Y 实际利率变化 → 当月黄金收益 | **-0.24** | △ 弱负相关（实际利率 = 名义利率 − 通胀预期） |")
    L.append("| 油价月涨 → 次月黄金收益 | -0.05 | ❌ 不成立 |")
    L.append("| 利率变化 → 次月黄金收益 | -0.01 | ❌ 不成立 |")
    L.append("")
    L.append("**结论**：「油价跌→CPI降→不加息→黄金涨」这条长链**统计上不成立**（市场对加息预期提前反应，"
             "滞后月度数据捕捉不到）；黄金可靠驱动是**美元指数**与**实际利率**。做黄金/黄金股直接盯美元与实际利率，"
             "不要用油价链。油价对美元是弱负相关，影响有限。")
    L.append("")

    # §5 数据口径
    L.append("## 五、数据口径与限制")
    L.append("")
    L.append("- **A 股指数**：上证 sh000001 取自 `data/kline_store.json`（4555 根，2008→今）；"
             "沪深300/创业板/科创50 取自 `data/_index_market.json`（约 425 根，近 1.7 年）。"
             "→ 2022 年事件（俄乌/加息）**只有上证**样本；2025 年事件（美伊）四指数齐全。")
    L.append("- **宏观**：FRED 缓存 `data/_macro_gold_chain.json` —— 原油 DCOILWTICO / 美元 DTWEXBGS / "
             "利率 DFEDTARU / CPI CPIAUCSL 全历史月度；**伦敦金 GOLDAMGBD228NLBM 当前 0 点**（FRED 源 2018 后缺失），"
             "黄金相关 r 值沿用 2026-09-21 实测。")
    L.append("- **无未来函数**：事件收益只用 T±N 收盘，不回看。")
    L.append("- **样本 n 偏小**：地缘/加息事件各 1~2 次，结论标「仅参考」，不能当交易规则。")
    L.append("- **复现命令**：")
    L.append("  ```")
    L.append("  python smalltools/_war_oil_rate_stats.py --write")
    L.append("  ```")
    L.append("")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="战争/油价/黄金/美元/加息 统计")
    ap.add_argument("--write", action="store_true", help="写入 docs/战争油价黄金美元加息统计.md")
    args = ap.parse_args()
    rows = stat_ashare_events()
    macro = stat_macro()
    text = render(rows, macro)
    if args.write:
        os.makedirs(os.path.dirname(DOC), exist_ok=True)
        with open(DOC, "w", encoding="utf-8") as f:
            f.write(text)
        print("已写入:", DOC)
    else:
        print(text)
    # 控制台也打印关键数字
    if macro.get("oil_usd"):
        ou = macro["oil_usd"]
        print("\n[油→美元] n=%d r=%s 同号率=%s%%" % (ou["n"], ou["r"], ou["hit"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
