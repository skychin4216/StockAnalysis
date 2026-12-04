# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import sys, json, time
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from bt.regime.full_cycle_backtest import load_cache, stats, simulate_trade, sell_rule_for
from backtest import backtest_guangmo as bg 
from bt.forward.walk_forward import collect_signals_window, select_params_for

t0 = time.time()
cache = load_cache()
all_dates = sorted({s['date'] for e in cache.values() for s in e.get('snaps', [])})
date_to_idx = {d: i for i, d in enumerate(all_dates)}
# 拟合窗口：对齐 walk-forward 的近三年区间（2023-08-15 ~ 最新），覆盖
# 2023 筑底/2024 政策牛/2025-2026 震荡多 regime，使 大盘(牛/熊)收敛倍率真正分化。
# 单月/半年窗口 regime 单一（多为 OSCILLATION），倍率维度会「惰性」不分化。
WF_START = "2023-08-15"
w_end = all_dates[-1]
w_start = next((d for d in all_dates if d >= WF_START), all_dates[0])
codes = list(cache.keys())
subset = {c: cache[c] for c in codes[::20]}  # 每20只取1，控运行时间（窗口已拉长，需更小子集）
print(f"cache={len(cache)} subset={len(subset)} window={w_start}..{w_end} ({time.time()-t0:.0f}s)", flush=True)

RULES_KEY = {'': '短线', '短线': '短线', '中线': '中线', '长线': '长线'}
PERIODS = ['', '短线', '中线', '长线']
json_params = json.load(open('app/src/main/assets/backtest_params.json', encoding='utf-8'))

# 拟合目标：牛市/熊市收敛倍率 + 热门板块松弛（含 大盘 + 热门板块 两个维度）
bull = [1.0, 1.5]
bear = [0.7, 1.0]
hot = [0.0, 1.0]
report = {}
for period in PERIODS:
    base = select_params_for(period)        # 当前线上部署值（JSON 合并后），作为对照基线
    cands = [('default', {})]
    for b in bull:
        for be in bear:
            for h in hot:
                cands.append((f'b{b}_e{be}_h{h}',
                              {'bullishConvergenceMul': b, 'bearishConvergenceMul': be,
                               'hotSectorRelax': h, 'hotSectorThreshold': 5.0}))
    results = []
    for name, over in cands:
        s = [0, 0, 0, 0, 0, 0]
        try:
            merged = dict(base); merged.update(over)
            sigs, _ = collect_signals_window(subset, all_dates, date_to_idx, period,
                                             w_start, w_end, verbose=False, params_override=merged)
            if not sigs:
                results.append((name, 0, 0.0, 0.0, 0)); continue
            key = RULES_KEY[period]
            rets = []
            for sig in sigs:
                r = sell_rule_for(key, sig[4])
                t = simulate_trade(cache, all_dates, tuple(sig), r)
                if t is not None:
                    rets.append(t['ret'])
            s = stats(rets) if rets else [0, 0, 0, 0, 0, 0]
        except Exception as e:
            print(f"  ERR {name}: {e}", flush=True)
        results.append((name, s[0], s[1], s[3], len(rets)))
        print(f"  [{period}] {name}: n={s[0]} avg={s[1]:.3f} win={s[2]:.2f} net={s[3]:.2f}", flush=True)
    # tuple=(name, n, avg, net, len)；目标：平均收益 avg 最大化
    best = max(results, key=lambda r: r[2])
    default_res = next(r for r in results if r[0] == 'default')
    report[period] = {'best': best, 'default': default_res}
    print(f"[{period}] BEST={best[0]} avg={best[2]:.3f} vs default avg={default_res[2]:.3f}", flush=True)
    # 写入闸门：必须是非默认、样本够、且较基线有正向增益（防短窗噪声过拟合）
    if best[0] != 'default' and best[1] >= 8 and (best[2] - default_res[2]) >= 0.2:
        bv = float(best[0].split('_')[0][1:]); ev = float(best[0].split('_')[1][1:]); hv = float(best[0].split('_')[2][1:])
        sp = json_params['select_params'][period]
        sp['bullishConvergenceMul'] = bv; sp['bearishConvergenceMul'] = ev
        sp['hotSectorRelax'] = hv; sp['hotSectorThreshold'] = 5.0
        print(f"  -> WRITTEN fitted select_params for {period} (avg {default_res[2]:.3f}->{best[2]:.3f})", flush=True)

json.dump(report, open('data/picks/_fit_select_v2.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=2, default=str)
json.dump(json_params, open('app/src/main/assets/backtest_params.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
print("DONE", flush=True)
