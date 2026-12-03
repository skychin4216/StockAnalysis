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
    """regime × 大盘环境 交叉验证：看「扩张启动·低位」等强因子是否只在特定市况有效，
    从而回答『加大盘环境(牛熊震荡)会不会让选股更准确』。"""
    store = ks.load_store()
    # 大盘环境分桶：用上证/沪深300/深成指 t..t+20 收益 分 牛(>5%)/震/熊(<-5%)
    idx_env = {}
    for idx_code in ("sh000001", "sh000300", "sz399001"):
        sh = store.get(idx_code, {})
        sh = sh.get("snaps") if isinstance(sh, dict) else sh
        if sh and len(sh) > 21:
            sc = {b.get("date"): float(b.get("close")) for b in sh if b.get("close")}
            for i in range(len(sh) - 21):
                d0 = sh[i].get("date"); d20 = sh[i + 20].get("date")
                c0 = sc.get(d0); c20 = sc.get(d20)
                if c0 and c20 and c0 > 0:
                    r = (c20 / c0 - 1) * 100
                    idx_env[d0] = "牛" if r > 5 else ("熊" if r < -5 else "震")
            if idx_env:
                print("大盘基准:", idx_code, " 分桶点数:", len(idx_env))
                break
    if not idx_env:
        print("未找到指数数据，跳过市况分桶")
        return
    g = defaultdict(lambda: defaultdict(list))  # regime -> env -> [r20]
    step = 120
    for code, entry in store.items():
        snaps = entry.get("snaps") if isinstance(entry, dict) else None
        if not snaps or len(snaps) < 320:
            continue
        for t in range(260, len(snaps) - 21, step):
            hist = snaps[:t]
            lab = regime_label(hist)
            dt = snaps[t].get("date")
            env = idx_env.get(dt, "震")
            try:
                c0 = float(snaps[t]["close"])
                c20 = float(snaps[t + 20]["close"]) if t + 20 < len(snaps) else None
            except Exception:
                continue
            if c0 <= 0:
                continue
            r20 = (c20 / c0 - 1) * 100 if c20 else None
            if r20 is not None:
                g[lab][env].append(r20)
    print("\n=== regime × 大盘环境 (T+20 均值%) ===")
    for lab in sorted(g.keys()):
        line = "%-14s" % lab
        for env in ("牛", "震", "熊"):
            rs = g[lab].get(env, [])
            m = sum(rs) / len(rs) if rs else float("nan")
            line += "  %s n=%4d %+7.2f%%" % (env, len(rs), m)
        print(line)


if __name__ == "__main__":
    main()
