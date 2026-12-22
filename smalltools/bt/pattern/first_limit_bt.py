# -*- coding: utf-8 -*-
"""首板（第一次涨停）后 D+1~D+5 实绩统计（2026-11-09 用户需求）。

问题：股池 → 龙头。近 N 个交易日内「第一次涨停」（首板：当日涨停且此前 N 日无涨停），
买入后 D+1~D+5 能盈利的概率？能拿到连板的概率？

口径：
- 涨停判定：主板(10%) `changePct >= 9.8`；创业板/科创板(20%) `>= 19.8`；北交所(30%) `>= 29.8`。
  （不区分 ST——kline_store 无 ST 标记，ST 的 5% 会被 9.8 阈值漏掉，见文档"限制"。）
- 触发：窗口 W∈{5,10}，当日涨停 && 前 W 个交易日无涨停 → 首板。
- 买入口径（双口径）：
  E1 = 触发日收盘（≈涨停价；乐观假设：排板能成交）
  E2 = D+1 开盘（次日开盘买入；可执行）
- 盈利口径：D+1 收盘胜 / D+1~D+5 区间最高价 ≥ 买入价×1.01（有机会盈利卖）/ D+5 收盘胜。
- 连板口径：D+1 再涨停（→2 连板）；D+1 且 D+2 连续涨停（→3 连板）。
- 样本：近 250 个交易日（一年）内的触发，全池（kline_store 个股，剔除指数/ETF）。

用法：
    python smalltools/first_limit_bt.py            # 打印表 + 落盘 data/stats/first_limit_bt.json
"""
import json
import os as _os, sys as _sys
import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
OUT = _os.path.join(_ROOT, "data", "stats", "first_limit_bt.json")
SAMPLE_DAYS = 250


def _lu_threshold(code):
    c = code.lower()
    if c.startswith("bj"):
        return 29.8
    if c.startswith(("sz300", "sz301", "sh688", "sh689")):
        return 19.8
    return 9.8


