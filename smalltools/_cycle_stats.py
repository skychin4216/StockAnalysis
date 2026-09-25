# -*- coding: utf-8 -*-
"""周期股实证统计（2026-09-25 新增）

## 为什么有这个脚本
用户 2026-09-25 复盘提出**周期股铁律**：「买在 PE 高（利润低/亏损），卖在 PE 低（利润爆表）」。
但现有 `FinancialHealthNode` 是**反的**：`pe <= 0 → 0 分直接剔除`、`PE 0~30 得分最高`，
且挂在全部 12 个 pipeline 上 → 按周期逻辑该买的票全被当垃圾剔掉。

用户明确要求（不拍脑袋）：
  「如果是周期性股票，一般是在什么样的亏损和盈利范围，以及对应的周期是在哪个时间段，
    同时亏损，但是可以肯定业绩能够反转。」

本脚本用真实数据回答三个问题，产出用于**给新节点定阈值**：

  Q1 范围  周期股在「周期底」和「周期顶」的 EPS / ROE / PE 分别落在什么区间？
  Q2 时长  一轮周期多久（从一个业绩谷到下一个谷）？股价底领先还是滞后业绩底？
  Q3 反转  处于底部时，什么先行信号能预示业绩反转（相关性最强的是哪个）？

最后一项最关键：**底部组 vs 顶部组的买入持有 N 年收益分布**，直接验证铁律是否成立。

## 数据源
- 财务：新浪 `vFD_FinancialGuideLine`（`ctrl=YYYY` + `displaytype=0`），
  每次返回该年 4 个报告期，取 `12-31` 年报列。字段：摊薄EPS/每股净资产/ROE/
  扣非净利/净利增长率/主营收入增长率/销售毛利率。
  ⚠ 新浪会限流（ConnectionReset）→ 必须限速 + 重试 + 本地缓存。
- 股价：本地 `data/market_data.db` 的 `kline` 表（688 票 / 2008-2026，带前后缀 secid）。

## 用法
  python smalltools/_cycle_stats.py fetch          # 拉全部样本财务（限速+缓存+重试）
  python smalltools/_cycle_stats.py fetch --limit 6   # 先小样本试
  python smalltools/_cycle_stats.py table          # 每票年度 EPS/ROE/PE 表
  python smalltools/_cycle_stats.py stat           # 核心统计（范围/时长/反转/收益分组）
"""
import argparse
import json
import os
import re
import sqlite3
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
DB = os.path.join(REPO, "data", "market_data.db")
CACHE_DIR = os.path.join(REPO, "data", "cycle", "fin")
OUT_JSON = os.path.join(REPO, "data", "cycle", "stats.json")

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
BASE = ("http://money.finance.sina.com.cn/corp/go.php/vFD_FinancialGuideLine"
        "/stockid/%s/ctrl/%d/displaytype/0.phtml")

# 样本：必须在 688 只 kline 池内，否则算不了股价
SAMPLES = {
    "煤炭": ["sh601088", "sh600188", "sh601898", "sh601001", "sh601225",
             "sh601666", "sz000983", "sh600985"],
    "有色": ["sh601899", "sh600362", "sz000807", "sh600111", "sh601600",
             "sh600219", "sz002532", "sz000878", "sh600547"],
    "化工": ["sh600160", "sz000545", "sh600426", "sh600309"],
    "石油": ["sh600028", "sh601857"],
    "钢铁": ["sh600117", "sh600019"],
    "航运": ["sh601919", "sh601018"],
}

FIELDS = [
    "摊薄每股收益(元)",
    "每股净资产_调整后(元)",
    "净资产收益率(%)",
    "扣除非经常性损益后的净利润(元)",
    "净利润增长率(%)",
    "主营业务收入增长率(%)",
    "销售毛利率(%)",
]

YEARS = list(range(2013, 2026))   # 2013~2025 年报


# ────────────────────────── 抓取 ──────────────────────────

def _cells(tr):
    cs = [re.sub(r"<[^>]+>", "", c).strip()
          for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)]
    return [c for c in cs if c]


def fetch_year(code, year, retry=3, sleep=0.45):
    """抓一只票一年的财务（含 4 个报告期），返回 {report_date: {field: val}}。"""
    for att in range(retry):
        try:
            txt = urllib.request.urlopen(
                urllib.request.Request(BASE % (code[2:], year), headers=UA),
                timeout=20).read().decode("gbk", "ignore")
            trs = re.findall(r"<tr[^>]*>(.*?)</tr>", txt, re.S)
            rows = {}
            dates = []
            for tr in trs:
                cs = _cells(tr)
                if len(cs) < 2:
                    continue
                if cs[0] == "报告日期":
                    dates = cs[1:]
                elif cs[0] in FIELDS:
                    rows[cs[0]] = cs[1:]
            out = {}
            for i, d in enumerate(dates):
                out[d] = {f: (vals[i] if i < len(vals) else "")
                          for f, vals in rows.items()}
            time.sleep(sleep)
            return out
        except Exception:  # noqa: BLE001
            time.sleep(1.5 * (att + 1))
    return {}


