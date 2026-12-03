import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from collections import defaultdict
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kline import kline_store as ks 
from t.t_range import amp_regime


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


def main():
    """walk-forward 多时点验证：每只票取多个历史时点 t（每~半年一个），
    用截至 t 的 ~260日历史算 regime（不含未来），看 t 之后 T+5/T+20 收益。
    跨 t 覆盖 2008~2026 牛熊震荡，可检验分组增益是否稳定。"""
    store = ks.load_store()
    g = defaultdict(list)      # label -> [(r5, r20)]
    yr_of = defaultdict(set)    # label -> 覆盖年份集合
    step = 120                 # 约半年一个采样点
    for code, entry in store.items():
        snaps = entry.get("snaps") if isinstance(entry, dict) else None
        if not snaps or len(snaps) < 320:
            continue
        for t in range(260, len(snaps) - 21, step):
            hist = snaps[:t]
            lab = regime_label(hist)
            try:
                c0 = float(snaps[t]["close"])
                c5 = float(snaps[t + 5]["close"]) if t + 5 < len(snaps) else None
                c20 = float(snaps[t + 20]["close"]) if t + 20 < len(snaps) else None
                yr = str(snaps[t].get("date", ""))[:4]
            except Exception:
                continue
            if c0 <= 0:
                continue
            r5 = (c5 / c0 - 1) * 100 if c5 else None
            r20 = (c20 / c0 - 1) * 100 if c20 else None
            g[lab].append((r5, r20))
            if yr.isdigit():
                yr_of[lab].add(yr)
    all5 = [x[0] for v in g.values() for x in v if x[0] is not None]
    all20 = [x[1] for v in g.values() for x in v if x[1] is not None]
    b5 = sum(all5) / len(all5) if all5 else 0
    b20 = sum(all20) / len(all20) if all20 else 0
    print("===== 振幅体制 选股因子 walk-forward 多时点验证 =====")
    print("采样窗口总数:", sum(len(v) for v in g.values()), " | 覆盖市况: 2008~2026 牛熊震荡")
    print("全样本基线(所有采样点均值): T+5 %+.2f%% | T+20 %+.2f%%" % (b5, b20))
    print("--- 各 regime 组 (按 T+20 均值降序, 年份数=跨市况广度) ---")
    for lab, lst in sorted(g.items(), key=lambda kv: -(sum(x[1] for x in kv[1] if x[1] is not None) / max(1, sum(1 for x in kv[1] if x[1] is not None)))):
        rs5 = [x[0] for x in lst if x[0] is not None]
        rs20 = [x[1] for x in lst if x[1] is not None]
        m5 = sum(rs5) / len(rs5) if rs5 else 0
        m20 = sum(rs20) / len(rs20) if rs20 else 0
        print("%-16s n=%4d  T+5 %+.2f%% | T+20 %+.2f%%  跨%d年" % (lab, len(lst), m5, m20, len(yr_of[lab])))


if __name__ == "__main__":
    main()
