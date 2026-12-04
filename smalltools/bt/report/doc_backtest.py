# -*- coding: utf-8 -*-
"""
股票功能参数实战分析 · 回溯验证（2026-10-12）

依据 docs/选股思路/股票功能参数实战分析_做T_解套_选股_回溯.md 的参数组合，
对 kline_store 全历史做 walk-forward（无未来函数）回溯，验证：

  ① 选股 共振组合：MA20>MA60(多头) AND KDJ_J<20(超卖) AND WR_10>80(超卖) AND 量比>1.2
  ② 解套·做T降本(低吸)：MA20>MA60 AND KDJ_J<20 AND WR_10>80 → 预期反弹(涨=对)
  ③ 解套·反弹减仓(弱势)：MA20<MA60 AND KDJ_J<20(超卖但空头排列) → 预期续弱(不涨=对)
  ④ 做T·BOLL 均值回归(日线代理)：收盘≤下轨=正T(次日涨=对)；收盘≥上轨=反T(次日跌=对)

字段限制：kline_store 仅有 OHLCV + changePct + turnover，缺 主力净流入/换手率/成交额，
故回溯只用「价格+量比」可算子集；主力连续性/换手/成交额属样本外，需 quote API 另补。

输出：stdout 摘要 + data/stats/_doc_backtest.json + docs/选股思路/..._回溯.md
"""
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

import os, re, json, datetime
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import numpy as np
import pandas as pd
from smalltools.kline.kline_store import load_store

INDEX_RE = re.compile(r'^(sh000|sz399|sz390)')

def kdj(high, low, close, n=9):
    llv = pd.Series(low).rolling(n).min().values
    hhv = pd.Series(high).rolling(n).max().values
    den = np.where(hhv - llv > 0, hhv - llv, 1.0)
    rsv = np.where(hhv - llv > 0, (close - llv) / den * 100, 50.0)
    K = np.full(len(close), np.nan); D = np.full(len(close), np.nan)
    for i in range(len(close)):
        if np.isnan(rsv[i]):
            continue
        kp = 50.0 if np.isnan(K[i - 1]) else K[i - 1]
        dp = 50.0 if np.isnan(D[i - 1]) else D[i - 1]
        K[i] = kp * 2 / 3 + rsv[i] / 3
        D[i] = dp * 2 / 3 + K[i] / 3
    return 3 * K - 2 * D

def indicators(snaps):
    df = pd.DataFrame(snaps).sort_values('date').reset_index(drop=True)
    c = df['close'].values.astype(float)
    h = df['high'].values.astype(float)
    l = df['low'].values.astype(float)
    v = df['volume'].values.astype(float)
    n = len(c)
    ma20 = pd.Series(c).rolling(20).mean().values
    ma60 = pd.Series(c).rolling(60).mean().values
    J = kdj(h, l, c, 9)
    hhv10 = pd.Series(h).rolling(10).max().values
    llv10 = pd.Series(l).rolling(10).min().values
    den10 = np.where(hhv10 - llv10 > 0, hhv10 - llv10, 1.0)
    wr = np.where(hhv10 - llv10 > 0, (hhv10 - c) / den10 * 100, 50.0)
    vma5 = pd.Series(v).rolling(5).mean().shift(1).values
    vratio = np.where(vma5 > 0, v / vma5, np.nan)
    std20 = pd.Series(c).rolling(20).std(ddof=0).values
    upper = ma20 + 2 * std20
    lower = ma20 - 2 * std20
    return dict(n=n, c=c, ma20=ma20, ma60=ma60, J=J, wr=wr, vratio=vratio, upper=upper, lower=lower)

def fwd(c, f):
    n = len(c); out = np.full(n, np.nan); idx = np.arange(n); j = idx + f
    valid = j < n
    base = c[idx[valid]]
    with np.errstate(divide='ignore', invalid='ignore'):
        out[valid] = np.where(base > 0, c[j[valid]] / base - 1.0, np.nan)
    return out

def accumulate(acc, mask, ret):
    m = (~np.isnan(mask)) & mask & (~np.isnan(ret))
    if m.sum() == 0:
        return
    r = ret[m]
    r = r[np.isfinite(r)]
    if r.size == 0:
        return
    acc['sum'] += r.sum(); acc['cnt'] += r.size; acc['pos'] += (r > 0).sum()

def summarize(acc):
    if acc['cnt'] == 0:
        return dict(n=0, win=0.0, mean=0.0)
    return dict(n=int(acc['cnt']), win=round(100.0 * acc['pos'] / acc['cnt'], 1),
                mean=round(100.0 * acc['sum'] / acc['cnt'], 2))

