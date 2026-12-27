# -*- coding: utf-8 -*-
"""导出股池代码列表给 QMT 内置策略（2026-11-21）。

QMT 策略内硬编码10只票不够用 → 改为 PC 把我们的股池（备选池 watch 为主 + 龙头 leaders + 持仓 holdings）
写到 data/qmt_bridge/pool_export.json，QMT 策略读它遍历调 get_market_data_ex 取全量K线导出。

源：data/picks/candidate_universe.json（watch/leaders/holdings/midcap）+ data/picks/watchlist.json（手工备选）
输出：data/qmt_bridge/pool_export.json = {ts, codes:[QMT格式 600000.SH...], meta}
用法：python smalltools/qmt/qmt_pool_export.py [--include-midcap]
"""
from __future__ import print_function
import argparse, json, os, sys, time

# 2026-12-02：搬到 qmt/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
UNIV = os.path.join(ROOT, 'data', 'picks', 'candidate_universe.json')
WATCH = os.path.join(ROOT, 'data', 'picks', 'watchlist.json')
OUT = os.path.join(ROOT, 'data', 'qmt_bridge', 'pool_export.json')


def to_qmt(code):
    """sh600000/600000/600000.SH → 600000.SH"""
    c = str(code or '').strip().upper()
    if c.startswith(('SH', 'SZ', 'BJ')) and len(c) > 2 and c[2:3] != '.':
        num, mkt = c[2:], c[:2]
    elif '.' in c:
        num, mkt = c.split('.', 1)
    else:
        num = c
        mkt = 'SH' if num.startswith(('6', '5', '9')) else ('BJ' if num.startswith('8') else 'SZ')
    return num + '.' + mkt


def export(include_midcap=False, include_all=True):
    """导出股池（供守护每轮调用，无 argparse 副作用）。返回 out dict。
    2026-11-26：加入股池四页(备选/龙头/行业/概念) + 用户点名龙头票；
    include_all=True 时加入 kline_store 全池777只。
    """
    codes = set()
    try:
        d = json.load(open(UNIV, encoding='utf-8'))
        for w in (d.get('watch') or []):
            codes.add(to_qmt(w))
        for g in (d.get('leaders') or []):
            for c in (g.get('codes') or []):
                codes.add(to_qmt(c))
        for h in (d.get('holdings') or []):
            codes.add(to_qmt(h))
        if include_midcap:
            for c in (d.get('midcap') or []):
                codes.add(to_qmt(c))
    except Exception as e:
        sys.stderr.write('[qmt_pool] 读 candidate_universe 失败 %s\n' % e)
    try:
        for w in (json.load(open(WATCH, encoding='utf-8')) or []):
            codes.add(to_qmt(w.get('code')))
    except Exception:
        pass
    # 2026-11-26：股池四页(备选/龙头/行业/概念) + 用户点名龙头票
    src4 = []
    try:
        from resonance.resonance_pool import pool_codes, USER_LEADERS
        src4 = [c for c, _src in pool_codes()]
        for c in USER_LEADERS:
            src4.append(c)
    except Exception:
        pass
    for c in src4:
        codes.add(to_qmt(c))
    # 可选：kline_store 全池（777只）
    if include_all:
        try:
            from kline.kline_store import load_store
            for c in load_store():
                if not c.startswith(('sh000', 'sz399', 'bj899')):
                    codes.add(to_qmt(c))
        except Exception:
            pass
    # 2026-11-26：跟随exe「仅主板」开关(默认开)过滤QMT要拉的票
    main_only = True
    try:
        _cfg = os.path.join(ROOT, 'data', 'resonance_config.json')
        if os.path.exists(_cfg):
            main_only = bool(json.load(open(_cfg, encoding='utf-8')).get('main_board_only', True))
    except Exception:
        pass
    # 2026-11-28修：全历史导出需要 QMT 订阅全部票（get_market_data2 只返回已订阅票历史）。
    # 有 kline_history_request.json(pending/running) 时强制全板订阅，覆盖创业/科创。
    try:
        _hr = os.path.join(ROOT, 'data', 'qmt_bridge', 'kline_history_request.json')
        _hd = json.load(open(_hr, encoding='utf-8'))
        _hist_active = str(_hd.get('status')) in ('pending', 'running') and len(_hd.get('codes') or []) > 0
        if _hist_active:
            codes |= set(_hd['codes'])
            main_only = False
    except Exception:
        pass
    if main_only:
        codes = {c for c in codes if
                 (c.endswith('.SH') and c[:3] in ('600', '601', '603', '605')) or
                 (c.endswith('.SZ') and c[:3] in ('000', '001', '002', '003'))}
    # 2026-12-27 用户口径：ST/*ST/PT/退 一律不管理、不进备选池、不订阅
    try:
        from tools.name_filter import is_excluded_code
        codes = {c for c in codes if not is_excluded_code(c)}
    except Exception as e:  # noqa: BLE001
        sys.stderr.write('[qmt_pool] ST 过滤失败 %s\n' % e)
    out = {'ts': time.time(), 'codes': sorted(codes),
           'meta': {'n': len(codes), 'main_board_only': main_only,
                    'sources': ['watch', 'leaders', 'holdings', '_watchlist',
                                'pool4pages', 'user_leaders']
                               + (['midcap'] if include_midcap else [])
                               + (['all_kline_store'] if include_all else [])}}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    # 2026-11-26 P2修：原子写，避免QMT并发读到截断JSON
    tmp = OUT + '.tmp'
    json.dump(out, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    os.replace(tmp, OUT)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--include-midcap', action='store_true')
    ap.add_argument('--include-all', action='store_true', help='加入kline_store全池777只')
    a = ap.parse_args()
    out = export(a.include_midcap, a.include_all)
    print('导出', out['meta']['n'], '只 ->', OUT)
    print('sample', out['codes'][:10])


if __name__ == '__main__':
    main()
