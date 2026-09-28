# -*- coding: utf-8 -*-
"""逐笔 trades JSON 分析：找高胜率可行子集（90% 拟合输入）"""
import json
import sys
from collections import defaultdict


def stats(rs):
    if not rs:
        return 0, 0.0, 0.0
    w = sum(1 for r in rs if r > 0)
    return len(rs), w * 100.0 / len(rs), sum(rs) / len(rs)


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "wf_R2_2526.json"
    min_n = int(sys.argv[2]) if len(sys.argv) > 2 else 30
    d = json.load(open(path, encoding="utf-8"))
    trs = []
    for eng, periods in d["trades"].items():
        for per, lst in periods.items():
            for t in lst:
                t = dict(t)
                t["engine"] = eng
                t["period"] = per
                trs.append(t)
    print("trades=%d" % len(trs))
    groups = defaultdict(list)
    for t in trs:
        if t.get("ret") is None:
            continue
        groups[(t["engine"], t["period"], t.get("state"))].append(t["ret"])
    print("\n=== 按 engine x period x state（n>=%d，按胜率降序）===" % min_n)
    rows = []
    for (eng, per, st), rs in groups.items():
        n, wr, avg = stats(rs)
        if n >= min_n:
            rows.append((wr, eng, per, st, n, avg))
    for wr, eng, per, st, n, avg in sorted(rows, reverse=True):
        print("  %-5s %-12s %-11s n=%4d 胜率%5.1f%% 均%+6.2f%%" % (eng, per, st, n, wr, avg))
    print("\n=== 引擎 x 周期 汇总 ===")
    for eng in ["xml", "small"]:
        for per in ["ultra_short", "short", "mid", "long"]:
            rs = [t["ret"] for t in trs if t["engine"] == eng and t["period"] == per]
            n, wr, avg = stats(rs)
            print("  %-5s %-12s n=%4d 胜率%5.1f%% 均%+6.2f%%" % (eng, per, n, wr, avg))
    # 高胜率原因分布（哪种 reason 卖出的单子胜率最高）
    print("\n=== XML 长线卖出原因胜率（找到高胜率纪律子集）===")
    rows = []
    for r in ["止盈", "止损", "持有到期", "大盘转弱卖出", "跌破8日线", "隔日卖"]:
        rs = [t["ret"] for t in trs if t["engine"] == "xml" and t["period"] == "long" and t.get("reason") == r]
        n, wr, avg = stats(rs)
        if n >= 5:
            rows.append((wr, r, n, avg))
    for wr, r, n, avg in sorted(rows, reverse=True):
        print("  %-8s n=%4d 胜率%5.1f%% 均%+6.2f%%" % (r, n, wr, avg))


if __name__ == "__main__":
    main()