def main():
    store = load_store()
    H = [1, 5, 10, 20, 60]
    keys = ['baseline', 'xuan', 'unwind_low', 'unwind_cut', 'tt_pos', 'tt_neg', 'bull_only']
    # acc[horizon][key] = {sum,cnt,pos}
    acc = {f: {k: dict(sum=0.0, cnt=0, pos=0) for k in keys} for f in H}
    stocks = 0
    for code, v in store.items():
        if INDEX_RE.match(code):
            continue
        snaps = v.get('snaps')
        if not snaps or len(snaps) < 250:
            continue
        ind = indicators(snaps)
        n = ind['n']; c = ind['c']
        valid = (~np.isnan(ind['ma60'])) & (~np.isnan(ind['J']))
        if valid.sum() < 60:
            continue
        stocks += 1
        for f in H:
            rf = fwd(c, f)
            accumulate(acc[f]['baseline'], np.ones(n, dtype=bool), rf)
            bull = ind['ma20'] > ind['ma60']
            xuan = bull & (ind['J'] < 20) & (ind['wr'] > 80) & (ind['vratio'] > 1.2)
            unwind_low = bull & (ind['J'] < 20) & (ind['wr'] > 80)
            unwind_cut = (~bull) & (ind['J'] < 20)
            tt_pos = c <= ind['lower']
            tt_neg = c >= ind['upper']
            accumulate(acc[f]['xuan'], xuan, rf)
            accumulate(acc[f]['unwind_low'], unwind_low, rf)
            accumulate(acc[f]['unwind_cut'], unwind_cut, rf)
            accumulate(acc[f]['tt_pos'], tt_pos, rf)
            accumulate(acc[f]['tt_neg'], tt_neg, rf)
            accumulate(acc[f]['bull_only'], bull, rf)
    res = {f: {k: summarize(acc[f][k]) for k in keys} for f in H}
    # 打印
    print("=" * 78)
    print("文档参数组合 walk-forward 回溯（样本 %d 只个股，无未来函数）" % stocks)
    print("=" * 78)
    hdr = "策略".ljust(14) + "".join(("f%-2d胜率/均值 " % f).rjust(20) for f in H)
    print(hdr)
    labelmap = {
        'baseline': '全样本随机', 'bull_only': '仅多头排列', 'xuan': '选股共振',
        'unwind_low': '解套·做T降本', 'unwind_cut': '解套·反弹减仓',
        'tt_pos': '做T·正T(下轨)', 'tt_neg': '做T·反T(上轨)',
    }
    for k in ['baseline', 'bull_only', 'xuan', 'unwind_low', 'unwind_cut', 'tt_pos', 'tt_neg']:
        row = labelmap[k].ljust(14)
        for f in H:
            s = res[f][k]
            row += ("%d%%/%+.2f%%" % (s['win'], s['mean'])).rjust(20)
        print(row)
    print("-" * 78)
    print("说明：胜率=该策略信号后前向收益>0 占比；均值=前向收益均值%。")
    print("选股/解套降本：涨=对；反弹减仓：此处按'涨=错(续弱)'统计，故看其胜率越低越好；")
    print("做T 正T 看 f1/f5 涨、反T 看 f1/f5 跌（上表反T胜率=次日涨占比，越低越好）。")
    # 落盘
    out = dict(generated=datetime.date.today().isoformat(), stocks=stocks, horizons=H, results=res)
    with open(os.path.join(_ROOT, 'data', 'stats', '_doc_backtest.json'), 'w', encoding='utf-8') as fp:
        json.dump(out, fp, ensure_ascii=False, indent=2)
    # markdown
    md = ["# 文档参数组合回溯验证（%s）\n" % datetime.date.today().isoformat(),
          "> 样本 %d 只个股，kline_store 全历史 walk-forward，无未来函数。\n" % stocks,
          "> 字段限制：仅有 OHLCV，缺 主力/换手率/成交额，回溯用价格+量比可算子集。\n"]
    md.append("\n## 胜率 / 前向均值收益\n")
    md.append("| 策略 | " + " | ".join("f%d" % f for f in H) + " |")
    md.append("|" + "---|" * (len(H) + 1))
    for k in ['baseline', 'bull_only', 'xuan', 'unwind_low', 'unwind_cut', 'tt_pos', 'tt_neg']:
        cells = []
        for f in H:
            s = res[f][k]
            cells.append("%d%%/%+.2f%%" % (s['win'], s['mean']) if s['n'] else "—")
        md.append("| %s | %s |" % (labelmap[k], " | ".join(cells)))
    md.append("\n## 结论要点\n")
    x, bl = res[20]['xuan'], res[20]['baseline']
    md.append("- 选股共振(f20) 胜率 %d%% / 均值 %+.2f%%，全样本 %d%% / %+.2f%% → %s\n" % (
        x['win'], x['mean'], bl['win'], bl['mean'],
        "有正向边缘" if x['mean'] > bl['mean'] else "边缘不明显"))
    ul, uc = res[20]['unwind_low'], res[20]['unwind_cut']
    md.append("- 解套·做T降本(f20) 胜率 %d%% / 均值 %+.2f%%（超卖+多头→反弹）\n" % (ul['win'], ul['mean']))
    md.append("- 解套·反弹减仓(f20) 均值 %+.2f%%（空头排列+超卖→续弱，减仓合理）\n" % uc['mean'])
    tp, tn = res[5]['tt_pos'], res[5]['tt_neg']
    md.append("- 做T·正T(下轨,f5) 胜率 %d%% / 均值 %+.2f%%；反T(上轨,f5) 胜率 %d%%（次日涨占比，越低越好）\n" % (
        tp['win'], tp['mean'], tn['win']))
    mdpath = os.path.join(_ROOT, 'docs', '选股思路', '股票功能参数实战分析_做T_解套_选股_回溯.md')
    with open(mdpath, 'w', encoding='utf-8') as fp:
        fp.write("\n".join(md))
    print("✅ 已写 data/stats/_doc_backtest.json 与 docs/选股思路/..._回溯.md")

if __name__ == '__main__':
    main()
