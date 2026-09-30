# -*- coding: utf-8 -*-
"""CodeBuddy 人工板块筛选台账（ad-hoc 选股记录 + 复盘）。

与 daemon 引擎选股互补、不冲突：
  - daemon 自动选股  -> data/selection_records/engine_live/_pick_ledger.jsonl + data/selection_records/engine_live/pick_history_ledger.jsonl（_review_tools.cmd_pick 复盘）
  - 本台账(人工筛选) -> data/selection_records/ledger/records.jsonl（CodeBuddy 对某板块做左侧/主题筛选时落档）

用法：
  python smalltools/_pick_journal.py add   --file data/_tmp_cb_picks.json
  python smalltools/_pick_journal.py list  [--theme 医药低吸] [--date 2026-09-30]
  python smalltools/_pick_journal.py review [--theme 医药低吸] [--days 6] [--merge-daemon]

--file 格式（list of theme-block）：
  [{"theme":"医药低吸","date":"2026-09-30","picks":[
      {"code":"sz300759","name":"康龙化成","price":42.98,"period":"低吸","reason":"CRO龙头跌透缩量","target":48.0,"stop":39.5}
  ]}, ...]

review 计算每只 T+1/3/5 收益率（数据源 kline_store，缺失走新浪日K回退），并以上证为基准。
选股日当天 T+N 尚无未来K线 -> 显示 —，待 daemon 保鲜后次日即可复盘。
"""
import os, sys, json, time, argparse, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DOCS = os.path.join(ROOT, "data", "selection_records", "ledger")
RECORDS = os.path.join(DOCS, 'records.jsonl')
STORE = os.path.join(ROOT, 'data', 'kline_store.json')
SNAP = os.path.join(ROOT, 'data', '_market_snapshot.json')
DAEMON_LEDGER = os.path.join(HERE, "..", "data", "selection_records", "engine_live", "_pick_ledger.jsonl")

_store = None
_snap = None


def load_store():
    global _store
    if _store is None:
        _store = json.load(open(STORE, encoding='utf-8'))
    return _store


def load_snap():
    global _snap
    if _snap is None:
        _snap = json.load(open(SNAP, encoding='utf-8'))
    return _snap


def bars_of(code):
    """返回 [{date,close,high,low,vol}]，store 优先，新浪日K回退。"""
    k = load_store().get(code)
    if isinstance(k, dict) and k.get('snaps') and len(k['snaps']) >= 2:
        out = []
        for b in k['snaps']:
            if not isinstance(b, dict):
                continue
            d = b.get('date') or b.get('day')
            if not d:
                continue
            out.append({'date': d[:10] if isinstance(d, str) else d,
                        'close': float(b.get('close', 0)),
                        'high': float(b.get('high', 0)),
                        'low': float(b.get('low', 0)),
                        'vol': float(b.get('volume', 0) or b.get('vol', 0))})
        if len(out) >= 2:
            return out
    try:
        import urllib.request
        url = ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
               'CN_MarketData.getKLineData?symbol=%s&scale=240&ma=no&datalen=320' % code)
        arr = json.loads(urllib.request.urlopen(url, timeout=12).read().decode('gbk'))
        arr.sort(key=lambda x: x['day'])
        out = [{'date': x['day'][:10], 'close': float(x['close']),
                'high': float(x['high']), 'low': float(x['low']),
                'vol': float(x['volume']) / 100} for x in arr]
        return out if len(out) >= 2 else None
    except Exception:
        return None


def fwd_ret(bars, sel_date, n):
    bars = sorted(bars, key=lambda b: b['date'])
    idx = None
    for i, b in enumerate(bars):
        if b['date'] >= sel_date:
            idx = i
            break
    if idx is None or idx + n >= len(bars):
        return None
    return bars[idx + n]['close'] / bars[idx]['close'] - 1.0


def _fmt_pct(x):
    return '—' if x is None else '%.2f%%' % (x * 100)


def _pct_color(v):
    """涨红(#C62828) 跌绿(#1B7A3D)；— / None / 0 返回 None。"""
    if v is None or v == '—':
        return None
    try:
        x = float(str(v).replace('%', ''))
    except Exception:
        return None
    if x > 0:
        return '#C62828'
    if x < 0:
        return '#1B7A3D'
    return None


