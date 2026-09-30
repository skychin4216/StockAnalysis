# -*- coding: utf-8 -*-
"""CodeBuddy 人工板块筛选台账（ad-hoc 选股记录 + 复盘）。

与 daemon 引擎选股互补、不冲突：
  - daemon 自动选股  -> data/选股记录与回溯/引擎实盘/_pick_ledger.jsonl + data/选股记录与回溯/引擎实盘/pick_history_ledger.jsonl（_review_tools.cmd_pick 复盘）
  - 本台账(人工筛选) -> data/选股记录与回溯/台账/records.jsonl（CodeBuddy 对某板块做左侧/主题筛选时落档）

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
DOCS = os.path.join(ROOT, "data", "选股记录与回溯", "台账")
RECORDS = os.path.join(DOCS, 'records.jsonl')
STORE = os.path.join(ROOT, 'data', 'kline_store.json')
SNAP = os.path.join(ROOT, 'data', '_market_snapshot.json')
DAEMON_LEDGER = os.path.join(HERE, "..", "data", "选股记录与回溯", "引擎实盘", "_pick_ledger.jsonl")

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
    recs = load_records()
    if args.theme:
        recs = [r for r in recs if r['theme'] == args.theme]
    recs.sort(key=lambda r: (r['date'], r['theme']))
    bench = bars_of('sh000001')
    rows = []
    for r in recs:
        bars = bars_of(r['code'])
        if not bars:
            rows.append((r, None, None, None, None))
            continue
        r1 = fwd_ret(bars, r['date'], 1)
        r3 = fwd_ret(bars, r['date'], 3)
        r5 = fwd_ret(bars, r['date'], 5)
        b1 = fwd_ret(bench, r['date'], 1) if bench else None
        b3 = fwd_ret(bench, r['date'], 3) if bench else None
        b5 = fwd_ret(bench, r['date'], 5) if bench else None
        rows.append((r, (r1, b1), (r3, b3), (r5, b5)))

    # 合并 daemon 引擎选股（可选）
    if args.merge_daemon and os.path.exists(DAEMON_LEDGER):
        dl = [json.loads(l) for l in open(DAEMON_LEDGER, encoding='utf-8') if l.strip()]
        for day in dl:
            d = day.get('asof')
            for p in day.get('picks', []):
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
                recs.append({'date': d, 'theme': 'DAEMON引擎', 'src': 'dag',
                             'code': code, 'name': p.get('name', ''),
                             'price': float(p.get('close', 0) or 0),
                             'period': p.get('period', ''), 'reason': 'engine'})
                rows.append((recs[-1], (r1, b1), (r3, b3), (r5, b5)))

    today = datetime.date.today().strftime('%Y-%m-%d')
    out = []
    out.append('# 选股复盘 %s' % today)
    out.append('')
    out.append('| 日期 | 主题 | 代码 | 名称 | 入选价 | T+1 | T+3 | T+5 | 上证T+1 | 上证T+3 | 上证T+5 |')
    out.append('|---|---|---|---|---|---|---|---|---|---|---|')
    for r, a, b, c in rows:
        def fmt(x):
            return '—' if x is None else '%.2f%%' % (x * 100)
        def bp(x):
            return '—' if x is None else '%.2f%%' % (x * 100)
        out.append('| %s | %s | %s | %s | %.2f | %s | %s | %s | %s | %s | %s |' % (
            r['date'], r['theme'], r['code'], r['name'], r['price'],
            fmt(a[0]) if a else '—', fmt(b[0]) if b else '—', fmt(c[0]) if c else '—',
            bp(a[1]) if a else '—', bp(b[1]) if b else '—', bp(c[1]) if c else '—'))
    md = '\n'.join(out) + '\n'
    os.makedirs(DOCS, exist_ok=True)
    mp = os.path.join(DOCS, 'review_%s.md' % today)
    open(mp, 'w', encoding='utf-8').write(md)
    print(md)
    print('复盘 -> %s' % mp)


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


def main():
    ap = argparse.ArgumentParser(description='CodeBuddy 人工板块筛选台账')
    sub = ap.add_subparsers(dest='cmd')
    a = sub.add_parser('add'); a.add_argument('--file', required=True); a.set_defaults(func=cmd_add)
    l = sub.add_parser('list'); l.add_argument('--theme'); l.add_argument('--date'); l.set_defaults(func=cmd_list)
    rv = sub.add_parser('review'); rv.add_argument('--theme'); rv.add_argument('--days', type=int, default=6); rv.add_argument('--merge-daemon', action='store_true'); rv.set_defaults(func=cmd_review)
    rf = sub.add_parser('refine'); rf.add_argument('--theme'); rf.add_argument('--out'); rf.set_defaults(func=cmd_refine)
    args = ap.parse_args()
    if not getattr(args, 'cmd', None):
        ap.print_help(); sys.exit(1)
    args.func(args)


if __name__ == '__main__':
    main()