def _cache_path(code):
    return os.path.join(CACHE_DIR, "%s.json" % code)


def fetch_code(code, years=YEARS, limit=None, sleep=0.45, offline=False):
    """拉一只票全部年份（利用已有缓存，缺的才联网）。

    offline=True → 只读缓存，绝不联网（防止意外全量抓取）。
    """
    p = _cache_path(code)
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
    else:
        data = {}
    if offline:
        return data
    todo = [y for y in years if str(y) not in data][:limit] if limit else \
           [y for y in years if str(y) not in data]
    for y in todo:
        d = fetch_year(code, y, sleep=sleep)
        data[str(y)] = d
        time.sleep(sleep)
    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    return data


def annual(code, data=None, offline=True):
    """→ {2015: {eps, bps, roe, kf_profit, np_growth, rev_growth, gm}}（只取年报 12-31）。

    默认 offline=True 只读缓存 —— 曾踩坑：`annual()` 内部调用 `fetch_code()` 不带 limit，
    导致 `--limit 3` 实际拉了全量 13 年。
    """
    data = data or fetch_code(code, offline=offline)
    out = {}
    for y, reports in data.items():
        col = None
        for d in reports:
            if d.endswith("12-31"):
                col = d
                break
        if not col:
            continue
        r = reports[col]

        def num(name, scale=1.0):
            v = r.get(name) or ""
            try:
                return float(v) * scale
            except ValueError:
                return None

        out[int(y)] = {
            "eps": num("摊薄每股收益(元)"),
            "bps": num("每股净资产_调整后(元)"),
            "roe": num("净资产收益率(%)"),
            "kf": num("扣除非经常性损益后的净利润(元)", 1.0),
            "np_growth": num("净利润增长率(%)"),
            "rev_growth": num("主营业务收入增长率(%)"),
            "gm": num("销售毛利率(%)"),
        }
    return out


# ────────────────────────── 股价 ──────────────────────────

def yearly_prices(secid):
    """→ {2015: {'avg':..,'end':..,'high':..,'low':..}}（本地 kline 聚合）。"""
    if not os.path.exists(DB):
        return {}
    c = sqlite3.connect(DB)
    rows = c.execute(
        "select substr(date,1,4), avg(close), max(close), min(close) "
        "from kline where secid=? group by substr(date,1,4)", (secid,)).fetchall()
    c.close()
    out = {}
    for y, avg, hi, lo in rows:
        try:
            out[int(y)] = {"avg": avg, "high": hi, "low": lo}
        except (TypeError, ValueError):
            continue
    # 年末收盘（该年最后一根）
    c = sqlite3.connect(DB)
    end = c.execute(
        "select substr(date,1,4), close from kline where secid=? "
        "order by date asc", (secid,)).fetchall()
    c.close()
    for y, cl in end:
        try:
            out[int(y)]["end"] = cl
        except (KeyError, ValueError):
            continue
    return out


# ────────────────────────── 分析 ──────────────────────────

def build_rows(code_name_pairs):
    """→ [{code, name, year, eps, roe, pe, price_end, ...}, ...]"""
    rows = []
    for code, name in code_name_pairs:
        fin = annual(code)
        px = yearly_prices(code)
        for y, f in sorted(fin.items()):
            p = px.get(y) or {}
            end = p.get("end") or p.get("avg")
            eps = f["eps"]
            pe = round(end / eps, 1) if (end and eps and eps > 0) else None
            rows.append({
                "code": code, "name": name, "year": y,
                "eps": eps, "roe": f["roe"], "bps": f["bps"],
                "np_growth": f["np_growth"], "rev_growth": f["rev_growth"],
                "gm": f["gm"], "price_end": end,
                "pe": pe, "loss": bool(eps is not None and eps <= 0),
            })
    return rows


def _quantile(xs, q):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    i = min(len(xs) - 1, max(0, int(q * len(xs))))
    return round(xs[i], 3)


def fwd_return(px, y, n):
    """从 y 年末到 y+n 年末的股价涨幅%。"""
    a = (px.get(y) or {}).get("end")
    b = (px.get(y + n) or {}).get("end")
    if not a or not b:
        return None
    return round((b / a - 1) * 100, 2)


