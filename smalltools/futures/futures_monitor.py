# -*- coding: utf-8 -*-
"""期货市场只读监控（辅助股票，不接实盘、不下单）。

用途：把期货端的价格与基差转成「对 A 股哪些板块有指向」的读数，供晨报/盘中判断用。
  · **股指期货基差**（IF/IH/IC/IM vs 沪深300/上证50/中证500/中证1000 现货）
    贴水扩大 → 机构对冲/看空情绪；升水 → 情绪偏强。
  · **商品主连涨跌**（铜/铝/螺纹/铁矿/原油/黄金/白银）→ 对应周期股的当日驱动。
  · 输出一行摘要 + 结构化 JSON，可被 `news/macro_sentinel` 或守护晨报直接拼进去。

数据源：新浪 `hq.sinajs.cn`（`nf_IF0` 等主连，免 key）。**只读**，不涉及任何交易接口。
用法：
    python smalltools/futures/futures_monitor.py            # 文本摘要
    python smalltools/futures/futures_monitor.py --json     # 结构化
    python smalltools/futures/futures_monitor.py --save     # 落 data/stats/futures_monitor.json
"""
import argparse
import json
import os
import sys
import time

import requests

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
sys.path.insert(0, ROOT)

SINA = 'https://hq.sinajs.cn/list=%s'
HDR = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://finance.sina.com.cn/'}

# 股指期货主连 → 现货指数（用本仓 kline_store 取现货收盘）
IDX_FUT = [
    ('nf_IF0', 'IF', 'sh000300', '沪深300'),
    ('nf_IH0', 'IH', 'sh000016', '上证50'),
    ('nf_IC0', 'IC', 'sh000905', '中证500'),
    ('nf_IM0', 'IM', 'sh000852', '中证1000'),
]
# 美股股指期货 / 富时A50（盘中看外盘情绪；A50 对次日 A 股开盘指向最强）
US_FUT = [
    ('hf_ES', '标普期货'),
    ('hf_NQ', '纳指期货'),
    ('hf_YM', '道指期货'),
    ('hf_CHA50CFD', '富时A50'),
]
# 商品主连 → (简称, 受益/受压板块)
COMM = [
    ('nf_CU0', '铜', '有色/电缆'),
    ('nf_AL0', '铝', '电解铝/有色'),
    ('nf_RB0', '螺纹钢', '钢铁/建材'),
    ('nf_I0', '铁矿石', '钢铁/矿山'),
    ('nf_SC0', '原油', '石化/油服'),
    ('nf_AU0', '黄金', '黄金股'),
    ('nf_AG0', '白银', '贵金属'),
]


def _fetch(codes):
    out = {}
    for c in codes:
        try:
            r = requests.get(SINA % c, timeout=8, headers=HDR)
            r.encoding = 'gbk'
            body = r.text.split('="', 1)[1].rsplit('"', 1)[0]
            if body:
                out[c] = body.split(',')
        except Exception:  # noqa: BLE001
            continue
    return out


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _parse(fields, hf=False):
    """兼容两种格式：
    · 商品：0=名称,1=时间,2=开,3=高,4=低,5=?,6=买,7=卖,8=最新,10=昨结
    · 股指：0=开,1=高,2=低,3=最新,7=结算,9=?,10=昨结
    返回 (last, prev)"""
    if not fields:
        return None, None
    if hf:                              # hf_*（外盘/商品 CFD）：0=最新, 7=昨结
        last = _f(fields[0])
        prev = _f(fields[7]) if len(fields) > 7 else None
    elif _f(fields[0]) is None:         # nf_ 商品：0=名称, 8=最新, 10=昨结
        last = _f(fields[8]) if len(fields) > 8 else None
        prev = _f(fields[10]) if len(fields) > 10 else None
    else:                               # 股指：首列是数字
        last = _f(fields[3]) if len(fields) > 3 else None
        prev = _f(fields[10]) if len(fields) > 10 else None
        if prev and last and not (0.8 < last / prev < 1.25):
            prev = None                 # 该字段不是昨结（如涨停价），放弃涨幅
    return last, prev