def _rsi(closes, n=14):
    if not closes or len(closes) < n + 1:
        return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    ag = sum(gains[:n]) / n
    al = sum(losses[:n]) / n
    for i in range(n, len(gains)):
        ag = (ag * (n - 1) + gains[i]) / n
        al = (al * (n - 1) + losses[i]) / n
    if al == 0:
        return 100.0 if ag > 0 else 50.0
    rs = ag / al
    return 100.0 - 100.0 / (1.0 + rs)


def _drawdown(bars, sel_date):
    """返回 (距60高%_入选日, 距60高%_当前, 当前价)。"""
    bars = sorted(bars, key=lambda b: b['date'])
    highs = [b['high'] for b in bars]
    idx = None
    for i, b in enumerate(bars):
        if b['date'] >= sel_date:
            idx = i
            break
    if idx is None:
        idx = len(bars) - 1
    lo = max(0, idx - 59)
    win = highs[lo:idx + 1]
    hh_e = max(win) if win else 0
    dd_e = (1 - bars[idx]['close'] / hh_e) if hh_e > 0 else 0.0
    cur = bars[-1]['close']
    hh_n = max(highs[-60:]) if highs[-60:] else 0
    dd_n = (1 - cur / hh_n) if hh_n > 0 else 0.0
    return dd_e, dd_n, cur


def _leftside_metrics(code, sel_date, entry_price, stop, target):
    bars = bars_of(code)
    if not bars or len(bars) < 2:
        return None
    closes = [b['close'] for b in bars]
    cur = bars[-1]['close']
    dd_e, dd_n, _ = _drawdown(bars, sel_date)
    rsi = _rsi(closes)
    avg_cost = None
    try:
        snaps = [{'date': b['date'], 'close': b['close'], 'high': b['high'],
                  'low': b['low'], 'volume': b['vol']} for b in bars]
        from _chip_dist import compute
        res = compute(snaps)
        avg_cost = res.get('avg_cost') if not res.get('error') else None
    except Exception:
        avg_cost = None
    below = (avg_cost is not None and cur < avg_cost)
    fwd1 = fwd_ret(bars, sel_date, 1)
    fwd3 = fwd_ret(bars, sel_date, 3)
    fwd5 = fwd_ret(bars, sel_date, 5)
    float_pct = (cur / entry_price - 1.0) if entry_price else None
    stop_pct = (cur / stop - 1.0) if (stop and stop > 0) else None
    tgt_pct = (target / cur - 1.0) if (target and cur > 0) else None
    return dict(cur=cur, dd_e=dd_e, dd_n=dd_n, rsi=rsi, below=below,
                fwd1=fwd1, fwd3=fwd3, fwd5=fwd5, float_pct=float_pct,
                stop_pct=stop_pct, tgt_pct=tgt_pct)


def _quality_score(m):
    """左侧低吸质量综合评分(0-100)：深跌 + 超卖 + 水下 + 兑现 + 止损未破。"""
    s = 0
    dd = m['dd_e']
    s += 25 if dd >= 0.20 else 18 if dd >= 0.12 else 10 if dd >= 0.06 else 4
    rsi = m['rsi']
    if rsi is not None:
        s += 20 if rsi <= 30 else 14 if rsi <= 38 else 8 if rsi <= 48 else 3
    else:
        s += 3
    s += 20 if m['below'] else 6
    f5, fp = m['fwd5'], m['float_pct']
    if f5 is not None and f5 > 0 and fp is not None and fp > 0:
        s += 20
    elif f5 is not None and f5 > 0:
        s += 12
    sp = m['stop_pct']
    s += 12 if (sp is not None and sp >= -0.5) else (6 if sp is None else 0)
    return min(100, s)


def _push_png(png):
    try:
        import push_channel
        cfg = push_channel.load_notify_cfg()
        if cfg:
            return bool(push_channel.send_image(png, cfg))
    except Exception as e:
        print('push 失败: %s' % e)
    return False


def load_records():
    if not os.path.exists(RECORDS):
        return []
    out = []
    for line in open(RECORDS, encoding='utf-8'):
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def save_records(recs):
    os.makedirs(DOCS, exist_ok=True)
    with open(RECORDS, 'w', encoding='utf-8') as fh:
        for r in recs:
            fh.write(json.dumps(r, ensure_ascii=False) + '\n')


