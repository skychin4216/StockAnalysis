# -*- coding: utf-8 -*-
"""从 QMT 本地 60s DAT 导入全池分钟历史（不依赖外网 / QMT API）。

## 背景（2026-12-23）
`D:/QMT/datadir/{SH,SZ}/60/*.DAT` 存有全池 1 分钟 OHLCV（SH 2581 只、SZ 62 只），
比 QMT `get_market_data2(period='1m')` 盘后取数稳定（`_fetch_minute_history` 全天 n=0）。
格式与 86400 DAT 一致：8 字节头 + 64 字节/根，`<5i` = [t, o, h, l, c]（×0.001），
off+24 = volume（股）。**时间戳校准**：`datetime(1970,1,1) + timedelta(seconds=t + 8*3600)`
得北京时间（旧 `bars_minute` 用 1970-01-02 + 8h，日期整体多算 1 天，把 12-17/18 记成 12-18/19）。

输出与 QMT API 补数共用 `data/minute_history/YYYYMMDD.json`：
  {"date": "YYYYMMDD", "ts": ..., "bars": {"600000.SH": [{"t":"YYYYMMDDHHMM00","o":...,...}]}}
按 (code, t) 去重合并，不动已有 QMT API 导出的分钟根。

用法：
  python smalltools/qmt/qmt_minute_dat_import.py --probe 588170
  python smalltools/qmt/qmt_minute_dat_import.py --all
"""
import argparse
import collections
import datetime
import glob
import json
import os
import struct
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, 'smalltools')
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    from util import bootstrap as _bs
    QMT_HOME = _bs.qmt_root()
except Exception:  # noqa: BLE001
    QMT_HOME = r'D:\QMT'
DAT_ROOT = os.path.join(QMT_HOME, 'datadir')
# 2026-12-28：支持 5m DAT（300 目录）→ data/minute_history_5m/，与 1m 物理隔离
PERIOD = '1m'
PERIOD_DIR = {'1m': '60', '5m': '300'}
HIST = os.path.join(ROOT, 'data', 'minute_history')
EPOCH = datetime.datetime(1970, 1, 1)
TZ8 = 8 * 3600


def parse_minute_dat(code, mkt=None):
    """code 可为 588170 / sh588170 / 588170.SH。返回 [(day, hhmm, o,h,l,c,v)]。"""
    s = str(code or '').lower()
    digits = ''.join(ch for ch in s if ch.isdigit())[-6:]
    if len(digits) != 6:
        return []
    if mkt is None:
        if s.startswith('sh') or s.endswith('.sh'):
            mkt = 'SH'
        elif s.startswith('sz') or s.endswith('.sz'):
            mkt = 'SZ'
        elif s.startswith('bj') or s.endswith('.bj'):
            mkt = 'BJ'
        else:
            mkt = 'SH' if digits[0] in '569' else ('BJ' if digits[0] in '48' else 'SZ')
    p = os.path.join(DAT_ROOT, mkt, PERIOD_DIR[PERIOD], digits + '.DAT')
    if not os.path.isfile(p):
        return []
    with open(p, 'rb') as f:
        d = f.read()
    n = (len(d) - 8) // 64
    out = []
    for i in range(n):
        t, o, h, l, c = struct.unpack_from('<5i', d, 8 + i * 64)
        v = struct.unpack_from('<i', d, 8 + i * 64 + 24)[0]
        if v <= 0 or c <= 0:
            continue
        dt = EPOCH + datetime.timedelta(seconds=t + TZ8)
        hhmm = dt.hour * 100 + dt.minute
        if 930 <= hhmm <= 1500:
            out.append((dt.strftime('%Y%m%d'), hhmm, o / 1000.0, h / 1000.0,
                        l / 1000.0, c / 1000.0, float(v)))
    return sorted(out, key=lambda x: (x[0], x[1]))


def _sym(digits, mkt):
    return digits + '.' + mkt


