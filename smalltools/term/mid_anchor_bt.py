# -*- coding: utf-8 -*-
"""中军=板块锚识别与验证（2026-11-28 任务1，独立只读脚本）。

口径：中军不是 MA 多头、不是简单连涨，而是板块锚：
连续大涨约一个月的板块龙头；市值不一定最大、盈利可以亏损；
它破位意味着整个板块要下跌。

步骤：
1. 主题映射复用 _sector_rotation_bt.THEMES，补传媒/农业/信创/电子元件关键词及代码覆盖。
2. 截至 asof 用 20 日日线识别锚：涨幅、log 价格斜率与 R2、上涨天数、单日脉冲限制，
   再按涨幅/斜率/成交额综合排名取每板块前 1~2 只（完全不用市值与 PE）。
3. 破位=跌破 MA10 或单日大跌 5 个百分点以上，10 日内去重，统计其后板块等权 5 日收益。
4. ABC反：_abc_wave 在创业板/科创50上的 A/B/C 浪（含 2026-07 已验证节点），
   在每个节点起点重新识别锚，比较锚涨幅与板块均值。
5. 龙头画像：用户示例票与识别出的锚；市值本地无字段，统一标注待补。
输出 data/_stats/mid_anchor_20261128.json
"""
from __future__ import print_function
import bisect
import io
import json
import math
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from util import bootstrap as _bs_path 
_bs_path.ensure_path()
from kline import kline_store as K 
from sector_rotation_bt import THEMES
try:
    from signals import abc_wave as _abc_wave 
except Exception:
    _abc_wave = None

OUT = os.path.join(ROOT, 'data', '_stats', 'mid_anchor_20261128.json')
ASOF = '2026-11-27'
SKIP = ('sh000', 'sz399', 'bj899', 'sh510', 'sz159', 'sh588')

EXTRA = {
    '传媒文化': ('传媒', '出版', '影视', '文化', '芒果', '华策', '分众', '读客'),
    '农业种业': ('米业', '种业', '农业', '粮油', '金健', '登海', '隆平'),
    '信创国产': ('华胜', '天成', '信创', '国产', '软件', '达梦', '诚迈', '麒麟', '龙芯'),
    '电子元件': ('京电子', '电子', '元件', '电路'),
}
BY_CODE = {
    'sh600410': '信创国产', 'sh600825': '传媒文化', 'sz300413': '传媒文化',
    'sz002579': '电子元件', 'sh600127': '农业种业',
}
EXAMPLES = [
    ('sh600410', '华胜天成'), ('sz300413', '芒果传媒/芒果超媒'),
    ('sh600825', '新华传媒'), ('sz002579', '中京电子'), ('sh600127', '金健米业'),
]


def sector_of(code, name):
    if code in BY_CODE:
        return BY_CODE[code]
    for t, kws in list(THEMES.items()) + list(EXTRA.items()):
        if any(k in name for k in kws):
            return t
    return ''


def preload(st):
    out = {}
    for code, e in st.items():
        if code.startswith(SKIP):
            continue
        rows = [x for x in (e.get('snaps') or []) if float(x.get('close') or 0) > 0]
        if len(rows) < 60:
            continue
        out[code] = {'name': e.get('name') or code, 'snaps': rows,
                     'dates': [str(x['date']) for x in rows]}
    return out


def build(pre, asof):
    buckets = {}
    for code, d in pre.items():
        k = bisect.bisect_right(d['dates'], asof)
        if k < 60:
            continue
        snaps = d['snaps'][:k]
        sec = sector_of(code, d['name'])
        if not sec:
            continue
        c = [float(s['close']) for s in snaps]
        v = [float(s.get('volume') or 0) for s in snaps]
        seg = c[-21:]
        n = len(seg)
        xs = list(range(n))
        ys = [math.log(x) for x in seg]
        mx = sum(xs) / n
        my = sum(ys) / n
        sxx = sum((x - mx) ** 2 for x in xs)
        sxy = sum((xs[i] - mx) * (ys[i] - my) for i in range(n))
        syy = sum((y - my) ** 2 for y in ys)
        slope = (sxy / sxx * 100) if sxx else 0.0
        r2 = (sxy * sxy / (sxx * syy)) if sxx and syy else 0.0
        up = sum(1 for i in range(-20, 0) if c[i] > c[i - 1])
        mxday = max(abs(c[i] / c[i - 1] - 1) * 100 for i in range(-20, 0))
        m = {'code': code, 'name': d['name'], 'sector': sec, 'snaps': snaps, 'c': c,
             'chg20': (c[-1] / c[-21] - 1) * 100, 'slope': slope, 'r2': r2,
             'up': up, 'maxday': mxday, 'amt': sum(v[-20:]) * c[-1]}
        buckets.setdefault(sec, []).append(m)
    return buckets


