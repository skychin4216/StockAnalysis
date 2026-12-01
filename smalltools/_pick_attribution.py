# -*- coding: utf-8 -*-
"""选股归因：最近 N 个交易日的「选到的股票」表现 + 「漏选的热涨股」对比。

数据源（与 `_patrol_recent.py` 不同，注意区分）
------------------------------------------------
- `_patrol_recent.py` 读 `_records/_pick_reviews.json`（`_self_review.py` 的**结算账本**），
  只覆盖**回溯/自动结算**过的选股。
- 本脚本读 `data/market_data.db`：
  - `push_record`  实盘推送账本，`title` 形如「盘中选股 10:42 | 2026-09-21」，
    正文里是"DAG 当日选股（N只）"名单 → **实盘真实选股**（含午间/盘中各轮）。
  - `kline`        日K（97 万行），用来算**前向收益**与**涨幅榜**。

为什么要单独一个脚本：实盘每 10 分钟推一轮选股，一天几十条，而结算账本只记
「已结算」的部分。要回答"这几天选得怎么样、哪些涨的没选中"，必须直接用
实盘推送 + 日K 自己算。

已知重要限制（结论必须带这个前缀）
------------------------------------------------
1. **归档引擎指纹 ≠ 当前引擎**：推送正文自带
   `⚠归档非当前引擎(fp 7581d3cf680be54d≠a3db93fbac489183)`。
   即这些名单由**旧版引擎**产出，用它评估"当前引擎好不好"是不严谨的；
   要严谨评估需用当前引擎重跑同一历史区间（`_walk_forward.py`）。
2. **asof 滞后一天**：标题的日期是 asof，通常为**上一交易日**（当日日K未完整）。
   所以"最近 5 日"按 asof 口径统计。
3. 盘中多轮选股会重复，按 asof 日期聚合去重（保留出现次数）。

用法
----
    python _pick_attribution.py --days 5
    python _pick_attribution.py --days 5 --top 20 --json data/_attrib.json
"""
import argparse
import json
import os
import re
import sqlite3
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DB = os.path.join(ROOT, "data", "market_data.db")
OUT_JSON = os.path.join(ROOT, "data", "_pick_attribution.json")

# 「名称(600111)」——实盘正文里的标的写法
PICK_RE = re.compile(r"([\u4e00-\u9fa5A-Za-z0-9\*]{2,10})\s*\((\d{6})\)")
# 标题里的 asof 日期
TITLE_DATE_RE = re.compile(r"\|\s*(\d{4}-\d{2}-\d{2})")


def board(code):
    """按代码前缀判定所属板块（含涨跌幅限制，直接影响"能涨多少"）。"""
    if code.startswith(("300", "301", "302")):
        return "创业板(20%)"
    if code.startswith(("688", "689")):
        return "科创板(20%)"
    if code.startswith(("83", "87", "43", "92")):
        return "北交所(30%)"
    if code.startswith("6"):
        return "沪主板(10%)"
    if code.startswith(("000", "001", "002", "003")):
        return "深主板(10%)"
    return "其他"


def norm(secid):
    """kline.secid 归一成 6 位代码（形如 1.600111 / sh600111 / 600111）。"""
    s = str(secid)
    for sep in (".", "sh", "sz", "bj"):
        s = s.replace(sep, " ")
    parts = [p for p in s.split() if p.strip()]
    for p in reversed(parts):
        if p.isdigit() and len(p) == 6:
            return p
    digits = re.sub(r"\D", "", s)
    return digits[-6:] if len(digits) >= 6 else digits


def load_picks(cur, days):
    """从 push_record 取最近 days 个 asof 日的选股名单。

    @return (asof -> {code: {"name":..., "rounds":n}}, 排序后的 asof 列表)
    """
    cur.execute("""SELECT title, content FROM push_record
                   WHERE title LIKE '%选股%' AND content LIKE '%当日选股%'
                   ORDER BY id DESC""")
    by_day = defaultdict(dict)
    for title, content in cur.fetchall():
        m = TITLE_DATE_RE.search(title or "")
        if not m:
            continue
        asof = m.group(1)
        hits = PICK_RE.findall(content or "")
        if not hits:
            continue
        for name, code in hits:
            slot = by_day[asof].setdefault(code, {"name": name, "rounds": 0})
            slot["rounds"] += 1
    days_sorted = sorted(by_day.keys(), reverse=True)[:days]
    return {d: by_day[d] for d in days_sorted}, sorted(days_sorted)