def analyze(pairs, verbose=True):
    """核心统计：范围 / 时长 / 反转 / 收益分组。"""
    rows = build_rows(pairs)
    by_code = {}
    for r in rows:
        by_code.setdefault(r["code"], []).append(r)

    res = {"n_rows": len(rows), "n_code": len(by_code), "groups": {}, "cycle_len": [],
           "bottoms": [], "tops": [], "reverse": []}

    for code, rs in by_code.items():
        rs = sorted(rs, key=lambda x: x["year"])
        epss = [r["eps"] for r in rs if r["eps"] is not None]
        if len(epss) < 6:
            continue
        lo, hi = min(epss), max(epss)
        lo_q = _quantile(epss, 0.25)
        hi_q = _quantile(epss, 0.75)
        px = yearly_prices(code)
        # 底部/顶部分组
        for r in rs:
            e = r["eps"]
            if e is None:
                continue
            bucket = None
            if e <= lo_q:
                bucket = "bottom"
            elif e >= hi_q:
                bucket = "top"
            if bucket:
                item = dict(r)
                item["fwd1"] = fwd_return(px, r["year"], 1)
                item["fwd2"] = fwd_return(px, r["year"], 2)
                item["fwd3"] = fwd_return(px, r["year"], 3)
                item["bucket"] = bucket
                res[bucket + "s"].append(item)
        # 周期时长：业绩谷 → 下一个谷
        troughs = [rs[i]["year"] for i in range(1, len(rs) - 1)
                   if rs[i]["eps"] is not None and rs[i - 1]["eps"] is not None
                   and rs[i + 1]["eps"] is not None
                   and rs[i]["eps"] <= rs[i - 1]["eps"] and rs[i]["eps"] <= rs[i + 1]["eps"]]
        for a, b in zip(troughs, troughs[1:]):
            gap = b - a
            if 2 <= gap <= 12:
                res["cycle_len"].append({"code": code, "from": a, "to": b, "years": gap})
        # 反转：底部年 → 次年 EPS 是否回升，与哪些先行指标相关
        for i, r in enumerate(rs[:-1]):
            nx = rs[i + 1]
            if r["eps"] is None or nx["eps"] is None:
                continue
            if r["eps"] > lo_q:
                continue
            res["reverse"].append({
                "code": code, "year": r["year"],
                "eps": r["eps"], "next_eps": nx["eps"],
                "up": nx["eps"] > r["eps"],
                "gm": r["gm"], "np_growth": r["np_growth"],
                "rev_growth": r["rev_growth"], "roe": r["roe"],
            })

    def fstat(items, key, label):
        vals = [it[key] for it in items if it.get(key) is not None]
        if not vals:
            return {"n": 0}
        win = sum(1 for v in vals if v > 0)
        return {"label": label, "n": len(vals), "win%": round(win / len(vals) * 100, 1),
                "median": _quantile(vals, 0.5), "p25": _quantile(vals, 0.25),
                "p75": _quantile(vals, 0.75), "mean": round(sum(vals) / len(vals), 2)}

    for b in ("bottoms", "tops"):
        items = res[b]
        res["groups"][b] = {
            "n": len(items),
            "loss%": round(sum(1 for i in items if i["loss"]) / len(items) * 100, 1) if items else 0,
            "eps_range": [_quantile([i["eps"] for i in items], q) for q in (0.25, 0.5, 0.75)],
            "roe_range": [_quantile([i["roe"] for i in items], q) for q in (0.25, 0.5, 0.75)],
            "pe_range": [_quantile([i["pe"] for i in items], q) for q in (0.25, 0.5, 0.75)],
            "fwd1": fstat(items, "fwd1", "持有1年%"),
            "fwd2": fstat(items, "fwd2", "持有2年%"),
            "fwd3": fstat(items, "fwd3", "持有3年%"),
        }
    lens = [c["years"] for c in res["cycle_len"]]
    res["cycle_len_stat"] = {"n": len(lens), "median": _quantile(lens, 0.5),
                             "min": min(lens) if lens else None,
                             "max": max(lens) if lens else None}
    return res


def stat_of(vals):
    if not vals:
        return {"n": 0}
    win = sum(1 for v in vals if v > 0) / len(vals) * 100
    return {"n": len(vals), "win%": round(win, 1),
            "median": _quantile(vals, 0.5), "mean": round(sum(vals) / len(vals), 2)}