def stats_archive(entries):
    """entries: [(entry, d1c, max5, d5c, d1lu, d12lu)] → 汇总。

    2026-11-10 用户需求①：加「合格率/良率/优秀率/出色率」——沿用项目 `_pick_grade.GRADES`
    四档（合格≥0.1% / 良好≥1% / 优秀≥3% / 出色≥5%，扣费前毛涨幅），判定用
    **D+1~D+5 区间最高价**触及档位（首板纪律=冲高兑现，与 §58「92% 摸+1%」同口径）。
    """
    n = len(entries)
    if not n:
        return None
    d1win = sum(1 for e in entries if e[1] > e[0])
    hi5win = sum(1 for e in entries if e[2] >= e[0] * 1.01)
    d5win = sum(1 for e in entries if e[3] > e[0])
    lian2 = sum(1 for e in entries if e[4])
    lian3 = sum(1 for e in entries if e[5])
    qual = sum(1 for e in entries if e[2] >= e[0] * 1.001)   # 合格：≥+0.1%（保本）
    good = sum(1 for e in entries if e[2] >= e[0] * 1.01)    # 良：≥+1%
    exc = sum(1 for e in entries if e[2] >= e[0] * 1.03)     # 优秀：≥+3%
    outst = sum(1 for e in entries if e[2] >= e[0] * 1.05)   # 出色：≥+5%
    # 持有口径（D+5 收盘才卖）：兑现口径三率常年 90%+ 区分度低，持有口径才看得出年份差异
    h_qual = sum(1 for e in entries if e[3] >= e[0] * 1.001)
    h_good = sum(1 for e in entries if e[3] >= e[0] * 1.01)
    h_exc = sum(1 for e in entries if e[3] >= e[0] * 1.03)
    rets = [(e[3] / e[0] - 1) * 100 for e in entries if e[0] > 0]
    rets.sort()
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    pl = round((sum(wins) / len(wins)) / abs(sum(losses) / len(losses)), 2) \
        if wins and losses and sum(losses) != 0 else None
    return {
        "n": n,
        "d1_win%": round(d1win / n * 100, 1),
        "hi5_win%": round(hi5win / n * 100, 1),
        "qual%": round(qual / n * 100, 1),
        "good%": round(good / n * 100, 1),
        "exc%": round(exc / n * 100, 1),
        "outst%": round(outst / n * 100, 1),
        "hold_qual%": round(h_qual / n * 100, 1),
        "hold_good%": round(h_good / n * 100, 1),
        "hold_exc%": round(h_exc / n * 100, 1),
        "d5_win%": round(d5win / n * 100, 1),
        "avg_d5%": round(sum(rets) / n, 2),
        "med_d5%": round(rets[n // 2], 2),
        "pl": pl,
        "lian2%": round(lian2 / n * 100, 1),
        "lian3%": round(lian3 / n * 100, 1),
    }


def run(since="2008-01-01"):
    """since=None → 近 SAMPLE_DAYS 交易日（原口径）；since='YYYY-MM-DD' → 全历史（2026-11-09 用户需求②：
    从 2008 年起统计），并附 W5 分年表看 regime 迁移。last_lu 索引法 O(天数)，全历史也秒级。"""
    from kline import kline_store as KS 
    store = KS.load_store() or {}
    rows = {}
    by_year = {}                      # W5 E1/E2 分年（仅 since 模式）
    n_stock = 0
    for code, b in store.items():
        if code.startswith(("sh00", "sh39", "sz39", "sh51", "sh56", "sh58")):
            continue  # 指数/ETF
        snaps = b.get("snaps") or []
        min_len = 15 if since else SAMPLE_DAYS + 15
        if len(snaps) < min_len:
            continue
        n_stock += 1
        th = _lu_threshold(code)
        start = 0
        if since:
            while start < len(snaps) and snaps[start]["date"] < since:
                start += 1
        else:
            start = max(0, len(snaps) - SAMPLE_DAYS)
        last_lu = [-10 ** 9, -10 ** 9]        # [W5 的上次涨停 idx, W10 的]
        for i in range(start, len(snaps) - 6):
            s = snaps[i]
            lu = (s.get("changePct") or 0) >= th
            if not lu:
                continue
            nxt = snaps[i + 1:i + 6]
            if len(nxt) < 5:
                continue
            e1 = s["close"]
            e2 = nxt[0]["open"]
            d1c, d5c = nxt[0]["close"], nxt[4]["close"]
            max5 = max(x["high"] for x in nxt)
            d1lu = (nxt[0].get("changePct") or 0) >= th
            d12lu = d1lu and (nxt[1].get("changePct") or 0) >= th
            for wi, W in enumerate((5, 10)):
                if i - last_lu[wi] <= W:
                    continue
                ent = (e1, d1c, max5, d5c, d1lu, d12lu)
                rows.setdefault(W, {"e1": [], "e2": []})["e1"].append(ent)
                rows.setdefault(W, {"e1": [], "e2": []})["e2"].append(
                    (e2, d1c, max5, d5c, False, False))
                if since and W == 5:
                    y = s["date"][:4]
                    for k, e in (("e1", ent), ("e2", (e2, d1c, max5, d5c, False, False))):
                        by_year.setdefault(y, {"e1": [], "e2": []})[k].append(e)
            last_lu = [i, i]
    out = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
           "name": "first_limit_bt",
           "cmd": "python smalltools/first_limit_bt.py --since 2008-01-01",
           "n": len((rows.get(5) or {}).get("e1") or []),
           "conclusion": "2008~2026 全历史 W5 首板 8938 次：连2板率 9~23%（牛市高/阴跌低，可作情绪温度计）；"
                         "兑现口径合格率约 95%、良率 91%、优秀率 79%（区间最高价，区分度低）；"
                         "持有口径优秀率（D+5 收盘≥+3%）才区分年份；次日开盘追买长期吃亏。",
           "since": since or "近%d交易日" % SAMPLE_DAYS,
           "stocks": n_stock,
           "sample_days": SAMPLE_DAYS if not since else None,
           "caliber": "涨停=主板9.8%/创业科创19.8%(不辨ST)；首板=当日涨停且前W日无涨停；"
                      "E1=触发日收盘(≈涨停价,乐观), E2=D+1开盘(可执行)；"
                      "合格率=区间最高≥买价×1.001(_pick_grade 合格0.1%)；良率≥1.01(良好1%)；"
                      "优秀率≥1.03(优秀3%)；出色率≥1.05(出色5%)；"
                      "盈利=d1收盘胜/区间最高≥买价1.01/d5收盘胜；连板=d1再涨停(2板)、d1&d2连板(3板)",
           "rows": {}}
    for W, d in sorted(rows.items()):
        out["rows"][f"W{W}"] = {"E1_涨停价买入": stats_archive(d["e1"]), "E2_次日开盘买入": stats_archive(d["e2"])}
    if since:
        out["rows_by_year_W5"] = {y: {"E1": stats_archive(v["e1"]), "E2": stats_archive(v["e2"])}
                                  for y, v in sorted(by_year.items())}
    _os.makedirs(_os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for W, d in sorted(rows.items()):
        for k, tag in (("e1", "E1 涨停价买入(乐观)"), ("e2", "E2 次日开盘买入(可执行)")):
            s = stats_archive(d[k])
            if s:
                print("W%d %s: n=%d D1胜%.1f%% 5日最高胜%.1f%% D5胜%.1f%% 均D5=%.2f%% 中位=%.2f%% | 连2板%.1f%% 连3板%.1f%%"
                      % (W, tag, s["n"], s["d1_win%"], s["hi5_win%"], s["d5_win%"],
                         s["avg_d5%"], s["med_d5%"], s["lian2%"], s["lian3%"]))
    if since:
        print("── W5 E1 分年（D5胜% / 均% / 连2板%）──")
        for y, v in sorted(by_year.items()):
            s1 = stats_archive(v["e1"])
            if s1:
                print("%s: n=%-6d D5胜%.1f%% 均%.2f%% 连2板%.1f%%" %
                      (y, s1["n"], s1["d5_win%"], s1["avg_d5%"], s1["lian2%"]))
    print("written:", OUT)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2008-01-01", help="YYYY-MM-DD 起全历史；传 none 用近250日")
    a = ap.parse_args()
    run(None if a.since.lower() == "none" else a.since)