def identify(buckets, top=2):
    anchors = []
    for sec, arr in buckets.items():
        if len(arr) < 6:
            continue
        ok = [m for m in arr if m['chg20'] >= 8 and m['slope'] >= 0.20
              and m['r2'] >= 0.35 and m['up'] >= 10
              and (m['chg20'] - m['maxday']) >= 6]
        if not ok:
            continue
        by_chg = sorted(ok, key=lambda m: -m['chg20'])
        by_amt = sorted(ok, key=lambda m: -m['amt'])
        by_slope = sorted(ok, key=lambda m: -m['slope'])
        for i, m in enumerate(by_amt):
            m['amt_rank'] = i + 1
        for i, m in enumerate(by_chg):
            m['chg20_rank'] = i + 1
        for m in ok:
            m['score'] = (0.45 * m['chg20_rank'] + 0.30 * m['amt_rank']
                          + 0.25 * (by_slope.index(m) + 1))
        anchors.extend(sorted(ok, key=lambda m: m['score'])[:top])
    return anchors


def dmap_of(d):
    dm = {}
    for s in d['snaps']:
        dm[str(s['date'])] = float(s['close'])
    return (sorted(dm.keys()), dm)


def ret_between(pair, d0, d1):
    keys, dm = pair
    i = bisect.bisect_right(keys, d0) - 1
    j = bisect.bisect_right(keys, d1) - 1
    if i < 0 or j < 0 or dm[keys[i]] <= 0:
        return None
    return dm[keys[j]] / dm[keys[i]] - 1


def break_events(m):
    c = m['c']
    ev = []
    start = max(60, len(c) - 730)
    for i in range(start, len(c) - 6):
        ma = sum(c[i - 9:i + 1]) / 10.0
        pma = sum(c[i - 10:i]) / 10.0
        prior_up = (c[i - 1] / c[i - 22] - 1) * 100 >= 8
        brk = (c[i] < ma and c[i - 1] >= pma) or ((c[i] / c[i - 1] - 1) * 100 <= -5.0)
        if brk and prior_up and (not ev or i - ev[-1] >= 10):
            ev.append(i)
    return ev


def break_check(anchor, buckets):
    sec = anchor['sector']
    peers = buckets.get(sec, [])
    if len(peers) < 3:
        return {'n': 0, '破位后板块5日跌幅': None}
    dmaps = [dmap_of(p) for p in peers]
    own_dm = dmap_of(anchor)
    cal = [str(s['date']) for s in anchor['snaps']]
    sec_rets, own_rets = [], []
    for i in break_events(anchor):
        if i + 5 >= len(cal):
            continue
        d0, d1 = cal[i], cal[i + 5]
        vals = [x for x in (ret_between(dm, d0, d1) for dm in dmaps) if x is not None]
        own = ret_between(own_dm, d0, d1)
        if len(vals) >= 3 and own is not None:
            sec_rets.append(sum(vals) / len(vals))
            own_rets.append(own)
    n = len(sec_rets)
    return {'n': n,
            '破位后板块5日跌幅': round(sum(sec_rets) / n * 100, 2) if n else None,
            '板块下跌概率': round(100.0 * sum(1 for x in sec_rets if x < 0) / n, 1) if n else None,
            '中军自身5日': round(sum(own_rets) / n * 100, 2) if n else None}

