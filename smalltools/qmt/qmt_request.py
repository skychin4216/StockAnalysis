# -*- coding: utf-8 -*-
"""请求QMT立即导出指定股票的K线/分时（2026-11-26）。

用法：
  python smalltools/qmt/qmt_request.py sh600103          # 请求青山纸业
  python smalltools/qmt/qmt_request.py sh600188 sz000651 # 多只
  python smalltools/qmt/qmt_request.py --list             # 查看请求队列
  python smalltools/qmt/qmt_request.py --clear            # 清空已完成的请求

QMT策略每轮优先处理 kline_request.json 里的票（pending状态），
取完后写 status=done + bars数量，PC 侧 read() 查看结果。
"""
from __future__ import print_function
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import json, os, sys, time
ROOT = _ROOT
REQ = os.path.join(ROOT, 'data', '_qmt_bridge', 'kline_request.json')
EXPORT = os.path.join(ROOT, 'data', '_qmt_bridge', 'kline_export.json')


def full_code(c):
    """统一转QMT格式 600103.SH（与 _qmt_pool_export.to_qmt 同口径）。"""
    c = str(c or '').strip().upper()
    if c.startswith(('SH', 'SZ', 'BJ')) and len(c) > 2 and c[2] != '.':
        return c[2:].zfill(6) + '.' + c[:2]
    if '.' in c:
        num, mkt = c.split('.', 1)
        return num.zfill(6) + '.' + mkt
    bare = ''.join(ch for ch in c if ch.isdigit())[-6:]
    if len(bare) < 6: return ''
    mkt = 'SH' if bare[0] in '69' else ('BJ' if bare[0] in '48' else 'SZ')
    return bare + '.' + mkt


def read():
    try:
        return json.load(open(REQ, encoding='utf-8'))
    except Exception:
        return {'requests': []}


def write(d):
    os.makedirs(os.path.dirname(REQ), exist_ok=True)
    tmp = REQ + '.tmp'
    json.dump(d, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False)
    os.replace(tmp, REQ)


def request(codes):
    d = read()
    reqs = d.get('requests') or []
    done = set()
    try:
        exp = json.load(open(EXPORT, encoding='utf-8'))
        done = set((exp.get('bars') or {}).keys())
    except Exception:
        pass
    added = []
    # 2026-11-26 P1修：清理超过10分钟的pending（QMT没取到=失败，允许重新请求）
    import time as _t
    reqs = [r for r in reqs if not (
        r.get('status') == 'pending' and _t.time() - float(r.get('ts') or 0) > 600)]
    for c in codes:
        fc = full_code(c)
        if not fc: continue
        if any(r.get('code') == fc and r.get('status') == 'pending' for r in reqs):
            continue
        n = len((done & {fc}) and json.load(open(EXPORT, encoding='utf-8')).get('bars', {}).get(fc, []) or [])
        reqs.append({'code': fc, 'status': 'pending', 'ts': time.time(),
                     'have_bars': n})
        added.append(fc)
    d['requests'] = reqs[-50:]
    d['updated'] = time.time()
    write(d)
    return added


def main():
    args = sys.argv[1:]
    if not args or '--list' in args:
        d = read()
        print('请求队列 %d 条:' % len(d.get('requests') or []))
        for r in (d.get('requests') or [])[-15:]:
            print(' ', r.get('code'), r.get('status'), 'bars', r.get('have_bars'))
        return
    if '--clear' in args:
        write({'requests': [], 'updated': time.time()})
        print('已清空'); return
    added = request(args)
    print('已请求', added)
    print('QMT 下轮优先取；查看 python smalltools/qmt/qmt_request.py --list')


if __name__ == '__main__':
    main()
