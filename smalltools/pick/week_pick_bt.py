# -*- coding: utf-8 -*-
"""本周（可配置窗口）选股前向收益回测：台账 + 推送包 → D+1/3/5/10。

数据源（全部本仓已有，无未来函数）：
  · data/selection_records/engine_live/_pick_ledger.jsonl（每轮 picks[]，含 secid/name/period/src）
  · data/push_latest.json 的 items.picks.rows（最近一轮主表）
  · data/apk_picks/orders.jsonl（APK 上行台账，含 buy_price）

口径：以 asof 当日收盘为基准，算 t+1/3/5/10 收盘收益；脏点（|日涨跌|>21%、close<=0）跳过。

用法：
    python smalltools/pick/week_pick_bt.py                 # 默认近 30 天
    python smalltools/pick/week_pick_bt.py --days 7 --json
"""
import argparse
import json
import os
import sys
import time
from collections import defaultdict

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
sys.path.insert(0, ROOT)

LEDGER = os.path.join(ROOT, 'data', 'selection_records', 'engine_live', '_pick_ledger.jsonl')
PUSH = os.path.join(ROOT, 'data', 'push_latest.json')
APK = os.path.join(ROOT, 'data', 'apk_picks', 'orders.jsonl')
FWD = (1, 3, 5, 10)


def load_store():
    from kline import kline_store as K
    if hasattr(K, 'load_store_sanitized'):
        return K.load_store_sanitized()[0]
    return K.load_store()


def rows_of_ledger(days):
    out = []
    if not os.path.exists(LEDGER):
        return out
    cutoff = time.strftime('%Y-%m-%d', time.localtime(time.time() - days * 86400))
    for ln in open(LEDGER, encoding='utf-8', errors='ignore'):
        ln = ln.strip()
        if not ln:
            continue
        try:
            d = json.loads(ln)
        except Exception:
            continue
        asof = str(d.get('asof') or '')[:10]
        if not asof or asof < cutoff:
            continue
        for p in d.get('picks') or []:
            out.append({'asof': asof, 'secid': p.get('secid'), 'name': p.get('name'),
                        'period': p.get('period'), 'src': p.get('src') or 'ledger'})
    return out


def rows_of_push(days):
    out = []
    if not os.path.exists(PUSH):
        return out
    try:
        d = json.load(open(PUSH, encoding='utf-8'))
    except Exception:
        return out
    sec = ((d.get('items') or {}).get('picks') or {})
    hdr = sec.get('header') or []
    rows = sec.get('rows') or []
    try:
        ci = hdr.index('代码')
        ni = hdr.index('名称')
        pi = hdr.index('周期') if '周期' in hdr else -1
    except ValueError:
        return out
    asof = str(d.get('asof') or d.get('generated_at') or '')[:10]
    for r in rows:
        if not isinstance(r, list) or len(r) <= max(ci, ni):
            continue
        out.append({'asof': asof, 'secid': str(r[ci]), 'name': r[ni],
                    'period': r[pi] if pi >= 0 and pi < len(r) else '',
                    'src': 'push_latest'})
    return out


def fwd_ret(snaps, asof, n):
    idx = None
    for i, s in enumerate(snaps):
        if str(s.get('date') or '')[:10] == asof:
            idx = i
            break
    if idx is None or idx + n >= len(snaps):
        return None
    base = float(snaps[idx].get('close') or 0)
    nxt = float(snaps[idx + n].get('close') or 0)
    if base <= 0 or nxt <= 0:
        return None
    if abs(nxt / base - 1.0) > 0.35:      # 极端脏点/除权
        return None
    return nxt / base - 1.0


def main():
    ap = argparse.ArgumentParser(description='本周选股前向收益')
    ap.add_argument('--days', type=int, default=30)
    ap.add_argument('--json', action='store_true')
    a = ap.parse_args()

    store = load_store()
    rows = rows_of_ledger(a.days) + rows_of_push(a.days)
    if not rows:
        print('窗口内没有候选记录（台账/推送包为空）')
        return 1

    stat = defaultdict(lambda: {n: [] for n in FWD})
    detail = []
    for r in rows:
        code = str(r.get('secid') or '')
        ent = store.get(code) or {}
        snaps = ent.get('snaps') or []
        if not snaps:
            detail.append(dict(r, missing=True))
            continue
        rec = dict(r)
        for n in FWD:
            v = fwd_ret(snaps, r['asof'], n)
            rec['f%d' % n] = round(v * 100, 2) if v is not None else None
            if v is not None:
                stat[r['period'] or '未标'][n].append(v)
        detail.append(rec)

    def agg(arr):
        if not arr:
            return None
        mean = sum(arr) / len(arr) * 100
        win = sum(1 for x in arr if x > 0) / len(arr) * 100
        return {'n': len(arr), 'mean': round(mean, 2), 'win': round(win, 1)}

    summary = {k: {('f%d' % n): agg(v[n]) for n in FWD} for k, v in stat.items()}
    print('候选 %d 条（台账+推送），有日线 %d 条' % (len(rows), sum(1 for d in detail if not d.get('missing'))))
    for k, v in summary.items():
        seg = []
        for n in FWD:
            x = v['f%d' % n]
            seg.append('D+%d %s' % (n, ('%+.2f%%/胜%.0f%%/n%d' % (x['mean'], x['win'], x['n'])) if x else '—'))
        print('  %-6s %s' % (k, ' | '.join(seg)))
    miss = [d for d in detail if d.get('missing')]
    if miss:
        print('  无日线 %d 条（前10）：%s' % (len(miss), [d.get('name') or d.get('secid') for d in miss[:10]]))

    if a.json:
        out = os.path.join(ROOT, 'data', 'stats', 'week_pick_bt.json')
        os.makedirs(os.path.dirname(out), exist_ok=True)
        json.dump({'generated': time.strftime('%Y-%m-%d %H:%M:%S'), 'days': a.days,
                   'rows': detail, 'summary': summary}, open(out, 'w', encoding='utf-8'),
                  ensure_ascii=False, indent=1)
        print('结果 ->', out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
