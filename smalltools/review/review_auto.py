# -*- coding: utf-8 -*-
"""中午/下午收盘自动生成复盘缓存（2026-12-23）。

守护在 11:31 午间 / 15:20 收盘各跑一次，落 data/stats/review_auto.json，
exe「统计 → 复盘」打开即显示，无需再点按钮。纯本地数据聚合（QMT 实时价优先），只读不下单。
"""
import json, os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, 'smalltools')
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
OUT = os.path.join(ROOT, 'data', 'stats', 'review_auto.json')
COLS = ["时间", "来源", "代码", "名称", "现价", "涨幅%", "盈亏%", "结论"]


def _load(p, default=None):
    try:
        return json.load(open(p, encoding='utf-8'))
    except Exception:  # noqa: BLE001
        return default


def build(session=None):
    t0 = time.time()
    hm = time.localtime().tm_hour * 60 + time.localtime().tm_min
    if session is None:
        session = '午间收盘' if hm < 13 * 60 else '下午收盘'
    now = time.strftime('%Y-%m-%d %H:%M:%S')

    # 现价/涨幅：QMT 优先（rt_quote 内部已聚合 tick/market_snapshot/kline_export 当日）
    codes, quotes = [], {}
    try:
        from market.rt_quote import rt_quote
        holds = _load(os.path.join(ROOT, 'data', 'holdings.json'), []) or []
        for h in holds:
            c = str(h.get('code') or '')
            if c:
                codes.append(c)
        if codes:
            quotes = rt_quote(codes) or {}
    except Exception:  # noqa: BLE001
        pass
    q6 = {str(k)[-6:]: v for k, v in quotes.items() if not str(k).startswith('_')}

    rows = []
    try:
        from trade import trade_params as tp
        for r in tp.build_rows(False):
            if r.get('kind') != 'row':
                continue
            c6 = str(r.get('code') or '')[-6:]
            q = q6.get(c6) or {}
            px = float(q.get('price') or 0)
            chg = float(q.get('chg_pct') or 0)
            pnl = float(r.get('pnl') or 0)
            verdict = ('⚠无实时价' if px <= 0 else
                       ('盈利 %+.1f%%' % pnl if pnl > 0 else
                        ('亏损 %+.1f%%' % pnl if pnl < 0 else '持平')))
            rows.append([now, r.get('account') or '持仓', c6, r.get('name') or c6,
                         ('%.3f' % px) if px > 0 else '⚠',
                         ('%+.2f%%' % chg) if px > 0 else '—',
                         ('%+.2f%%' % pnl) if px > 0 else '—', verdict])
    except Exception as e:  # noqa: BLE001
        rows.append([now, '错误', '', '', '', '', '', str(e)[:80]])

    # 选股复盘摘要（最近一份 picks_*.json）
    try:
        import glob
        pm = sorted(glob.glob(os.path.join(ROOT, 'data', 'postmortem', 'picks_*.json')), reverse=True)
        if pm:
            d = _load(pm[0]) or {}
            summary = '持仓 %d 只 ｜ 选股复盘 %s' % (len(rows), os.path.basename(pm[0]))
        else:
            summary = '持仓 %d 只' % len(rows)
    except Exception:  # noqa: BLE001
        summary = '持仓 %d 只' % len(rows)

    doc = {'generated_at': now, 'session': session, 'elapsed_sec': round(time.time() - t0, 1),
           'cols': COLS, 'rows': rows, 'summary': summary}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + '.tmp'
    json.dump(doc, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False)
    os.replace(tmp, OUT)
    return doc


if __name__ == '__main__':
    d = build(sys.argv[1] if len(sys.argv) > 1 else None)
    print(d['session'], 'rows', len(d['rows']), '->', OUT)
