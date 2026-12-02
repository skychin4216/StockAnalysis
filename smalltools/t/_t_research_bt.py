import os, sys
from collections import defaultdict

# 2026-12-02：搬到 t/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT

import _kline_store as ks
from _t_range import amp_regime
import _t_range as tr


def regime_label(snaps):
    try:
        d = amp_regime(snaps)
    except Exception:
        return "常态·中位"
    if isinstance(d, dict):
        if d.get("label"):
            return d["label"]
        return "%s·%s" % (d.get("grp") or "常态", d.get("zone") or "中位")
    return str(d)


def part1_factor(store):
    """任务1：振幅体制作为选股因子，对选股正确率(未来收益)是否有提升。
    横截面快照：每只票用截至(今日-21日)的 ~260日历史算当前 regime，看未来 T+5/T+20 收益。"""
    print("===== 任务1: 振幅体制 作为选股因子 (当前regime -> 未来收益) =====")
    g = defaultdict(list)  # label -> [(r5, r20)]
    skipped = 0
    for code, entry in store.items():
        snaps = entry.get("snaps") if isinstance(entry, dict) else None
        if not snaps or len(snaps) < 300:
            skipped += 1
            continue
        t0 = len(snaps) - 21  # 最近一个完整窗口起点
        if t0 < 260:
            skipped += 1
            continue
        hist = snaps[:t0]
        lab = regime_label(hist)
        try:
            c0 = float(snaps[t0]["close"])
            c5 = float(snaps[t0 + 5]["close"]) if t0 + 5 < len(snaps) else None
            c20 = float(snaps[t0 + 20]["close"]) if t0 + 20 < len(snaps) else None
        except Exception:
            skipped += 1
            continue
        if c0 <= 0:
            continue
        r5 = (c5 / c0 - 1) * 100 if c5 else None
        r20 = (c20 / c0 - 1) * 100 if c20 else None
        g[lab].append((r5, r20))
    all5 = [x[0] for v in g.values() for x in v if x[0] is not None]
    all20 = [x[1] for v in g.values() for x in v if x[1] is not None]
    b5 = sum(all5) / len(all5) if all5 else 0
    b20 = sum(all20) / len(all20) if all20 else 0
    w5 = sum(1 for x in all5 if x > 0) / len(all5) if all5 else 0
    w20 = sum(1 for x in all20 if x > 0) / len(all20) if all20 else 0
    print("有效样本票: %d (跳过 %d)" % (sum(len(v) for v in g.values()), skipped))
    print("全样本基线: T+5 均值 %+.2f%% 胜率 %.1f%% | T+20 均值 %+.2f%% 胜率 %.1f%%" % (b5, w5 * 100, b20, w20 * 100))
    print("--- 各 regime 分组 (按 T+20 均值降序) ---")
    for lab, lst in sorted(g.items(), key=lambda kv: -(sum(x[1] for x in kv[1] if x[1] is not None) / max(1, sum(1 for x in kv[1] if x[1] is not None)))):
        rs5 = [x[0] for x in lst if x[0] is not None]
        rs20 = [x[1] for x in lst if x[1] is not None]
        m5 = sum(rs5) / len(rs5) if rs5 else 0
        m20 = sum(rs20) / len(rs20) if rs20 else 0
        w20b = sum(1 for x in rs20 if x > 0) / len(rs20) if rs20 else 0
        print("%-16s n=%4d  T+5 %+.2f%% | T+20 %+.2f%% 胜%.1f%%" % (lab, len(lst), m5, m20, w20b * 100))


def part2_intraday(store, codes):
    """任务2：T-1静态区间挂单 vs 盘中实时确认触发(触及低吸档+收盘收回支撑才成交)。"""
    print("")
    print("===== 任务2: T-1静态区间 vs 盘中实时确认触发 =====")
    Gst = Gsp = Gsw = Gdc = Gdd = Gdp = Gds = 0
    for code in codes:
        entry = store.get(code)
        snaps = entry.get("snaps") if isinstance(entry, dict) else None
        if not snaps or len(snaps) < 60:
            print(code, "数据不足")
            continue
        st = sp = sw = dc = dd = dp = ds = 0
        for t in range(20, len(snaps) - 1):
            hist = snaps[:t]
            nxt = snaps[t]
            r = tr.predict_range(hist, lookback=20)
            if not r:
                continue
            ti = tr.tiers(r)
            btiers = ti.get("buy_tiers") or []
            stiers = ti.get("sell_tiers") or []
            if not btiers or not stiers:
                continue
            B = btiers[-1]   # 低吸档上沿
            S = stiers[0]    # 高抛档下沿
            try:
                o = float(nxt["open"]); lo = float(nxt["low"]); c = float(nxt["close"])
            except Exception:
                continue
            if lo <= 0 or c <= 0 or o <= 0:
                continue
            # 静态：低吸档触及即成交(开盘挂单)，盈亏=收盘-买价
            if lo <= B:
                st += 1
                sp += (c - B)
                if c > B:
                    sw += 1
            # 动态：跳空高开(开盘>高抛档)放弃；盘中触及低吸档且收盘收回支撑→确认成交
            if o <= S and lo <= B:
                dc += 1
                if c > B:
                    dd += 1
                    dp += (c - B)
                else:
                    ds += 1  # 假突破，动态避开
        print("%-9s 静态触发%d 均盈亏%+.3f 胜%.1f%% | 动态候选%d 成交%d 均盈亏%+.3f 避开假突破%d"
              % (code, st, sp / max(1, st), 100 * sw / max(1, st), dc, dd, dp / max(1, dd), ds))
        Gst += st; Gsp += sp; Gsw += sw; Gdc += dc; Gdd += dd; Gdp += dp; Gds += ds
    print("=== 汇总 ===")
    print("静态(T-1挂单): 触发 %d 笔, 均盈亏 %+.3f, 胜率 %.1f%%" % (Gst, Gsp / max(1, Gst), 100 * Gsw / max(1, Gst)))
    print("盘中动态(触及+收盘收回确认): 候选 %d, 成交 %d, 均盈亏 %+.3f, 避开假突破 %d"
          % (Gdc, Gdd, Gdp / max(1, Gdd), Gds))


if __name__ == "__main__":
    store = ks.load_store()
    part1_factor(store)
    codes = ["sh600141", "sh600188", "sh601001", "sh601118", "sz000998"]
    part2_intraday(store, codes)
