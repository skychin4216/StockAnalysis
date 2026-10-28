# -*- coding: utf-8 -*-
"""临时审计 2：把「按名字猜行业」换成 _market_snapshot.json 的真实行业，
再看 SECTOR_FILTER（行业近20日均涨 < -3% 整行业拒绝）到底是有益还是有害。

对比三组前向 5 日收益：
  · 真实行业口径 —— 被拒 / 放行
  · 名字猜桶口径 —— 被拒 / 放行（对照）
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import _kline_store as K            # noqa: E402
import _pool_filters as PF          # noqa: E402

LOOKBACK, FORWARD, N_DAYS = 20, 5, 120
THR = PF.SECTOR_THRESHOLD


def load_industry():
    p = os.path.join(ROOT, "data", "_market_snapshot.json")
    raw = json.load(open(p, encoding="utf-8"))
    return {c: (v.get("industry") or "") for c, v in raw.items()}


def main():
    cache = K.load_store()
    ind = load_industry()
    missing = [c for c in cache if not ind.get(c)]
    print("池 %d 只；真实行业覆盖 %d 只（缺 %d）" % (
        len(cache), len(cache) - len(missing), len(missing)))
    from collections import Counter
    cnt = Counter(ind.get(c) or "未知" for c in cache)
    print("  最大 6 行业: %s" % "、".join("%s=%d" % (k, v) for k, v in cnt.most_common(6)))
    print("  「未知」行业占比 %.1f%%" % (100.0 * cnt.get("未知", 0) / len(cache)))

    # 每只票 20 日涨幅（按自身日期序列），再按「日期×行业」求均值
    ret20 = {}       # code -> {date: ret}
    closes = {}
    alldates = set()
    for code, e in cache.items():
        snaps = e.get("snaps") or []
        if len(snaps) < LOOKBACK + 1:
            continue
        m = {}
        for i in range(LOOKBACK, len(snaps)):
            a, b = snaps[i - LOOKBACK].get("close"), snaps[i].get("close")
            if a and b:
                m[snaps[i]["date"]] = (b / a - 1) * 100
        if m:
            ret20[code] = m
            closes[code] = {s["date"]: i for i, s in enumerate(snaps)}
            alldates.update(m.keys())
    dates = sorted(alldates)
    win = dates[-N_DAYS:]

    # 行业 × 日期 均值
    acc = {}
    for code, m in ret20.items():
        sec = ind.get(code) or "未知"
        for d, r in m.items():
            a = acc.setdefault(sec, {})
            v = a.get(d)
            if v is None:
                a[d] = [r, 1]
            else:
                v[0] += r
                v[1] += 1
    sec_avg = {s: {d: v[0] / v[1] for d, v in m.items()} for s, m in acc.items()}

    PF._ensure_sector_table(cache, LOOKBACK)
    stats = {"real": ([], []), "name": ([], [])}
    for d in win:
        for code in cache:
            i = (closes.get(code) or {}).get(d)
            if i is None:
                continue
            snaps = cache[code]["snaps"]
            if i + FORWARD >= len(snaps):
                continue
            a, b = snaps[i].get("close"), snaps[i + FORWARD].get("close")
            if not a or not b:
                continue
            r = (b / a - 1) * 100
            sec = ind.get(code) or "未知"
            r20 = (sec_avg.get(sec) or {}).get(d)
            if r20 is not None:
                stats["real"][1 if r20 < THR else 0].append(r)
            nm = cache[code].get("name") or ""
            n20 = (PF._SECTOR_TABLE["data"].get(PF.sector_of(nm)) or {}).get(d) \
                if PF._SECTOR_TABLE else None
            if n20 is not None:
                stats["name"][1 if n20 < THR else 0].append(r)

    def show(tag, rej, ok):
        def s(t, xs):
            if not xs:
                return "  %-22s 无样本" % t
            w = 100.0 * sum(1 for x in xs if x > 0) / len(xs)
            return "  %-22s n=%-6d 均 %+6.2f%%  中位 %+6.2f%%  胜率 %.1f%%" % (
                t, len(xs), sum(xs) / len(xs), sorted(xs)[len(xs) // 2], w)
        print("\n【%s】阈值 行业20日均涨 < %.1f%% → 拒绝" % (tag, THR))
        print(s("被拒（丢掉）", rej))
        print(s("放行（保留）", ok))

    show("名字猜桶（现状）", stats["name"][1], stats["name"][0])
    show("真实行业（改法）", stats["real"][1], stats["real"][0])


if __name__ == "__main__":
    main()