def analyze_deep(pairs):
    """严谨版统计（修正「按个股历史分位」的方法学偏差）。

    A 绝对分组：不看个股历史分位，只按当年 EPS 落在哪个绝对区间（真亏损/微利/中等/较高）
      → 这才对应「买在亏损」的实战定义。
    B 行业 pooled：周期是**行业级**现象。先算每个行业每年的中位 ROE，
      把该行业 ROE 最低的 1/3 年份定义为「行业周期底」，再看这些年份买入的持有收益。
    C 分行业：单独输出每个行业（用户关注煤炭）。
    """
    rows = build_rows(pairs)
    px_cache = {}

    def px_of(code):
        if code not in px_cache:
            px_cache[code] = yearly_prices(code)
        return px_cache[code]

    def holds(items, n):
        vals = []
        for r in items:
            v = fwd_return(px_of(r["code"]), r["year"], n)
            if v is not None:
                vals.append(v)
        return vals

    buckets = [
        ("真亏损 EPS<=0", lambda e: e is not None and e <= 0),
        ("微利 0<EPS<=0.15", lambda e: e is not None and 0 < e <= 0.15),
        ("中等 0.15<EPS<=0.80", lambda e: e is not None and 0.15 < e <= 0.80),
        ("较高 EPS>0.80", lambda e: e is not None and e > 0.80),
    ]
    out = {"abs_groups": [], "by_industry": {}}
    for label, pred in buckets:
        items = [r for r in rows if pred(r["eps"])]
        if not items:
            continue
        out["abs_groups"].append({
            "label": label, "n": len(items),
            "n_code": len({i["code"] for i in items}),
            "years": sorted({i["year"] for i in items}),
            "h1": stat_of(holds(items, 1)),
            "h2": stat_of(holds(items, 2)),
            "h3": stat_of(holds(items, 3)),
        })

    # ── B/C：行业级周期 ──
    ind = {}
    for r in rows:
        i = r["name"].split("/")[0]
        ind.setdefault(i, []).append(r)
    for name, rs in ind.items():
        # 行业中位 ROE by year
        iy = {}
        for r in rs:
            if r["roe"] is not None:
                iy.setdefault(r["year"], []).append(r["roe"])
        med = {y: sorted(v)[len(v) // 2] for y, v in iy.items() if v}
        if len(med) < 5:
            continue
        ys = sorted(med, key=lambda y: med[y])
        third = max(1, len(ys) // 3)
        low_years, high_years = set(ys[:third]), set(ys[-third:])
        low = [r for r in rs if r["year"] in low_years]
        high = [r for r in rs if r["year"] in high_years]
        out["by_industry"][name] = {
            "n_code": len({r["code"] for r in rs}),
            "years": sorted(med),
            "low_years": sorted(low_years), "high_years": sorted(high_years),
            "roe_low": round(sorted(med.values())[0], 2),
            "roe_high": round(sorted(med.values())[-1], 2),
            "bottom": {str(n): stat_of(holds(low, n)) for n in (1, 2, 3)},
            "top": {str(n): stat_of(holds(high, n)) for n in (1, 2, 3)},
        }
    return out


def load_names():
    if not os.path.exists(DB):
        return {}
    c = sqlite3.connect(DB)
    d = dict(c.execute("select distinct secid, name from kline where name is not null").fetchall())
    c.close()
    return d


def all_pairs():
    names = load_names()
    pairs = []
    for ind, codes in SAMPLES.items():
        for c in codes:
            if c in names:
                pairs.append((c, "%s/%s" % (ind, names[c])))
    return pairs


def main():
    ap = argparse.ArgumentParser(description="周期股实证统计")
    ap.add_argument("cmd", choices=["fetch", "table", "stat", "deep"])
    ap.add_argument("--limit", type=int, default=0, help="每票最多拉几年（试跑用）")
    ap.add_argument("--sleep", type=float, default=0.45)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    pairs = all_pairs()

    if args.cmd == "fetch":
        print("样本 %d 只 × %d 年" % (len(pairs), len(YEARS)))
        for i, (code, name) in enumerate(pairs, 1):
            before = len(annual(code) or {})
            fetch_code(code, limit=args.limit, sleep=args.sleep)
            now = len(annual(code) or {})
            print("  [%2d/%d] %s %-16s 年报覆盖 %d→%d" % (i, len(pairs), code, name[:14], before, now))
        return

    if args.cmd == "table":
        rows = build_rows(pairs)
        print("年度 EPS / ROE / PE（期交所 --- 表示无或亏损）\n")
        print("%-10s %-18s %-6s %8s %8s %10s %10s" % ("代码", "名称", "年", "EPS", "ROE%", "年末价", "PE"))
        for r in rows[-80:]:
            print("%-10s %-18s %-6s %8s %8s %10s %10s" % (
                r["code"], r["name"][:16], r["year"],
                "---" if r["eps"] is None else round(r["eps"], 3),
                "---" if r["roe"] is None else round(r["roe"], 2),
                "---" if r["price_end"] is None else round(r["price_end"], 2),
                "亏损" if r["loss"] else ("---" if r["pe"] is None else r["pe"])))
        return

    if args.cmd == "deep":
        d = analyze_deep(pairs)
        os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
        with open(os.path.join(os.path.dirname(OUT_JSON), "deep_stats.json"),
                  "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
        if args.json:
            print(json.dumps(d, ensure_ascii=False, indent=2))
            return
        print("\n【A 绝对 EPS 分组】买入后持有收益（不按个股历史分位，只按当年绝对盈利水平）\n")
        print("%-22s %5s %5s | %-24s | %-24s | %-24s"
              % ("分组", "样本", "票数", "持有1年", "持有2年", "持有3年"))
        for g in d["abs_groups"]:
            cells = []
            for h in ("h1", "h2", "h3"):
                s = g[h]
                cells.append("n=%-3d 胜率%5.1f%% 中位%7.2f%%" % (s["n"], s["win%"], s["median"])
                             if s.get("n") else "-")
            print("%-22s %5d %5d | %s | %s | %s"
                  % (g["label"], g["n"], g["n_code"], cells[0], cells[1], cells[2]))
            print("%-22s  年份跨度 %s..%s" % ("", g["years"][0], g["years"][-1]))

        print("\n【B 行业级 pooled】按行业每年中位 ROE 划分行业周期底/顶，再看买入持有收益\n")
        for name, v in d["by_industry"].items():
            print("── %s（%d 只，ROE 区间 %.2f%% ~ %.2f%%）" % (name, v["n_code"], v["roe_low"], v["roe_high"]))
            print("   行业周期底年 %s   行业周期顶年 %s" % (v["low_years"], v["high_years"]))
            for tag in ("bottom", "top"):
                line = []
                for n in ("1", "2", "3"):
                    s = v[tag][n]
                    line.append("H%s n=%-3d 胜率%5.1f%% 中位%7.2f%%" % (n, s["n"], s["win%"], s["median"])
                                if s.get("n") else "H%s -" % n)
                print("   %-8s %s" % ("底部买入" if tag == "bottom" else "顶部买入", " | ".join(line)))
            print()
        return

    if args.cmd == "stat":
        res = analyze(pairs)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return
        print("\n【周期股实证统计】样本 %d 只 / %d 条年度记录\n" % (res["n_code"], res["n_rows"]))
        for b, label in (("bottoms", "周期底部（EPS 后 25% 分位）"), ("tops", "周期顶部（EPS 前 25% 分位）")):
            g = res["groups"][b]
            if not g["n"]:
                continue
            print("── %s：%d 个样本年，其中亏损占 %.1f%%" % (label, g["n"], g["loss%"]))
            print("   EPS  四分位  %s" % g["eps_range"])
            print("   ROE%% 四分位  %s" % g["roe_range"])
            print("   PE   四分位  %s（仅盈利样本）" % g["pe_range"])
            for k in ("fwd1", "fwd2", "fwd3"):
                s = g[k]
                if s.get("n"):
                    print("   %-10s 样本%3d  胜率%5.1f%%  中位%7.2f%%  均值%7.2f%%"
                          % (s["label"], s["n"], s["win%"], s["median"] or 0, s["mean"]))
            print()
        cl = res["cycle_len_stat"]
        print("── 周期时长（业绩谷→下一个谷）：样本 %d 段，中位 %s 年，区间 %s~%s 年"
              % (cl["n"], cl["median"], cl["min"], cl["max"]))

        rev = [r for r in res["reverse"] if r["gm"] is not None and r["np_growth"] is not None]
        if rev:
            up = [r for r in rev if r["up"]]
            print("\n── 业绩反转判据：底部年样本 %d，次年 EPS 回升 %d 例（%.1f%%）"
                  % (len(rev), len(up), len(up) / len(rev) * 100))
            for key in ("gm", "np_growth", "rev_growth", "roe"):
                a = [r[key] for r in up if r[key] is not None]
                b = [r[key] for r in rev if not r["up"] and r[key] is not None]
                if a and b:
                    print("   %-11s 反转组中位 %8s   未反转组中位 %8s   Δ=%s"
                          % (key, _quantile(a, 0.5), _quantile(b, 0.5),
                             round((_quantile(a, 0.5) or 0) - (_quantile(b, 0.5) or 0), 2)))
        os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
        with open(OUT_JSON, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        print("\n→ %s" % OUT_JSON)


if __name__ == "__main__":
    main()