def import_all(min_bars_per_day=100):
    """合并全部 60s DAT → data/minute_history/YYYYMMDD.json；返回统计。"""
    os.makedirs(HIST, exist_ok=True)
    by_day = collections.defaultdict(lambda: collections.defaultdict(dict))
    files = 0
    for mkt in ('SH', 'SZ', 'BJ'):
        for p in sorted(glob.glob(os.path.join(DAT_ROOT, mkt, PERIOD_DIR[PERIOD], '*.DAT'))):
            digits = os.path.basename(p).split('.')[0]
            if len(digits) != 6:
                continue
            rows = parse_minute_dat(digits, mkt)
            if not rows:
                continue
            files += 1
            sym = _sym(digits, mkt)
            for day, hhmm, o, h, l, c, v in rows:
                ts = '%s%04d00' % (day, hhmm)
                by_day[day][sym][ts] = {'t': ts, 'o': o, 'h': h, 'l': l, 'c': c, 'v': v}
    written = {}
    for day, syms in sorted(by_day.items()):
        fp = os.path.join(HIST, day + '.json')
        doc = {'date': day, 'ts': time.time(), 'bars': {}}
        if os.path.isfile(fp):
            try:
                doc = json.load(open(fp, encoding='utf-8')) or doc
            except Exception:  # noqa: BLE001
                pass
        bars = doc.setdefault('bars', {})
        added = 0
        for sym, seq in syms.items():
            cur = bars.get(sym) or []
            have = {r['t'] for r in cur}
            new = [r for k, r in sorted(seq.items()) if k not in have]
            if new:
                cur.extend(new)
                cur.sort(key=lambda r: r['t'])
                bars[sym] = cur
                added += len(new)
        # 只保留有效根数≥阈值的票（与 QMT API 补数同口径）
        bars = {k: v for k, v in bars.items() if len(v) >= min_bars_per_day}
        doc['bars'] = bars
        tmp = fp + '.tmp'
        json.dump(doc, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False)
        os.replace(tmp, fp)
        written[day] = {'codes': len(bars), 'bars': sum(len(v) for v in bars.values()), 'added': added}
    return {'files': files, 'days': len(written), 'by_day': written,
            'total_codes': sum(x['codes'] for x in written.values()),
            'total_bars': sum(x['bars'] for x in written.values())}


def import_codes(codes, min_bars_per_day=100):
    """只导入指定代码的 60s DAT（避免全池 --all 的数百个文件 IO）。"""
    os.makedirs(HIST, exist_ok=True)
    by_day = collections.defaultdict(lambda: collections.defaultdict(dict))
    for raw in codes:
        s = str(raw or '').strip().lower()
        digits = ''.join(ch for ch in s if ch.isdigit())[-6:]
        if len(digits) != 6:
            continue
        if s.startswith('sh') or s.endswith('.sh'):
            mkt = 'SH'
        elif s.startswith('sz') or s.endswith('.sz'):
            mkt = 'SZ'
        else:
            mkt = 'SH' if digits[0] in '569' else ('BJ' if digits[0] in '48' else 'SZ')
        rows = parse_minute_dat(digits, mkt)
        sym = _sym(digits, mkt)
        for day, hhmm, o, h, l, c, v in rows:
            ts = '%s%04d00' % (day, hhmm)
            by_day[day][sym][ts] = {'t': ts, 'o': o, 'h': h, 'l': l, 'c': c, 'v': v}
    written = {}
    for day, syms in sorted(by_day.items()):
        fp = os.path.join(HIST, day + '.json')
        doc = {'date': day, 'ts': time.time(), 'bars': {}}
        if os.path.isfile(fp):
            try:
                doc = json.load(open(fp, encoding='utf-8')) or doc
            except Exception:
                pass
        bars = doc.setdefault('bars', {})
        added = 0
        for sym, seq in syms.items():
            cur = bars.get(sym) or []
            have = {r['t'] for r in cur}
            new = [r for k, r in sorted(seq.items()) if k not in have]
            if new:
                cur.extend(new)
                cur.sort(key=lambda r: r['t'])
                bars[sym] = cur
                added += len(new)
        doc['bars'] = {k: v for k, v in bars.items() if len(v) >= min_bars_per_day}
        tmp = fp + '.tmp'
        json.dump(doc, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False)
        os.replace(tmp, fp)
        written[day] = {'codes': len(doc['bars']), 'bars': sum(len(v) for v in doc['bars'].values()),
                        'added': added}
    return {'codes': len(codes), 'days': len(written), 'by_day': written,
            'total_bars': sum(x['bars'] for x in written.values())}


