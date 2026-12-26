# -*- coding: utf-8 -*-
"""QMT 历史分时补拉请求生成 + 严格校验后处理（2026-11-27）。

用法：
  python smalltools/qmt/qmt_minute_sync.py --request [limit] [start] [end]
      生成 data/qmt_bridge/minute_history_request.json
      代码优先级：实仓持仓 → 龙头(题材/竞价/引爆) → 备选池(pool_export)
      QMT 策略读到 status=pending 后逐票拉 1m 写 data/minute_history/YYYYMMDD.json
  python smalltools/qmt/qmt_minute_sync.py --check
      对 QMT 导出的分时文件执行严格校验（复用 minute_sanitize.py）：
      时间 0930~1500 + 价格中位数与当日 kline_store 收盘价相差<=50% + >=100根
      不合格票日直接删除，整日全脏则删文件。
"""
from __future__ import print_function
import json, os, sys, time

# 2026-12-02：搬到 qmt/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
BRIDGE = os.path.join(ROOT, 'data', 'qmt_bridge')
REQ = os.path.join(BRIDGE, 'minute_history_request.json')


def _qcode(code):
    bare = ''.join(ch for ch in str(code) if ch.isdigit())[-6:]
    if bare.startswith(('6', '5', '9')):
        return bare + '.SH'
    if bare.startswith(('4', '8')):
        return bare + '.BJ'
    return bare + '.SZ'


def _priority_codes():
    codes, seen = [], set()

    def add(c):
        c = _qcode(c)
        if c not in seen:
            seen.add(c)
            codes.append(c)

    try:
        for x in json.load(open(os.path.join(ROOT, 'data', 'holdings.json'), encoding='utf-8')):
            add(x.get('code'))
    except Exception:
        pass
    for fn in ('dragon_head.json', 'open_lock_leader.json', 'theme_tags.json'):
        fp = os.path.join(ROOT, 'data', fn)
        if not os.path.exists(fp):
            continue
        try:
            d = json.load(open(fp, encoding='utf-8'))
            if isinstance(d, dict):
                for key in ('short_picks', 'universe', 'leaders_by_sector', 'picks', 'top_open', 'tags'):
                    v = d.get(key) or []
                    if isinstance(v, list):
                        for x in v:
                            if isinstance(x, dict) and x.get('code'):
                                add(x['code'])
            elif isinstance(d, list):
                for x in d:
                    if isinstance(x, dict) and x.get('code'):
                        add(x['code'])
        except Exception:
            pass
    try:
        pool = json.load(open(os.path.join(BRIDGE, 'pool_export.json'), encoding='utf-8'))
        for c in (pool.get('codes') or []):
            add(c)
    except Exception:
        pass
    return codes


def request(limit=60, start='20261102', end='20261127', codes=None, download=False):
    codes = [c for c in (codes or _priority_codes()) if c]
    req = {'status': 'pending', 'start': str(start), 'end': str(end),
           'limit': int(limit), 'codes': codes, 'n': len(codes), 'ts': time.time(),
           'download': bool(download),
           'note': 'priority: holdings+leaders+pool' if not codes else 'explicit codes'}
    if not os.path.isdir(BRIDGE):
        os.makedirs(BRIDGE)
    json.dump(req, open(REQ, 'w', encoding='utf-8'), ensure_ascii=False)
    print('请求 %d 只历史分时（QMT 本次处理前 %d 只）-> %s' % (len(codes), min(int(limit), len(codes)), REQ))
    print('优先前 8 只:', codes[:8])
    print('QMT 编译运行 v20261127d+ 后自动导出 data/minute_history/YYYYMMDD.json')
    print('导出后运行 python smalltools/qmt/qmt_minute_sync.py --check 做严格校验')


def check():
    from kline import minute_sanitize as _minute_sanitize 
    _minute_sanitize.main()
    import glob
    fs = sorted(glob.glob(os.path.join(ROOT, 'data', 'minute_history', '*.json')))
    print('校验后剩余分时文件 %d 个: %s' % (len(fs), [os.path.basename(f) for f in fs]))


if __name__ == '__main__':
    a = sys.argv[1:]
    if '--check' in a:
        check()
    else:
        lim = 60
        st, en = '20261102', '20261127'
        codes = None
        download = '--download' in a
        if '--codes' in a:
            i = a.index('--codes')
            if i + 1 < len(a):
                codes = [x.strip() for x in a[i + 1].split(',') if x.strip()]
            lim = max(lim, len(codes or []))
        nums = [x for x in a if not x.startswith('--')
                and (not codes or x not in codes)]
        if len(nums) >= 1:
            lim = int(nums[0])
        if len(nums) >= 2:
            st = nums[1]
        if len(nums) >= 3:
            en = nums[2]
        request(lim, st, en, codes=codes, download=download)
