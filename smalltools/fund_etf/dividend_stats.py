# -*- coding: utf-8 -*-
"""除权除息后股价走势统计（2026-09-25 新增）

## 背景
用户持有兖矿能源(sh600188)，2026-09-29 是除权除息日。用户想知道：
「统计一下股息分红之后股价走势，分周期股和成长股（如果还有其他分类请说明）」

## 方法论要点
1. **数据源**
   - 分红方案：新浪 `vISSUE_ShareBonus`，一次请求返回该票全部历史分红记录。
     行格式（空格分隔）：公告日期 送股 转增 派息 状态 除权除息日 股权登记日
     其中「送股/转增/派息」单位是**每 10 股**。
   - 价格：本地 `data/market_data.db` 的 `kline`（688 票 / 2008-2026）。
2. **⚠ 复权口径**
   本地 kline 是**前复权**（最新价=真实价，历史价被累计分红/送转下调，已验证：
   兖矿 2026-09-24 收 19.76 为真实价，2023-07 仅 12.007）。
   因此本脚本算出的收益率 = **含息总回报（total return / 填权口径）**，
   除息日的机械跳空已被消除，正是我们想度量的「填权」强弱，
   而不是会被 -3% 除息缺口污染的名义股价。
3. **对照组**：同期 `sh000001`（上证）收益 → 超额收益 alpha。

## 分类（用户要求周期/成长，另补 3 类）
- 周期资源：煤钢有色化工石油航运水泥造纸橡胶
- 科技成长：半导体软件电子医药新能源军工AI数据
- 红利公用：电力水务燃气公路铁路港口机场
- 金融地产：银行保险券商信托地产
- 消费制造：食品饮料家电汽车纺服家居

## 用法
  python smalltools/_dividend_stats.py fetch          # 抓分红历史（限速+缓存）
  python smalltools/_dividend_stats.py stat           # 统计除息后走势
  python smalltools/_dividend_stats.py check 600188   # 看单票分红明细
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
import re
import sqlite3
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time
import urllib.request
REPO = _ROOT
DB = os.path.join(REPO, "data", "market_data.db")
CACHE = os.path.join(REPO, "data", "cycle", "div")
OUT = os.path.join(REPO, "data", "cycle", "dividend_stats.json")

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
DIV_URL = ("http://money.finance.sina.com.cn/corp/go.php/vISSUE_ShareBonus"
           "/stockid/%s.phtml")

BENCH = "sh000001"
HOLDS = (5, 10, 20, 60)

# ⚠ 前复权会把「早年的价」减到负数/极小值：兖矿累计分红巨大，
#   kline 里 2018-06-08 收盘 = -0.16、2020-07-07 = -1.232（已核 exist）。
#   这类价位算收益率会得到 -54% 股息率、+1811% 涨幅等垃圾值 → 必须过滤。
MIN_PX = 0.5

# ── 分类：简称关键词。dict 顺序 = 优先级（先强特征，避免「银行」被抓进周期）──
CATEGORY_KWS = {
    "金融地产": ["银行", "保险", "证券", "券商", "信托", "租赁", "地产", "置业", "金控"],
    "红利公用": ["电力", "水务", "燃气", "公路", "铁路", "港口", "机场", "高速",
                 "公用", "环保", "热电", "水电", "发电", "核电", "供水"],
    "周期资源": ["煤炭", "焦煤", "煤业", "矿业", "钢铁", "特钢", "铜", "铝", "锌", "铅",
                 "黄金", "白银", "有色", "稀土", "钛", "石油", "石化", "化工", "化纤",
                 "航运", "海运", "水泥", "造纸", "纸业", "橡胶", "磷", "氯碱", "能源资源"],
    "科技成长": ["科技", "电子", "半导体", "芯片", "芯", "软件", "生物", "医药", "药",
                 "新能源", "锂", "光伏", "军工", "航空", "智能", "数据", "光盘", "科创",
                 "创新", "医疗", "信息", "网络", "光", "电科"],
    "消费制造": ["食品", "饮料", "酒", "家电", "汽车", "纺服", "服饰", "家居",
                 "乳业", "乳品", "服装", "肉制品", "农牧", "养殖"],
}


def classify(name):
    """按简称关键词分类（多字词，顺序优先）。返回类名 or None。"""
    if not name:
        return None
    for cat, kws in CATEGORY_KWS.items():
        for k in kws:
            if k in name:
                return cat
    return None


def _cells(tr):
    cs = [re.sub(r"<[^>]+>", "", c).strip()
          for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)]
    return [c for c in cs if c]


# ────────────────────────── 抓取 ──────────────────────────

def fetch_dividends(secid, sleep=0.4, retry=3, offline=False):
    """抓一只票的分红历史。返回 [{ announce, ex_date, reg_date, cash10, send, trans }]"""
    code = secid[2:]
    p = os.path.join(CACHE, "%s.json" % secid)
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            pass
    if offline:
        return []
    txt = ""
    for att in range(retry):
        try:
            txt = urllib.request.urlopen(
                urllib.request.Request(DIV_URL % code, headers=UA),
                timeout=20).read().decode("gbk", "ignore")
            break
        except Exception:  # noqa: BLE001
            time.sleep(1.5 * (att + 1))
    time.sleep(sleep)
    recs = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", txt, re.S):
        cs = _cells(tr)
        if len(cs) < 5:
            continue
        dates = [c for c in cs if re.fullmatch(r"\d{4}-\d{2}-\d{2}", c.replace("　", ""))]
        nums = [c for c in cs if re.fullmatch(r"-?\d+(\.\d+)?", c)]
        if len(dates) < 3 or len(nums) < 3:
            continue
        # dates[0]=公告日，最后一个=股权登记日，倒数第二=除权除息日
        recs.append({
            "announce": dates[0],
            "ex_date": dates[-2] if len(dates) >= 2 else dates[-1],
            "reg_date": dates[-1],
            "send": _f(nums[0]), "trans": _f(nums[1]) or 0.0,
            "cash10": _f(nums[2]) if len(nums) > 2 else 0.0,
        })
    os.makedirs(CACHE, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(recs, f, ensure_ascii=False)
    return recs


def _f(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


# ────────────────────────── 价格 ──────────────────────────

_px = {}


def prices(secid):
    """返回 [(date, close)] 升序。缓存。"""
    if secid in _px:
        return _px[secid]
    if not os.path.exists(DB):
        return []
    c = sqlite3.connect(DB)
    rows = c.execute("select date, close from kline where secid=? order by date",
                     (secid,)).fetchall()
    c.close()
    _px[secid] = rows
    return rows


def ret_after(secid, date, n):
    """从 date（含）起持有 n 个交易日的收益率(%)，并给出同期大盘超额。"""
    rows = prices(secid)
    idx = {d: i for i, (d, _) in enumerate(rows)}
    if date not in idx:
        return None, None
    i = idx[date]
    if i + n >= len(rows):
        return None, None
    p0, p1 = rows[i][1], rows[i + n][1]
    if not p0 or not p1 or p0 <= MIN_PX or p1 <= MIN_PX:
        return None, None
    r = (p1 / p0 - 1) * 100
    brows = prices(BENCH)
    bidx = {d: k for k, (d, _) in enumerate(brows)}
    if date in bidx:
        j = bidx[date]
        if j + n < len(brows):
            b0, b1 = brows[j][1], brows[j + n][1]
            if b0 and b1 and b0 > MIN_PX and b1 > MIN_PX:
                return r, r - (b1 / b0 - 1) * 100
    return r, None


# ────────────────────────── 统计 ──────────────────────────

def _q(xs, q):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    return round(xs[min(len(xs) - 1, max(0, int(q * len(xs))))], 2)


def stat_of(vals):
    # 近期事件可能缺失长持有期（如 T+60 未走完）→ 先滤除 None
    vals = [v for v in vals if v is not None]
    if not vals:
        return {"n": 0}
    win = sum(1 for v in vals if v > 0) / len(vals) * 100
    return {"n": len(vals), "win%": round(win, 1),
            "median": _q(vals, 0.5), "mean": round(sum(vals) / len(vals), 2)}


def load_pool():
    if not os.path.exists(DB):
        return {}
    c = sqlite3.connect(DB)
    rows = c.execute("select distinct secid, name from kline where name is not null").fetchall()
    c.close()
    return {s: n for s, n in rows if n}


def build_events(pool, per_cat=25, offline=True):
    """抓 + 组装除息事件。每类最多 per_cat 只。"""
    by_cat = {}
    for secid, name in pool.items():
        cat = classify(name)
        if cat and len(by_cat.setdefault(cat, [])) < per_cat:
            by_cat[cat].append((secid, name))
    events = []
    for cat, pairs in by_cat.items():
        for secid, name in pairs:
            for r in fetch_dividends(secid, offline=offline):
                if not r["ex_date"] or not (r["cash10"] or r["send"]):
                    continue
                events.append({"cat": cat, "secid": secid, "name": name, **r})
    return events


def analyze(events):
    out = {}
    for e in events:
        row = {}
        for n in HOLDS:
            r, a = ret_after(e["secid"], e["ex_date"], n)
            row["r%d" % n] = r
            row["a%d" % n] = a
        e.update(row)
        e["has_ret"] = e.get("r5") is not None
    res = {"n_events": len(events),
           "n_valid": sum(1 for e in events if e["has_ret"]),
           "by_cat": {}, "by_yield": {}}
    for cat in sorted({e["cat"] for e in events}):
        es = [e for e in events if e["cat"] == cat and e["has_ret"]]
        if not es:
            continue
        res["by_cat"][cat] = {
            "n": len(es), "n_code": len({e["secid"] for e in es}),
            "yield%_median": _q([_yield_of(e) for e in es], 0.5),
            **{("r%d" % n): stat_of([e["r%d" % n] for e in es]) for n in HOLDS},
            **{("a%d" % n): stat_of([e["a%d" % n] for e in es]) for n in HOLDS},
        }
    # 按股息率分层（跨类别）
    ys = [e for e in events if e["has_ret"] and _yield_of(e) is not None]
    for lo, hi, label in [(0, 1, "股息率<1%"), (1, 3, "1%~3%"), (3, 99, ">3%")]:
        es = [e for e in ys if lo <= (_yield_of(e) or 0) < hi]
        if es:
            res["by_yield"][label] = {
                "n": len(es), **{("r%d" % n): stat_of([e["r%d" % n] for e in es]) for n in HOLDS}}
    return res


def _yield_of(e):
    """除息日附近股息率%(每10股派息折算成每股，除以当时股价)。"""
    rows = prices(e["secid"])
    idx = {d: i for i, (d, _) in enumerate(rows)}
    if e["ex_date"] not in idx or not e.get("cash10"):
        return None
    i = idx[e["ex_date"]]
    p = rows[max(0, i - 1)][1]
    if not p or p <= MIN_PX:      # 前复权失真区间直接丢弃
        return None
    return round((e["cash10"] / 10.0) / p * 100, 3)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["fetch", "stat", "check"])
    ap.add_argument("target", nargs="?")
    ap.add_argument("--per-cat", type=int, default=25)
    ap.add_argument("--sleep", type=float, default=0.4)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    pool = load_pool()

    if a.cmd == "check":
        code = a.target or "600188"
        secid = code if code.startswith(("sh", "sz")) else \
            ("sh" if code.startswith("6") else "sz") + code
        recs = fetch_dividends(secid, offline=False, sleep=a.sleep)
        print("%s %s 分红历史：%d 条\n" % (secid, pool.get(secid, ""), len(recs)))
        print("%-12s %-12s %8s %8s %10s %8s" % ("公告日", "除权除息日", "派息/10股", "送股", "股息率%", "T+20跌涨%"))
        for r in recs[:14]:
            y = _yield_of({"secid": secid, "ex_date": r["ex_date"], "cash10": r["cash10"]})
            rr, _ = ret_after(secid, r["ex_date"], 20)
            print("%-12s %-12s %8s %8s %10s %8s" % (
                r["announce"], r["ex_date"], r["cash10"], r["send"],
                "---" if y is None else y, "---" if rr is None else round(rr, 2)))
        return

    if a.cmd == "fetch":
        by_cat = {}
        for secid, name in pool.items():
            cat = classify(name)
            if cat and len(by_cat.setdefault(cat, [])) < a.per_cat:
                by_cat[cat].append((secid, name))
        tot = 0
        for cat, ps in by_cat.items():
            print("── %s：%d 只" % (cat, len(ps)))
            for secid, name in ps:
                got = len(fetch_dividends(secid, offline=False, sleep=a.sleep))
                tot += got
                print("   %-10s %-12s %d 条分红" % (secid, name[:10], got))
        print("\n合计 %d 条分红记录，缓存于 %s" % (tot, CACHE))
        return

    if a.cmd == "stat":
        ev = build_events(pool, per_cat=a.per_cat, offline=True)
        res = analyze(ev)
        if a.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return
        print("\n【除权除息后股价走势】样本 %d 个除息事件 / 有效 %d 个"
              % (res["n_events"], res["n_valid"]))
        print("口径：本地 kline 为**前复权**，故收益=含息总回报（填权口径），已消除除息机械跳空\n")
        print("%-10s %5s %6s %9s | %-30s | %-30s | %-30s"
              % ("分类", "事件", "票数", "股息率%", "T+5", "T+10", "T+20"))
        for cat, v in res["by_cat"].items():
            def cell(tag):
                s = v[tag]
                return "n=%-3d 胜率%5.1f%% 中位%7.2f%%" % (s["n"], s["win%"], s["median"]) if s.get("n") else "-"
            print("%-10s %5d %6s %9s | %s | %s | %s"
                  % (cat, v["n"], v["n_code"], v["yield%_median"],
                     cell("r5"), cell("r10"), cell("r20")))
            sc = v.get("a20", {})
            if sc.get("n"):
                print("%-10s %20s 超额收益(T+20)：胜率%5.1f%% 中位%7.2f pp"
                      % ("", "", sc["win%"], sc["median"] or 0))
            print()
        if res["by_yield"]:
            print("【按股息率分层】")
            for label, v in res["by_yield"].items():
                line = " | ".join(
                    "T+%d n=%-3d 胜率%5.1f%% 中位%7.2f%%" % (
                        n, v["r%d" % n]["n"], v["r%d" % n]["win%"], v["r%d" % n]["median"])
                    for n in HOLDS if v["r%d" % n].get("n"))
                print("  %-12s %s" % (label, line))
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        print("\n→ %s" % OUT)


if __name__ == "__main__":
    main()