def import_export(min_bars_per_day=100):
    """把 QMT 实时导出 minute_export.json 合并进 minute_history（补当日持仓/池票）。"""
    fp = os.path.join(ROOT, 'data', 'qmt_bridge', 'minute_export.json')
    doc_in = json.load(open(fp, encoding='utf-8')) or {}
    by_day = collections.defaultdict(lambda: collections.defaultdict(dict))
    for sym, arr in (doc_in.get('bars') or {}).items():
        for r in arr or []:
            ts = str(r.get('t') or '')
            if len(ts) < 12:
                continue
            day = ts[:8]
            k = day + ts[8:12] + '00'
            by_day[day][sym][k] = {'t': k, 'o': float(r['o']), 'h': float(r['h']),
                                   'l': float(r['l']), 'c': float(r['c']), 'v': float(r['v'])}
    out = {}
    for day, syms in by_day.items():
        p = os.path.join(HIST, day + '.json')
        doc = {'date': day, 'ts': time.time(), 'bars': {}}
        if os.path.isfile(p):
            try:
                doc = json.load(open(p, encoding='utf-8')) or doc
            except Exception:  # noqa: BLE001
                pass
        bars = doc.setdefault('bars', {})
        added = 0
        for sym, seq in syms.items():
            cur = bars.get(sym) or []
            have = {r['t'] for r in cur}
            new = [r for k, r in sorted(seq.items()) if k not in have]
            if new:
                cur.extend(new)
                cur.sort(key=lambda r: r['t'])
                bars[sym] = cur
                added += len(new)
        doc['bars'] = {k: v for k, v in bars.items() if len(v) >= min_bars_per_day}
        tmp = p + '.tmp'
        json.dump(doc, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False)
        os.replace(tmp, p)
        out[day] = {'codes': len(doc['bars']), 'added': added}
    return out


def main():
    global PERIOD, HIST
    ap = argparse.ArgumentParser()
    ap.add_argument('--period', choices=('1m', '5m'), default='1m', help='DAT 周期，默认 1m(60)；5m(300)→minute_history_5m')
    ap.add_argument('--probe', help='探单一只 DAT')
    ap.add_argument('--all', action='store_true', help='导入全部 DAT 到对应分钟目录')
    ap.add_argument('--codes', help='只导入指定代码（逗号分隔，如 588170,002123）')
    ap.add_argument('--from-export', action='store_true', help='合并 QMT minute_export.json 当日分钟')
    ap.add_argument('--min-bars', type=int, default=None)
    a = ap.parse_args()
    PERIOD = a.period
    HIST = os.path.join(ROOT, 'data', 'minute_history' if PERIOD == '1m' else 'minute_history_5m')
    if a.min_bars is None:
        a.min_bars = 100 if PERIOD == '1m' else 30
    if a.codes:
        res = import_codes([x.strip() for x in a.codes.split(',') if x.strip()], a.min_bars)
        print('codes', res['codes'], 'days', res['days'], 'bars', res['total_bars'])
        for d, x in sorted(res['by_day'].items()):
            print(' ', d, 'codes=%d bars=%d added=%d' % (x['codes'], x['bars'], x['added']))
        return
    if a.from_export:
        print(json.dumps(import_export(a.min_bars), ensure_ascii=False, indent=1))
        return
    if a.probe:
        rows = parse_minute_dat(a.probe)
        days = collections.Counter(r[0] for r in rows)
        print(a.probe, 'bars', len(rows), 'days', dict(sorted(days.items())))
        if rows:
            print('  first', rows[0], 'last', rows[-1])
        return
    res = import_all(min_bars_per_day=a.min_bars)
    print('DAT files', res['files'], 'days', res['days'],
          'code-days', res['total_codes'], 'bars', res['total_bars'])
    for d, x in sorted(res['by_day'].items()):
        print(' ', d, 'codes=%d bars=%d added=%d' % (x['codes'], x['bars'], x['added']))


if __name__ == '__main__':
    main()