def cmd_add(args):
    blk = json.load(open(args.file, encoding='utf-8'))
    if isinstance(blk, dict):
        blk = [blk]
    recs = load_records()
    seen = {(r['date'], r['theme'], r['code']) for r in recs}
    n_add = 0
    for tb in blk:
        theme = tb['theme']
        date = tb['date']
        for p in tb.get('picks', []):
            key = (date, theme, p['code'])
            if key in seen:
                continue
            recs.append({'date': date, 'theme': theme, 'src': 'cb_adhoc',
                         'code': p['code'], 'name': p.get('name', ''),
                         'price': float(p.get('price', 0) or 0),
                         'period': p.get('period', ''), 'reason': p.get('reason', ''),
                         'target': p.get('target'), 'stop': p.get('stop')})
            seen.add(key)
            n_add += 1
    save_records(recs)
    print('新增 %d 条 -> %s' % (n_add, RECORDS))


def cmd_list(args):
    recs = load_records()
    if args.theme:
        recs = [r for r in recs if r['theme'] == args.theme]
    if args.date:
        recs = [r for r in recs if r['date'] == args.date]
    recs.sort(key=lambda r: (r['date'], r['theme'], r['code']))
    print('选股记录 %d 条:' % len(recs))
    for r in recs:
        print('| %s | %s | %s | %s | %.2f | %s | %s' % (
            r['date'], r['theme'], r['code'], r['name'], r['price'],
            r['period'], (r['reason'] or '')[:24]))


def cmd_review(args):
    """选股复盘：T+1/3/5 收益率（kline_store，缺失走新浪），以上证为基准。
    默认输出 MD；--png 额外渲染带色块 PNG（T+1/3/5 涨红跌绿）；--merge-daemon
    把 daemon 引擎当日精选并入（74 台账 + 6 引擎 ≈ 80 行）。"""
    recs = load_records()
    if args.theme:
        recs = [r for r in recs if r['theme'] == args.theme]
    bench = bars_of('sh000001')
    header = ["日期", "主题", "代码", "名称", "入选价", "T+1", "T+3", "T+5", "上证T+1", "上证T+3", "上证T+5"]
    table_rows = []
    for r in recs:
        bars = bars_of(r['code'])
        if not bars:
            table_rows.append([r['date'], r['theme'], r['code'], r['name'],
                               '%.2f' % r['price'], '—', '—', '—', '—', '—', '—'])
            continue
        r1 = fwd_ret(bars, r['date'], 1)
        r3 = fwd_ret(bars, r['date'], 3)
        r5 = fwd_ret(bars, r['date'], 5)
        b1 = fwd_ret(bench, r['date'], 1) if bench else None
        b3 = fwd_ret(bench, r['date'], 3) if bench else None
        b5 = fwd_ret(bench, r['date'], 5) if bench else None
        table_rows.append([r['date'], r['theme'], r['code'], r['name'],
                           '%.2f' % r['price'], _fmt_pct(r1), _fmt_pct(r3), _fmt_pct(r5),
                           _fmt_pct(b1), _fmt_pct(b3), _fmt_pct(b5)])
    # 合并 daemon 引擎选股（可选）：只并入**最近一个交易日**的 picks（避免 496 只历史全量并入），
    # 形成「74 台账 + 6 引擎最新 ≈ 80 行」的当日对照视图。
    if args.merge_daemon and os.path.exists(DAEMON_LEDGER):
        dl = [json.loads(l) for l in open(DAEMON_LEDGER, encoding='utf-8') if l.strip()]
        latest = max(dl, key=lambda d: d.get('asof', '')) if dl else None
        if latest:
            d = latest.get('asof')
            for p in latest.get('picks', []):
                code = p.get('secid')
                if not code:
                    continue
                bars = bars_of(code)
                r1 = fwd_ret(bars, d, 1) if bars else None
                r3 = fwd_ret(bars, d, 3) if bars else None
                r5 = fwd_ret(bars, d, 5) if bars else None
                b1 = fwd_ret(bench, d, 1) if bench else None
                b3 = fwd_ret(bench, d, 3) if bench else None
                b5 = fwd_ret(bench, d, 5) if bench else None
                table_rows.append([d, 'DAEMON引擎', code, p.get('name', ''),
                                   '%.2f' % float(p.get('close', 0) or 0),
                                   _fmt_pct(r1), _fmt_pct(r3), _fmt_pct(r5),
                                   _fmt_pct(b1), _fmt_pct(b3), _fmt_pct(b5)])
    today = datetime.date.today().strftime('%Y-%m-%d')
    cell_colors = [[_pct_color(row[ci]) if ci in (5, 6, 7, 8, 9, 10) else None
                    for ci in range(len(row))] for row in table_rows]
    out = ['# 选股复盘 %s' % today, '',
           '| ' + ' | '.join(header) + ' |',
           '|' + '---|' * len(header)]
    for row in table_rows:
        out.append('| ' + ' | '.join(row) + ' |')
    md = '\n'.join(out) + '\n'
    os.makedirs(DOCS, exist_ok=True)
    mp = os.path.join(DOCS, 'review_%s.md' % today)
    open(mp, 'w', encoding='utf-8').write(md)
    print(md)
    print('复盘 -> %s' % mp)
    if args.png:
        from _table_img import render_table
        png = os.path.join(ROOT, "data", "selection_records", "reviews", "review_%s.png" % today)
        render_table("选股复盘 %s（T+1/3/5 涨红跌绿）" % today, header, table_rows, png,
                     cell_colors=cell_colors, note="涨红跌绿；— 暂无未来K线或数据缺失")
        print('复盘PNG -> %s' % png)
        if args.push:
            _push_png(png)