def spot_close(code):
    try:
        from kline import kline_store as K
        store = K.load_store_sanitized()[0] if hasattr(K, 'load_store_sanitized') else K.load_store()
        snaps = (store.get(code) or {}).get('snaps') or []
        if snaps:
            return float(snaps[-1].get('close') or 0) or None
    except Exception:  # noqa: BLE001
        pass
    return None


def collect():
    codes = [x[0] for x in IDX_FUT] + [x[0] for x in US_FUT] + [x[0] for x in COMM]
    q = _fetch(codes)
    res = {'ts': time.strftime('%Y-%m-%d %H:%M:%S'), 'index_fut': [], 'us_fut': [], 'commodity': []}

    for code, name, spot_code, spot_name in IDX_FUT:
        last, prev = _parse(q.get(code), hf=code.startswith("hf_"))
        spot = spot_close(spot_code)
        basis = (last / spot - 1.0) * 100 if (last and spot) else None
        res['index_fut'].append({
            'code': name, 'last': last, 'spot': spot, 'spot_name': spot_name,
            'basis_pct': round(basis, 2) if basis is not None else None,
            'chg_pct': round((last / prev - 1) * 100, 2) if (last and prev) else None,
        })

    for code, name in US_FUT:
        last, prev = _parse(q.get(code), hf=True)
        res['us_fut'].append({
            'code': name, 'last': last,
            'chg_pct': round((last / prev - 1) * 100, 2) if (last and prev) else None,
        })

    for code, name, sector in COMM:
        last, prev = _parse(q.get(code))
        res['commodity'].append({
            'code': name, 'last': last, 'sector': sector,
            'chg_pct': round((last / prev - 1) * 100, 2) if (last and prev) else None,
        })
    return res


def render(res):
    """一行摘要（给晨报/哨兵拼接）。"""
    parts = []
    for r in res['index_fut']:
        if r['basis_pct'] is None:
            continue
        tag = '贴水' if r['basis_pct'] < 0 else '升水'
        parts.append('%s%s%.2f%%' % (r['code'], tag, abs(r['basis_pct'])))
    seg1 = '｜'.join(parts) if parts else '基差 —'

    us = [r for r in res.get('us_fut') or [] if r['chg_pct'] is not None]
    seg_us = '｜'.join('%s%+.1f%%' % (r['code'], r['chg_pct']) for r in us) or '—'

    hot = [r for r in res['commodity'] if r['chg_pct'] is not None and abs(r['chg_pct']) >= 1.0]
    hot.sort(key=lambda x: -abs(x['chg_pct']))
    seg2 = '｜'.join('%s%+.1f%%→%s' % (r['code'], r['chg_pct'], r['sector']) for r in hot[:4]) or '商品 —'

    avg_basis = [r['basis_pct'] for r in res['index_fut'] if r['basis_pct'] is not None]
    if avg_basis:
        m = sum(avg_basis) / len(avg_basis)
        tone = '对冲情绪偏空' if m < -1.0 else ('情绪偏强' if m > 0.3 else '中性')
    else:
        tone = '—'
    return ['🧭 期货监控（只读）', '  股指 %s（%s）' % (seg1, tone),
            '  外盘 %s' % seg_us, '  商品 %s' % seg2]


def main():
    ap = argparse.ArgumentParser(description='期货市场只读监控（辅助股票）')
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--save', action='store_true')
    a = ap.parse_args()
    res = collect()
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        print('\n'.join(render(res)))
    if a.save:
        p = os.path.join(ROOT, 'data', 'stats', 'futures_monitor.json')
        os.makedirs(os.path.dirname(p), exist_ok=True)
        json.dump(res, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        print('已保存 ->', p)
    return 0


if __name__ == '__main__':
    sys.exit(main())