def abc_nodes(st, asof):
    """全数据驱动：近2年 sh000001/sh000688 的 B反起点及后续1/2/3波反弹高点。

    B反起点 = 自阶段高点连续下跌 >= 10个百分点后，首根放量长阳：
      日涨幅>=2、量比(近5日均量)>=1.5、收盘站回MA5、最近3日不创新低。
    指数量比远较个股平滑，严格1.5倍近2年零命中 -> 自动降级1.2倍并在节点标 vol_tier。
    B反节点 = 起点至第1波反弹高点；A反 = 第2波高点；C反 = 第3波高点。
    """
    out = []
    begin = '2024-11-27'
    for vol_thr in (1.5, 1.2):
        tier = 'strict_1.5' if vol_thr == 1.5 else 'fallback_1.2'
        out = []
        for code, label in (('sh000001', '上证'), ('sh000688', '科创50')):
            e = st.get(code)
            if not e:
                continue
            rows = [s for s in (e.get('snaps') or [])
                    if begin <= str(s.get('date') or '') <= asof
                    and float(s.get('close') or 0) > 0]
            if len(rows) < 150:
                continue
            d = [str(s['date']) for s in rows]
            c = [float(s['close']) for s in rows]
            h = [float(s['high']) for s in rows]
            l = [float(s['low']) for s in rows]
            v = [float(s.get('volume') or 0) for s in rows]
            starts = []
            peak_i = 0
            for i in range(60, len(rows) - 3):
                if c[i] >= c[peak_i]:
                    peak_i = i
                    continue
                if c[i] > c[peak_i] * 0.90 or i - peak_i < 5:
                    continue
                v5 = sum(v[i - 5:i]) / 5.0
                chg = (c[i] / c[i - 1] - 1) * 100
                ma5 = sum(c[i - 4:i + 1]) / 5.0
                no_low = min(l[max(0, i - 2):i + 1]) >= min(l[peak_i:i + 1]) * 0.995
                if chg >= 2.0 and v5 > 0 and v[i] / v5 >= vol_thr and c[i] > ma5 and no_low:
                    if not starts or i - starts[-1] >= 20:
                        starts.append(i)
            def next_high(a_idx):
                best = a_idx
                for j in range(a_idx + 1, min(len(rows), a_idx + 61)):
                    if c[j] <= c[best] * 0.95 and j - best >= 3:
                        return best
                    if h[j] > h[best]:
                        best = j
                return None

            def next_low(a_idx):
                low_i = a_idx
                for j in range(a_idx + 1, min(len(rows), a_idx + 31)):
                    if c[j] >= c[low_i] * 1.05 and j - low_i >= 2:
                        return low_i
                    if l[j] < l[low_i]:
                        low_i = j
                return None

            for si in starts:
                waves = []
                hi = next_high(si)
                if hi is None:
                    continue
                waves.append((d[si], d[hi]))
                li = next_low(hi)
                h2 = next_high(li) if li is not None else None
                if li is not None and h2 is not None:
                    waves.append((d[li], d[h2]))
                l2 = next_low(h2) if h2 is not None else None
                h3 = next_high(l2) if l2 is not None else None
                if l2 is not None and h3 is not None:
                    waves.append((d[l2], d[h3]))
                waves = [(a, b) for a, b in waves if a < b]
                names = [('B反(首波)', 'B'), ('A反(次波)', 'A'), ('C反(三波)', 'C')]
                for k, (sdate, edate) in enumerate(waves[:3]):
                    nm, wv = names[k]
                    out.append({'label': label + ' ' + nm, 'wave': wv,
                                'start': sdate, 'end': edate, 'index': label,
                                'vol_tier': tier,
                                'trigger': '连跌10个百分点后放量长阳 ' + d[si]})
        if out:
            break
    seen = set()
    uniq = []
    for nd in out:
        key = (nd['index'], nd['start'], nd['end'])
        if key not in seen:
            seen.add(key)
            uniq.append(nd)
    uniq.sort(key=lambda n: n['start'])
    return uniq[-12:]


def node_check(node, pre):
    b0 = build(pre, node['start'])
    b1 = build(pre, node['end'])
    anchors = identify(b0, top=2)
    rows = []
    for a in anchors:
        sec = a['sector']
        peers = b1.get(sec, [])
        if len(peers) < 3:
            continue
        peer = next((p for p in peers if p['code'] == a['code']), None)
        if peer is None:
            continue
        aret = ret_between(dmap_of(peer), node['start'], node['end'])
        srets = [x for x in (ret_between(dmap_of(p), node['start'], node['end'])
                             for p in peers) if x is not None]
        if aret is None or not srets:
            continue
        sm = sum(srets) / len(srets)
        rows.append({'code': a['code'], 'name': a['name'], 'sector': sec,
                     'anchor_ret': round(aret * 100, 2),
                     'sector_ret': round(sm * 100, 2),
                     'excess': round((aret - sm) * 100, 2),
                     'rank': 1 + sum(1 for x in srets if x > aret)})
    n = len(rows)
    res = dict(node)
    res.update({'anchor_n': n,
                'avg_excess': round(sum(r['excess'] for r in rows) / n, 2) if n else None,
                'win_rate': round(100.0 * sum(1 for r in rows if r['excess'] > 0) / n, 1) if n else None,
                'detail': rows})
    return res


