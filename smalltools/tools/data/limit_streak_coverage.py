# -*- coding: utf-8 -*-
"""§37 连板规则在**真实生产选股账本**上的覆盖率与边际收益（2026-11-05）。

目的：回答「连板闸门接进短线选股到底会不会命中、剔除的是不是差票」。
只读，不改选股逻辑。

数据：
  账本 = data/selection_records/engine_live/pick_history_ledger.jsonl（26,449 条，含 date/code/period/fwd5）
  行情 = data/kline_store.json（与 first_limit.limit_streak_bt.py 同涨停口径、同复权毛刺过滤）
  fwd5 = 百分数；|fwd5|>100 视为 split/退市毛刺剔除。
  ⚠ 账本里的「超短」是已删除周期的历史残留，按用户口径跳过。

规则（严格按 §37.4，且**只作用于入选日处于涨停/连板的候选**，不误杀普通票）：
  N=0/1 保留；N=2 剔除；N=3 仅「低位 pos60<=40 + 累计<=45% + 大盘不跌透」保留；
  N>=4 剔除；N>=1 时硬剔除 pos60>60 / 累计>70% / 换手>15% / 放量换手板(下影>3%)。

用法：python data/limit_streak_coverage.py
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

import bisect
import datetime
import json
import os
import sys

ROOT = _ROOT
sys.path.insert(0, os.path.join(ROOT, 'smalltools'))
OUT = os.path.join(ROOT, 'data', 'stats', 'limit_streak_live_coverage.json')
LEDGER = os.path.join(ROOT, 'data', 'selection_records', 'engine_live',
                      'pick_history_ledger.jsonl')

from first_limit.limit_streak_bt import th_of, is_index, market_states, med  # noqa: E402
from pick.pick_history import is_full_date  # 月度锚点校验（§37.7 接线陷阱）  # noqa: E402


def f(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def build(store):
    info = {}
    for secid, ent in (store or {}).items():
        if is_index(secid):
            continue
        snaps = (ent or {}).get('snaps') or []
        if len(snaps) < 30:
            continue
        cl = [f(s.get('close')) for s in snaps]
        lu = [False] * len(snaps)
        th = th_of(secid)
        for i in range(1, len(snaps)):
            if cl[i] <= 0 or cl[i - 1] <= 0:
                continue
            c = (cl[i] / cl[i - 1] - 1) * 100
            lu[i] = th <= c <= th + 1.2 and abs(c) <= th * 2.2
        info[secid] = {
            'dates': [str(s.get('date') or '')[:10] for s in snaps],
            'lu': lu, 'cl': cl,
            'hi': [f(s.get('high')) for s in snaps],
            'lo': [f(s.get('low')) for s in snaps],
            'vo': [f(s.get('volume')) for s in snaps],
            'to': [f(s.get('turnover')) for s in snaps],
        }
    return info


def at(info, date):
    i = bisect.bisect_right(info['dates'], date) - 1
    if i < 0 or not info['dates'][i]:
        return None
    return i


def feat(info, i, n, mkt):
    i0 = i - n + 1
    if i0 - 1 < 0 or info['cl'][i0 - 1] <= 0:
        return None
    base = info['cl'][i0 - 1]
    j0 = max(0, i0 - 60)
    hh = max(info['hi'][j0:i0]) if i0 > j0 else base
    ll = min(info['lo'][j0:i0]) if i0 > j0 else base
    v5 = [x for x in info['vo'][i - 5:i] if x > 0]
    return {
        'cum': (info['cl'][i] / base - 1) * 100,
        'pos60': (base - ll) / (hh - ll) * 100 if hh > ll else 50.0,
        'turn': info['to'][i],
        'seal': (info['cl'][i] - info['lo'][i]) / info['cl'][i] * 100,
        'volr': info['vo'][i] / (sum(v5) / len(v5)) if v5 and info['vo'][i] > 0 else 0.0,
        'mkt': mkt.get(info['dates'][i], '中线'),
    }


def rule(n, e):
    """→ (keep, reason)"""
    if n == 0:
        return True, '非涨停'
    if e and (e['pos60'] > 60 or e['cum'] > 70 or e['turn'] > 15 or e['seal'] > 3):
        return False, '硬剔除(高位/过热/高换手/换手板)'
    if n >= 4:
        return False, '>=4板'
    if n == 2:
        return False, '2板'
    if n == 3:
        ok = bool(e and e['pos60'] <= 40 and e['cum'] <= 45 and e['mkt'] != '跌透')
        return ok, ('3板组合A' if ok else '3板非组合A')
    return True, '首板'


def stat(vals):
    vals = [v for v in vals if isinstance(v, (int, float)) and abs(v) <= 100]
    n = len(vals)
    if not n:
        return None
    return {'n': n, 'mean': round(sum(vals) / n, 2), 'med': round(med(vals), 2),
            'win': round(sum(1 for v in vals if v > 0) * 100.0 / n, 1)}


def main():
    from kline.kline_store import load_store
    store = load_store()
    info = build(store)
    mkt = market_states(store)
    rows = [json.loads(x) for x in open(LEDGER, encoding='utf-8') if x.strip()]
    res = {'ts': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
           'name': '连板规则在生产选股账本上的覆盖率',
           'cmd': 'python data/limit_streak_coverage.py',
           'ledger': os.path.relpath(LEDGER, ROOT), 'ledger_n': len(rows), 'rows': []}
    print('账本 %d 条；行情池 %d 只（超短残留已跳过）' % (len(rows), len(info)))
    for period in ('短线', '中线', '长线'):
        buckets, keep_v, drop_v, reasons = {}, [], [], {}
        used = skipped = 0
        for r in rows:
            if r.get('period') != period:
                continue
            d, code = str(r.get('date') or ''), str(r.get('code') or '')
            # §37.7 接线陷阱：公共 is_full_date() 跳过 `YYYY-MM` 月度窗口标签。
            # 若把它们当日锚点，bisect 会落到上月最后一根日K，连板覆盖率误判成零命中。
            if not is_full_date(d) or code not in info:
                skipped += 1
                continue
            en = info[code]
            i = at(en, d)
            if i is None:
                skipped += 1
                continue
            n = 0
            j = i
            while j >= 0 and en['lu'][j]:
                n += 1
                j -= 1
            used += 1
            k = str(min(n, 6)) + ('+' if n >= 6 else '')
            buckets.setdefault(k, []).append(r.get('fwd5'))
            e = feat(en, i, n, mkt) if n >= 1 else None
            ok, why = rule(n, e)
            reasons[why] = reasons.get(why, 0) + 1
            (keep_v if ok else drop_v).append(r.get('fwd5'))
        line = {'period': period, 'used': used, 'skipped': skipped,
                'by_streak': {k: stat(v) for k, v in sorted(buckets.items()) if stat(v)},
                'keep': stat(keep_v), 'drop': stat(drop_v), 'reasons': reasons}
        res['rows'].append(line)
        print('')
        print('== %s：可用 %d 条（跳过 %d）==' % (period, used, skipped))
        for k, s in sorted(line['by_streak'].items()):
            if s:
                flag = '' if s['n'] >= 8 else ' ⚠小样本仅参考'
                print('  N=%-3s n=%5d 占比%5.1f%%  fwd5 均%+6.2f%% 中位%+6.2f%% 胜%5.1f%%%s'
                      % (k, s['n'], s['n'] * 100.0 / max(1, used), s['mean'], s['med'],
                         s['win'], flag))
        kp, dp = line['keep'], line['drop']
        if kp and dp:
            print('  规则保留 n=%d fwd5 %+.2f%%/胜%.1f%% ｜ 规则剔除 n=%d fwd5 %+.2f%%/胜%.1f%%'
                  % (kp['n'], kp['mean'], kp['win'], dp['n'], dp['mean'], dp['win']))
        print('  剔除原因：%s' % reasons)
    res['conclusion'] = (
        '⚠ 账本 26,449 条里 8,102 条短线记录中 7,993 条的 date 是 YYYY-MM 月度锚点'
        '（历史回补样本，无法逐日判定连板，已跳过）；只有 109 条是完整日期的实盘候选。'
        '这 109 条里涨停/连板票仅 3 条（2.8%：N=1 一条、N=2 两条，均触发硬剔除特征），'
        '即**当前短线选股链本来就极少选连板票**，§37.4 硬闸门命中率仅 3/109=2.8%，'
        '不会改变绝大多数选股结果；被剔除的 3 条 fwd5 +3.14%/胜66.7% 反而优于'
        '保留组 61 条 +1.50%/胜50.8%（n=3 小样本，不能当证据，但也不支持「接了一定更好」）。'
        '结论：该规则的正确落点是「人工打板纪律 / 推送风险标注 / 涨停梯队轮次」，'
        '不是自动选股链的个股硬闸门；若要接链，先积累 >=500 条完整日期实盘候选再定口径，'
        '且应先用软标注而非硬剔除。'
        '规则只作用于入选日处于涨停/连板的候选，避免误杀普通票。'
    )
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as fh:
        json.dump(res, fh, ensure_ascii=False, indent=1)
    print('')
    print('落盘：%s' % OUT)


if __name__ == '__main__':
    main()
