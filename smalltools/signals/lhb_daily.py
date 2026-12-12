# -*- coding: utf-8 -*-
"""龙虎榜日更落库（2026-12-05，B 方案数据前置）。

拉东财龙虎榜「每日明细」（当日全部上榜股 + 上榜原因 + 买卖席位金额占比），
按日追加到 `data/stats/lhb_history.jsonl`，同日重复则覆盖。

用途（攒够样本后）：封单比 / 席位构成 / 机构净买 这类「真龙头」特征的回测。

用法：
    python smalltools/signals/lhb_daily.py                 # 抓最近一个交易日
    python smalltools/signals/lhb_daily.py --date 2026-12-04
    python smalltools/signals/lhb_daily.py --backfill 30   # 回补近 30 个交易日
"""
import argparse, json, os, sys, time
import requests
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS); sys.path.insert(0, ROOT)
OUT = os.path.join(ROOT, 'data', 'stats', 'lhb_history.jsonl')
URL = 'https://datacenter-web.eastmoney.com/api/data/v1/get'
HDR = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://data.eastmoney.com/'}


def fetch(date=''):
    params = {
        'reportName': 'RPT_DAILYBILLBOARD_DETAILSNEW',
        'columns': 'SECURITY_CODE,SECURITY_NAME_ABBR,TRADE_DATE,EXPLAIN,BILLBOARD_NET_AMT,'
                   'BILLBOARD_BUY_AMT,BILLBOARD_SELL_AMT,ACCUM_AMOUNT,TURNOVERRATE,'
                   'EXPLANATION,DEAL_NET_RATIO,DEAL_AMOUNT_RATIO',
        'pageNumber': 1, 'pageSize': 500, 'sortColumns': 'BILLBOARD_NET_AMT',
        'sortTypes': -1, 'source': 'WEB', 'client': 'WEB',
        # 不指定日期时只取近 7 天（东财无 filter 会返回十年前的默认首页）
        'filter': ("(TRADE_DATE='%s')" % date) if date else
                  ("(TRADE_DATE>='%s')" % (time.strftime('%Y-%m-%d', time.localtime(time.time() - 7*86400)))),
    }
    r = requests.get(URL, params=params, headers=HDR, timeout=15)
    d = r.json()
    return ((d.get('result') or {}).get('data')) or []


def save(rows, date):
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    keep = []
    if os.path.exists(OUT):
        for ln in open(OUT, encoding='utf-8', errors='ignore'):
            ln = ln.strip()
            if not ln: continue
            try:
                if json.loads(ln).get('date') != date: keep.append(ln)
            except Exception: continue
    with open(OUT, 'w', encoding='utf-8') as f:
        for ln in keep: f.write(ln + '\n')
        f.write(json.dumps({'date': date, 'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
                            'rows': rows}, ensure_ascii=False) + '\n')
    return len(keep) + 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--date', default='')
    ap.add_argument('--backfill', type=int, default=0)
    a = ap.parse_args()
    dates = [a.date] if a.date else ['']
    if a.backfill:
        from kline import kline_store as K
        d = K.load_store()
        alld = sorted({str(s.get('date'))[:10] for v in d.values() for s in (v.get('snaps') or [])})
        dates = alld[-a.backfill:]
    total = 0
    for dt in dates:
        rows = fetch(dt)
        if not rows:
            print('  %s: 0 条' % (dt or '最新')); continue
        real = str(rows[0].get('TRADE_DATE') or dt)[:10]
        n = save(rows, real)
        total += len(rows)
        print('  %s: %d 条（累计日数 %d）' % (real, len(rows), n))
    print('完成，本次 %d 条 -> %s' % (total, OUT))


if __name__ == '__main__':
    main()