def cmd_refine(args):
    """把台账候选与引擎(DAG)最新一跑精选取交集：双确认=高置信，未命中=纯左侧逆势(引擎不认)。

    读 AutoQuant/data/dag_screen_latest.json 的 result（含 超短/短线/中线/长线/抄底 全周期），
    而非仅 _pick_ledger。引擎是趋势/动量逻辑，左侧低吸是逆势赌反转，二者交集通常很小——
    命中=引擎也认(高置信)，未命中=纯逆势(高风险)；CRASH 日引擎会切「抄底」模式，单独列出。
    """
    recs = load_records()
    if args.theme:
        recs = [r for r in recs if r['theme'] == args.theme]
    dag_codes = {}
    dag_bottom = []
    dp = os.path.join(ROOT, "AutoQuant", "data", "dag_screen_latest.json")
    if os.path.exists(dp):
        try:
            d = json.load(open(dp, encoding='utf-8'))
            res = d.get('result') or {}
            for period, its in res.items():
                for it in (its or []):
                    c = it.get('code') or it.get('secid')
                    if c:
                        dag_codes[c] = period
            dag_bottom = [(it.get('code') or it.get('secid'), it.get('name'), '抄底')
                          for it in (res.get('抄底') or [])]
        except Exception:
            pass
    hit = [r for r in recs if r['code'] in dag_codes]
    miss = [r for r in recs if r['code'] not in dag_codes]
    print('引擎最新精选(全周期,含抄底) %d 只；台账 %d 只 → 命中 %d / 未命中 %d'
          % (len(dag_codes), len(recs), len(hit), len(miss)))
    if dag_bottom:
        print('--- 引擎「抄底」模式今日精选(熊市/急跌底部的真正可抄底票) ---')
        for c, nm, p in dag_bottom:
            print('  %s %s' % (c, nm))
    if hit:
        print('--- 台账∩引擎(双确认·高置信) ---')
        for r in hit:
            print('| %s | %s | %s | %.2f | 引擎周期=%s' % (
                r['theme'], r['code'], r['name'], r['price'], dag_codes[r['code']]))
    if args.out and hit:
        out = [{**r, 'engine_period': dag_codes.get(r['code']), 'engine_hit': True} for r in hit]
        json.dump(out, open(args.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
        print('精选子集 -> %s' % args.out)


def cmd_quality(args):
    """CodeBuddy 74 只（人工板块/左侧低吸台账）的左侧低吸质量专表。

    评估每只"左侧低吸"质量：深跌程度(入选日距60高%)、超卖(RSI)、是否水下
    (低于筹码均成本)、是否兑现(T+1/3/5 与浮盈亏)。输出 MD + 带色块 PNG 到
    data/selection_records/reviews/，按质量分降序。
    """
    recs = load_records()
    if args.theme:
        recs = [r for r in recs if r['theme'] == args.theme]
    today = datetime.date.today().strftime('%Y-%m-%d')
    header = ["主题", "代码", "名称", "入选价", "周期", "当前价", "浮盈亏%",
              "距60高%(入)", "距60高%(现)", "RSI", "水下", "T+1", "T+3", "T+5",
              "距止损%", "距目标%", "质量"]
    rows, colors, scored = [], [], []
    for r in recs:
        m = _leftside_metrics(r['code'], r['date'], r['price'], r.get('stop'), r.get('target'))
        if not m:
            rows.append([r['theme'], r['code'], r['name'], '%.2f' % r['price'],
                         r.get('period', ''), '—', '—', '—', '—', '—', '—', '—', '—', '—', '—', '—', '数据缺失'])
            colors.append([None] * len(header))
            scored.append((-1, len(rows) - 1))
            continue
        score = _quality_score(m)
        rating = '高' if score >= 70 else ('中' if score >= 45 else '低')
        row = [r['theme'], r['code'], r['name'], '%.2f' % r['price'], r.get('period', ''),
               '%.2f' % m['cur'], _fmt_pct(m['float_pct']), '%.1f%%' % (m['dd_e'] * 100),
               '%.1f%%' % (m['dd_n'] * 100), ('%.1f' % m['rsi']) if m['rsi'] is not None else '—',
               '是' if m['below'] else '否', _fmt_pct(m['fwd1']), _fmt_pct(m['fwd3']),
               _fmt_pct(m['fwd5']), _fmt_pct(m['stop_pct']), _fmt_pct(m['tgt_pct']),
               '%s(%d)' % (rating, score)]
        rows.append(row)
        scored.append((score, len(rows) - 1))
        cc = [None] * len(header)
        cc[6] = _pct_color(row[6])
        for ci in (11, 12, 13):
            cc[ci] = _pct_color(row[ci])
        cc[16] = {'高': '#C62828', '中': '#E08600', '低': '#1B7A3D'}.get(rating)
        colors.append(cc)
    order = [i for _, i in sorted(scored, key=lambda x: x[0], reverse=True)]
    rows = [rows[i] for i in order]
    colors = [colors[i] for i in order]
    md = '# 左侧低吸质量专表 %s\n\n' % today
    md += '| ' + ' | '.join(header) + ' |\n'
    md += '|' + '---|' * len(header) + '\n'
    for row in rows:
        md += '| ' + ' | '.join(row) + ' |\n'
    out_dir = os.path.join(ROOT, "data", "selection_records", "reviews")
    os.makedirs(out_dir, exist_ok=True)
    mp = os.path.join(out_dir, '左侧低吸质量_%s.md' % today)
    open(mp, 'w', encoding='utf-8').write(md)
    print(md)
    print('专表 -> %s' % mp)
    if args.png:
        from _table_img import render_table
        png = os.path.join(out_dir, '左侧低吸质量_%s.png' % today)
        render_table('CodeBuddy 左侧低吸质量专表（%d只·红=好 绿=差）' % len(rows), header, rows, png,
                     cell_colors=colors, note='红涨绿跌；质量=深跌+超卖+水下+兑现 综合评分；— 数据缺失')
        print('专表PNG -> %s' % png)
        if args.push:
            _push_png(png)


def main():
    ap = argparse.ArgumentParser(description='CodeBuddy 人工板块筛选台账')
    sub = ap.add_subparsers(dest='cmd')
    a = sub.add_parser('add'); a.add_argument('--file', required=True); a.set_defaults(func=cmd_add)
    l = sub.add_parser('list'); l.add_argument('--theme'); l.add_argument('--date'); l.set_defaults(func=cmd_list)
    rv = sub.add_parser('review'); rv.add_argument('--theme'); rv.add_argument('--days', type=int, default=6); rv.add_argument('--merge-daemon', action='store_true'); rv.add_argument('--png', dest='png', action='store_true', default=True); rv.add_argument('--no-png', dest='png', action='store_false'); rv.add_argument('--push', action='store_true'); rv.set_defaults(func=cmd_review)
    q = sub.add_parser('quality'); q.add_argument('--theme'); q.add_argument('--png', dest='png', action='store_true', default=True); q.add_argument('--no-png', dest='png', action='store_false'); q.add_argument('--push', action='store_true'); q.set_defaults(func=cmd_quality)
    rf = sub.add_parser('refine'); rf.add_argument('--theme'); rf.add_argument('--out'); rf.set_defaults(func=cmd_refine)
    args = ap.parse_args()
    if not getattr(args, 'cmd', None):
        ap.print_help(); sys.exit(1)
    args.func(args)


if __name__ == '__main__':
    main()