def profile(code, label, pre, b, anchors):
    d = pre.get(code)
    if d is None:
        return {'code': code, 'name': label, 'status': '待补（kline_store 无此票）',
                '市值': '待补', '所在板块': BY_CODE.get(code, '待补')}
    m = next((x for arr in b.values() for x in arr if x['code'] == code), None)
    if m is None:
        return {'code': code, 'name': d['name'], 'status': '待补（无60根以上日线或未映射板块）',
                '市值': '待补', '所在板块': BY_CODE.get(code, '待补')}
    am = next((a for a in anchors if a['code'] == code), None)
    reasons = []
    if m['chg20'] >= 8:
        reasons.append('20日涨幅达标')
    if m['slope'] >= 0.20 and m['r2'] >= 0.35:
        reasons.append('斜率稳定')
    if m['up'] >= 10:
        reasons.append('连续上行')
    if m.get('amt_rank', 99) <= 3:
        reasons.append('成交额前列')
    if (m['chg20'] - m['maxday']) < 6:
        reasons.append('单日脉冲占比过高')
    return {'code': code, 'name': d['name'], '市值': '待补',
            '所在板块': m['sector'], 'chg20': round(m['chg20'], 2),
            '板块内涨幅排名': m.get('chg20_rank', '未入锚'), '成交额排名': m.get('amt_rank', '未入锚'),
            '符合板块锚': bool(am), '判据': reasons or ['不满足20日持续上行']}


def run():
    st = K.load_store()
    pre = preload(st)
    b = build(pre, ASOF)
    anchors = identify(b, top=2)
    print('识别中军', len(anchors), '只：')
    lst = []
    for a in anchors:
        chk = break_check(a, b)
        row = {'code': a['code'], 'name': a['name'], 'sector': a['sector'],
               'chg20': round(a['chg20'], 2), 'slope': round(a['slope'], 3),
               'amount_rank': a['amt_rank'], 'r2': round(a['r2'], 2),
               'up_days': a['up'], 'chg20_rank': a['chg20_rank']}
        row.update(chk)
        lst.append(row)
        print(f"  {a['sector']} {a['name']} {a['code']} 20日{row['chg20']:+.1f} 额排名{a['amt_rank']} 破位后板块5日{row['破位后板块5日跌幅']} n={chk['n']}")
    waves = [node_check(nd, pre) for nd in abc_nodes(st, ASOF)]
    print('ABC节点', len(waves), '个：')
    for w in waves:
        print(f"  {w['label']} {w['start']}至{w['end']} 锚{w['anchor_n']}只 平均超额{w['avg_excess']} 胜率{w['win_rate']}")
    prof = [profile(c, n, pre, b, anchors) for c, n in EXAMPLES]
    for a in anchors[:8]:
        prof.append(profile(a['code'], a['name'], pre, b, anchors))
    doc = {
        'ts': time.time(), 'asof': ASOF,
        '识别的中军列表': lst,
        'ABC反验证': waves,
        '龙头画像': prof,
        'note': ('中军=板块锚：20日持续上行(涨幅/斜率/R2/上涨天数)+成交额前列，不用市值PE；'
                 '破位=跌破MA10或单日跌5个百分点，破位后板块5日跌幅为负代表板块跟跌。'
                 'ABC节点全数据驱动：近2年上证/科创50连跌10个百分点后首根放量长阳(涨2个百分点+量比阈值+站回MA5+三天不新低)=B反起点，'
                 '量比先试1.5倍，指数量能平滑近2年零命中则自动降级1.2倍(节点vol_tier标注)；'
                 '其后第1/2/3波反弹高点分别记B反/A反/C反；每节点起点重识别锚并比较区间涨幅对板块等权均值的超额；'
                 '市值本地 kline_store/holder/em_perf 均无字段，统一标注待补。'
                 '示例票华胜天成sh600410、新华传媒sh600825不在 kline_store。'),
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(doc, io.open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('落盘', OUT)


if __name__ == '__main__':
    run()