def load_kline(cur):
    """读全量日K → {6位代码: [(date, close), ...] 升序}，以及交易日历。"""
    cur.execute("SELECT secid, date, close FROM kline WHERE close > 0 ORDER BY date ASC")
    series = defaultdict(list)
    all_dates = set()
    for secid, date, close in cur.fetchall():
        c = norm(secid)
        if not c:
            continue
        series[c].append((date, float(close)))
        all_dates.add(date)
    return series, sorted(all_dates)


def fwd_return(series_code, dates, asof, horizon):
    """asof 收盘 → asof 之后第 horizon 个交易日收盘的收益率(%)。数据不足返回 None。"""
    if asof not in dates:
        return None
    i = dates.index(asof)
    if i + horizon >= len(dates):
        return None
    d1, d2 = dates[i], dates[i + horizon]
    m = dict(series_code)
    c1, c2 = m.get(d1), m.get(d2)
    if not c1 or not c2:
        return None
    return (c2 / c1 - 1.0) * 100.0


def main():
    ap = argparse.ArgumentParser(description="选股归因（实盘推送 + 日K 前向收益）")
    ap.add_argument("--days", type=int, default=5, help="最近 N 个 asof 交易日")
    ap.add_argument("--top", type=int, default=15, help="涨幅榜取前 N")
    ap.add_argument("--json", default=OUT_JSON)
    args = ap.parse_args()

    if not os.path.exists(DB):
        print("找不到数据库:", DB)
        return 2

    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    picks_by_day, days_sorted = load_picks(cur, args.days)
    if not picks_by_day:
        print("push_record 里没有可解析的选股记录")
        return 1
    series, dates = load_kline(cur)
    print("交易日历: %d 天 (%s → %s)" % (len(dates), dates[0], dates[-1]))
    print("asof 区间: %s → %s（共 %d 个）" % (days_sorted[0], days_sorted[-1], len(days_sorted)))

    # ── ① 选到的股票：前向收益 ──
    rows = []
    for asof in days_sorted:
        for code, meta in picks_by_day[asof].items():
            s = series.get(code)
            if not s:
                rows.append({"asof": asof, "code": code, "name": meta["name"],
                             "rounds": meta["rounds"], "r1": None, "r3": None, "r5": None})
                continue
            rows.append({
                "asof": asof, "code": code, "name": meta["name"], "rounds": meta["rounds"],
                "r1": fwd_return(s, dates, asof, 1),
                "r3": fwd_return(s, dates, asof, 3),
                "r5": fwd_return(s, dates, asof, 5),
            })

    def stats(key):
        v = [r[key] for r in rows if r.get(key) is not None]
        if not v:
            return None
        win = sum(1 for x in v if x > 0) / len(v) * 100.0
        return {"n": len(v), "avg": sum(v) / len(v), "win": win,
                "best": max(v), "worst": min(v)}

    print("\n" + "=" * 74)
    print("① 选到的股票 · 前向收益（口径B：asof 收盘买入，持有 N 日收盘卖出）")
    print("=" * 74)
    print("%-6s %6s %8s %8s %8s %8s %8s" % ("周期", "样本", "均值%", "胜率%", "最好%", "最差%", ""))
    for label, key in (("T+1", "r1"), ("T+3", "r3"), ("T+5", "r5")):
        st = stats(key)
        if st:
            print("%-6s %6d %8.2f %8.1f %8.2f %8.2f"
                  % (label, st["n"], st["avg"], st["win"], st["best"], st["worst"]))

    # 按 asof 分组（每日选了多少、平均表现）
    print("\n-- 逐日 --")
    per_day = defaultdict(list)
    for r in rows:
        per_day[r["asof"]].append(r)
    print("%-12s %6s %10s %10s" % ("asof", "只数", "T+1均值%", "T+5均值%"))
    for asof in days_sorted:
        grp = per_day[asof]
        v1 = [g["r1"] for g in grp if g["r1"] is not None]
        v5 = [g["r5"] for g in grp if g["r5"] is not None]
        print("%-12s %6d %10s %10s" % (
            asof, len(grp),
            ("%.2f" % (sum(v1) / len(v1))) if v1 else "  -",
            ("%.2f" % (sum(v5) / len(v5))) if v5 else "  -"))

    # ── ② 同期涨幅榜：哪些涨了却没选到 ──
    print("\n" + "=" * 74)
    # ② 用**已经实现**的窗口，而不是"未来 5 日"。
    #    原因：日K 只到最新交易日（今天 09-22 的数据还没入库），
    #    而 asof 最新也已经顶到数据末端 → 再往后取 5 日必然为空。
    #    改为「倒数第 6 个交易日 → 最后一个交易日」这一已经走完的 5 日窗口。
    base = dates[-6] if len(dates) >= 6 else dates[0]
    print("② 同期涨幅榜（已实现窗口 %s → %s）· 与选股名单对比" % (base, dates[-1]))
    print("=" * 74)
    gainers = []
    for code, s in series.items():
        r = fwd_return(s, dates, base, 5)
        if r is None:
            continue
        gainers.append((code, r))
    gainers.sort(key=lambda x: -x[1])

    picked_codes = set()
    for d in days_sorted:
        picked_codes.update(picks_by_day[d].keys())

    # 用 kline.name 补名称
    cur.execute("SELECT secid, name FROM kline WHERE name IS NOT NULL AND name <> '' GROUP BY secid")
    name_map = {}
    for secid, nm in cur.fetchall():
        name_map[norm(secid)] = nm

    top = gainers[:args.top]
    hit = [g for g in top if g[0] in picked_codes]
    print("涨幅榜前 %d 只中，被选到的有 %d 只（%.0f%%）" % (len(top), len(hit), len(hit) / max(1, len(top)) * 100))
    print("\n%-8s %-10s %9s %s" % ("代码", "名称", "区间涨幅%", "是否选到"))
    for code, r in top:
        print("%-8s %-10s %9.2f %s" % (code, (name_map.get(code) or "?")[:8], r,
                                       "✅ 选到" if code in picked_codes else "❌ 漏选"))

    # ── ②-2 板块分布对比：这是最可能的"系统性漏选"原因 ──
    print("\n-- 板块分布对比 --")
    cnt_pick, cnt_top = defaultdict(int), defaultdict(int)
    for d in days_sorted:
        for c in picks_by_day[d]:
            cnt_pick[board(c)] += 1
    for c, _ in top:
        cnt_top[board(c)] += 1
    all_boards = sorted(set(list(cnt_pick) + list(cnt_top)))
    print("%-16s %10s %10s" % ("板块", "选股占比", "涨幅榜占比"))
    tp, tt = max(1, sum(cnt_pick.values())), max(1, sum(cnt_top.values()))
    for b in all_boards:
        print("%-16s %9.0f%% %10.0f%%" % (b, cnt_pick[b] / tp * 100, cnt_top[b] / tt * 100))

    # ── ③ 漏选股的画像（供归因方向参考）──
    missed = [g for g in gainers[:60] if g[0] not in picked_codes]
    print("\n" + "=" * 74)
    print("③ 漏选股画像（涨幅榜前 60 中的漏选者，共 %d 只）" % len(missed))
    print("=" * 74)
    if missed:
        # 用起点日之前的 20 日涨跌幅判断"是不是已经涨过一波"
        prof = []
        for code, r5 in missed:
            s = dict(series[code])
            if base not in dates:
                continue
            i = dates.index(base)
            if i >= 20:
                pre = (s.get(dates[i], 0) / s.get(dates[i - 20], 0) - 1) * 100 if s.get(dates[i - 20]) else None
            else:
                pre = None
            prof.append((code, r5, pre))
        if prof:
            pre_vals = [p[2] for p in prof if p[2] is not None]
            if pre_vals:
                pre_vals_sorted = sorted(pre_vals)
                med = pre_vals_sorted[len(pre_vals_sorted) // 2]
                up = sum(1 for x in pre_vals if x > 0) / len(pre_vals) * 100
                print("起点日前 20 日涨跌幅：中位数 %+.1f%%，其中 %0.f%% 已上涨" % (med, up))
                # 结论必须由数据决定，不能写死（第一版这里写反了方向）
                if med <= -3:
                    print("→ 漏掉的多数是**前期下跌后反弹**的票（超跌反弹），而非已启动的强势股。")
                    print("  指向：闸门对「空头排列 / 下跌趋势 / 距60日高过远」惩罚偏重，")
                    print("  把「跌过一波再起」的票挡在门外 —— 恰是底部反转形态要抓的对象。")
                elif med >= 3 and up > 60:
                    print("→ 漏掉的多数是**已经启动**的强势股，指向「距60日高」或涨幅上限类闸门偏严。")
                else:
                    print("→ 分布不集中，漏选更可能来自板块覆盖 / 流动性 / 数据缺失，而非单一闸门。")

    # ── 落盘 ──
    out = {"days": days_sorted, "rows": rows,
           "stats": {k: stats(k) for k in ("r1", "r3", "r5")},
           "gainers_top": [{"code": c, "name": name_map.get(c, ""), "ret5": r,
                            "picked": c in picked_codes} for c, r in top],
           "missed_profile": prof if missed else []}
    try:
        os.makedirs(os.path.dirname(args.json), exist_ok=True)
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print("\n已落盘:", args.json)
    except Exception as e:
        print("落盘失败:", e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
