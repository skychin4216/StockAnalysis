# -*- coding: utf-8 -*-
"""WBO 短线「大盘/板块 环境闸」组合级 A/B（2026-12-15）。

## 背景

`smalltools/bt/loss_attribution.py`（141 锚点 / 599 笔）归因结论：
「选到跌的票」是**多因素叠加**，且**四大指数方向几乎没有区分度**（down vs up 仅 +2.6pp）：

| 维度 | 区分度（胜率差） |
|---|---|
| 上证 20 日涨幅（<-10% vs >10%） | **+29.3pp** |
| 板块 20 日涨幅（行业口径） | +24.4pp |
| 个股 pos60（极低 vs 贴顶） | +22.7pp |
| 板块成分 20 日涨幅（全覆盖口径） | +19.6pp |
| 大盘三态（跌透 vs 强势） | +16.9pp |
| 四大指数方向（down vs up） | +2.6pp |

即：**不是「指数涨不涨」，而是「涨了多少 / 个股被推到了多高的位置」**。

## 但贴顶闸在组合口径是负增量

`smalltools/wbo/wbo_pos60_gate_prod_bt.py`（921 锚点 / 4232 候选 / 2008-2026）：
硬否决贴顶票 → 轮均 fwd5 **−0.113pp**（剔掉的票由排序更靠后的票补位，补位票更差）；
只标注扣分 → 轮均 +0.012pp、兑现≥3% −1.4pp。**追高不是可修的闸门**。

## 本脚本改验「环境闸」

用同一批候选，验证「大盘/板块过热时**整轮不新开仓**」：

| 档位 | 规则 |
|---|---|
| base | 生产现状（无额外闸） |
| mkt_strong_off | 大盘三态=强势 时整轮空仓 |
| mkt20_hot10 / hot5 | 上证 20 日涨幅 > +10% / +5% 时整轮空仓 |
| sec20_hot10 / hot5 | 板块成分 20 日涨幅 > +10% / +5% 时整轮空仓 |
| sec_or_mkt_hot | 板块 >10% 或 上证 >10% 时整轮空仓 |
| pos_only_ref | 只剔贴顶票（对照：逐票剔 vs 整轮空仓） |

**关键口径**：空仓轮 **计 0 收益（持币）**，不剔除该锚点 —— 这才是「不开仓」的真实含义。

用法：
    python smalltools/wbo/wbo_market_board_gate_bt.py
产物：data/stats/wbo_market_board_gate_bt.json
"""
from __future__ import print_function
import argparse
import json
import os
import statistics
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import kline.kline_store as KS                # noqa: E402
from bt import loss_attribution as LA          # noqa: E402

SRC = os.path.join(_ROOT, 'data', 'stats', 'wbo_pos60_gate_prod_bt.json')
OUT = os.path.join(_ROOT, 'data', 'stats', 'wbo_market_board_gate_bt.json')


def _stat(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return {'n': 0, 'mean': 0.0, 'win_pct': 0.0, 'pf': 0.0}
    g = sum(x for x in xs if x > 0)
    l = -sum(x for x in xs if x < 0)
    return {'n': len(xs), 'mean': round(sum(xs) / len(xs), 3),
            'win_pct': round(100.0 * sum(1 for x in xs if x > 0) / len(xs), 1),
            'pf': round(g / l, 2) if l > 0 else 99.9}


def build_context(rows):
    """给每笔候选补：大盘三态 / 上证20日 / 板块成分20日（全部只看 asof 当天及之前）。"""
    store = KS.load_store()
    ctx = LA.Ctx(store)
    anchors = sorted({r['asof'] for r in rows})
    mkt_cache = {}
    for a in anchors:
        label, chg20, _p60 = ctx.mkt_state(a)
        mkt_cache[a] = {'mkt': label, 'mkt20': chg20}
    board_cache = {}
    for r in rows:
        key = (r['code'], r['asof'])
        if key in board_cache:
            continue
        bret, boards = ctx.board_ret20(r['code'], r['asof'], 20)
        board_cache[key] = (bret, boards)
    for r in rows:
        m = mkt_cache.get(r['asof']) or {}
        r['mkt'] = m.get('mkt') or 'NA'
        r['mkt20'] = m.get('mkt20')
        bret, boards = board_cache.get((r['code'], r['asof']), (None, []))
        r['sec20_board'] = bret
        r['sec_board_n'] = len(boards)
        # 峰值优先止盈收益：持有期内最高涨幅 ≥ T 则按 T 成交（模拟移动止盈），
        # 否则按到期收盘。短线链的真实优势在盘中峰值（§187：收盘正确率 39.8%
        # 但峰值合格率 96.1%），只用「死拿收盘」评价会系统性低估。
        pk, fw = r.get('peak5'), r.get('fwd5')
        for t in (1, 2, 3, 5):
            r['ret_t%d' % t] = (t if (pk is not None and pk >= t) else fw)
    return rows, anchors


MODES = {
    # name: (说明, 整轮空仓判定, 逐票剔除判定)
    'base':              ('生产现状', lambda r: False, lambda r: False),
    'mkt_strong_off':    ('大盘强势→整轮空仓', lambda r: r['mkt'] == '强势', lambda r: False),
    'mkt20_hot10':       ('上证20日>+10%→整轮空仓', lambda r: (r['mkt20'] or 0) > 10, lambda r: False),
    'mkt20_hot5':        ('上证20日>+5%→整轮空仓', lambda r: (r['mkt20'] or 0) > 5, lambda r: False),
    'sec20_hot10':       ('板块成分20日>+10%→整轮空仓', lambda r: (r['sec20_board'] or 0) > 10, lambda r: False),
    'sec20_hot5':        ('板块成分20日>+5%→整轮空仓', lambda r: (r['sec20_board'] or 0) > 5, lambda r: False),
    'sec_or_mkt_hot10':  ('板块>10% 或 上证>10%→整轮空仓',
                          lambda r: (r['sec20_board'] or 0) > 10 or (r['mkt20'] or 0) > 10,
                          lambda r: False),
    'sec_hot10_or_pos':  ('板块>10%整轮空仓 + 逐票剔贴顶',
                          lambda r: (r['sec20_board'] or 0) > 10, lambda r: bool(r.get('p60_flag'))),
    'pos_only_ref':      ('只逐票剔贴顶（对照）', lambda r: False, lambda r: bool(r.get('p60_flag'))),
}

# ── 排序加权档位（不删票，只改排序位次）────────────────────────────
# 依据：两个独立口径都指向「冷板块 / 低位置」的票更好
#   · 组合级候选：板块成分20日 <-10% → PF1.24 / 胜 55.8%（最热段 PF0.98~1.10）
#   · 引擎台账短线：板块20日 冷 52.9% vs 热 29.9%（+23.0pp）
# 筛除式闸门已证伪（剔贴顶 −0.119pp、空仓热市场 −0.20~−0.41pp），故改测加权。
RANK_MODES = {
    'rank_cold_sec10':   ('冷板块(+10：板块成分20日<0)',
                           lambda r: 10 if (r['sec20_board'] or 0) < 0 else 0),
    'rank_cold_sec5':    ('冷板块(+5：板块成分20日<-5)',
                           lambda r: 5 if (r['sec20_board'] or 0) < -5 else 0),
    'rank_low_pos10':    ('低位置(+10：信号日区间pos60<30)',
                           lambda r: 10 if (r.get('p60_sig') or 100) < 30 else 0),
    'rank_cold_sec_lowpos': ('冷板块+低位置各+10',
                              lambda r: (10 if (r['sec20_board'] or 0) < 0 else 0) +
                                        (10 if (r.get('p60_sig') or 100) < 30 else 0)),
    'rank_hot_sec_penalty': ('热板块(−10：板块成分20日>+10%)',
                              lambda r: -10 if (r['sec20_board'] or 0) > 10 else 0),
}


def eval_mode(cands, anchors, mode, top=5, retkey='fwd5'):
    spec = MODES[mode]
    per_anchor, trades, empty_rounds = [], [], 0
    for asof in anchors:
        cs = [r for r in cands if r['asof'] == asof]
        if spec[1](cs[0] if cs else {'mkt': 'NA', 'mkt20': None, 'sec20_board': None}):
            # 整轮空仓：持币，收益 0（不剔除该锚点）
            empty_rounds += 1
            per_anchor.append(0.0)
            continue
        keep = [r for r in cs if not spec[2](r)]
        keep.sort(key=lambda r: (-(r['score'] - (15 if r.get('chase_hit') else 0)),
                                  r.get('code') or ''))
        sel = keep[:top]
        if not sel:
            empty_rounds += 1
            per_anchor.append(0.0)
            continue
        rs = [r[retkey] for r in sel if r.get(retkey) is not None]
        if not rs:
            empty_rounds += 1
            per_anchor.append(0.0)
            continue
        per_anchor.append(sum(rs) / len(rs))
        trades.extend(sel)
    port = {
        'anchors': len(per_anchor),
        'empty_rounds': empty_rounds,
        'empty_pct': round(100.0 * empty_rounds / max(1, len(per_anchor)), 1),
        'anchor_mean': round(sum(per_anchor) / len(per_anchor), 4) if per_anchor else None,
        'anchor_win_pct': round(100.0 * sum(1 for x in per_anchor if x > 0) / len(per_anchor), 1)
                          if per_anchor else None,
        'trade_fwd5': _stat([r[retkey] for r in trades]),
        'retkey': retkey,
        'cash3_pct': round(100.0 * sum(1 for r in trades
                                       if r.get('peak5') is not None and r['peak5'] >= 3)
                           / max(1, len(trades)), 1),
    }
    return port, trades


def eval_rank(cands, anchors, mode, top=5, retkey='fwd5'):
    """排序加权档位：不删票，只在分数上加权后重排（与生产 sort 口径一致）。"""
    bonus = RANK_MODES[mode][1]
    per_anchor, trades = [], []
    for asof in anchors:
        cs = [r for r in cands if r['asof'] == asof]
        scored = [(r['score'] - (15 if r.get('chase_hit') else 0) + bonus(r), r) for r in cs]
        scored.sort(key=lambda x: (-x[0], x[1].get('code') or ''))
        sel = [r for _, r in scored[:top]]
        rs = [r[retkey] for r in sel if r.get(retkey) is not None]
        if not rs:
            per_anchor.append(0.0)
            continue
        per_anchor.append(sum(rs) / len(rs))
        trades.extend(sel)
    return {
        'anchors': len(per_anchor),
        'empty_rounds': sum(1 for x in per_anchor if x == 0.0),
        'anchor_mean': round(sum(per_anchor) / len(per_anchor), 4) if per_anchor else None,
        'anchor_win_pct': round(100.0 * sum(1 for x in per_anchor if x > 0) / len(per_anchor), 1)
                          if per_anchor else None,
        'trade_fwd5': _stat([r[retkey] for r in trades]),
        'retkey': retkey,
        'cash3_pct': round(100.0 * sum(1 for r in trades
                                       if r.get('peak5') is not None and r['peak5'] >= 3)
                           / max(1, len(trades)), 1),
    }, trades


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', default=SRC)
    ap.add_argument('--out', default=OUT)
    a = ap.parse_args()

    doc = json.load(open(a.src, encoding='utf-8'))
    rows = doc.get('rows') or []
    print('载入候选 %d 笔（源 %s）' % (len(rows), os.path.basename(a.src)))
    t0 = time.time()
    rows, anchors = build_context(rows)
    print('补齐环境上下文 %.0fs' % (time.time() - t0))

    res = {}
    # ── 多收益口径 ──
    # 短线链是「低吸 + 盘中兑现」型：死拿 5 日收盘会系统性低估它（§187：
    # 收盘正确率 39.8% 但峰值合格率 96.1% / 峰值≥3% 68.0%）。
    # 因此同时按「峰值优先止盈」口径重算：持有期内最高涨幅 ≥T 即按 T 成交。
    METRICS = [('fwd5', '死拿5日收盘'), ('ret_t1', '峰值≥1%止盈'),
               ('ret_t2', '峰值≥2%止盈'), ('ret_t3', '峰值≥3%止盈'),
               ('ret_t5', '峰值≥5%止盈')]
    for retkey, label in METRICS:
        print('\n=== WBO 大盘/板块 环境闸 组合级 A/B · 收益口径：%s（空仓轮计 0 收益）===' % label)
        sub = {}
        for mode, (desc, _f, _g) in MODES.items():
            port, _tr = eval_mode(rows, anchors, mode, retkey=retkey)
            sub[mode] = port
            print('%-18s 空仓%5.1f%% 轮均%+7.3f%% 轮胜%5.1f%% | 逐笔 n=%-5d 均%+6.2f%% 胜%5.1f%% PF%5.2f 兑现>=3%% %5.1f%%'
                  % (mode, port['empty_pct'], port['anchor_mean'] or 0, port['anchor_win_pct'] or 0,
                     port['trade_fwd5']['n'], port['trade_fwd5']['mean'], port['trade_fwd5']['win_pct'],
                     port['trade_fwd5']['pf'], port['cash3_pct']))
        base = sub['base']
        print('  ── 相对 base 增量（轮均 pp / 胜率 pp / PF / 兑现 pp）──')
        for mode in MODES:
            if mode == 'base':
                continue
            p = sub[mode]
            print('  %-18s %+0.3fpp | %+0.1fpp | %+0.2f | %+0.1fpp | 空仓%4.1f%%'
                  % (mode, (p['anchor_mean'] or 0) - (base['anchor_mean'] or 0),
                     p['trade_fwd5']['win_pct'] - base['trade_fwd5']['win_pct'],
                     p['trade_fwd5']['pf'] - base['trade_fwd5']['pf'],
                     p['cash3_pct'] - base['cash3_pct'], p['empty_pct']))
        print('  ── 排序加权档位 ──')
        for mode, (desc, _b) in RANK_MODES.items():
            port, _tr = eval_rank(rows, anchors, mode, retkey=retkey)
            sub[mode] = port
            print('  %-24s 轮均%+7.3f%% | 逐笔 均%+6.2f%% 胜%5.1f%% PF%5.2f | 增量 轮均%+.3fpp 胜%+.1fpp PF%+.2f'
                  % (mode, port['anchor_mean'] or 0, port['trade_fwd5']['mean'],
                     port['trade_fwd5']['win_pct'], port['trade_fwd5']['pf'],
                     (port['anchor_mean'] or 0) - (base['anchor_mean'] or 0),
                     port['trade_fwd5']['win_pct'] - base['trade_fwd5']['win_pct'],
                     port['trade_fwd5']['pf'] - base['trade_fwd5']['pf']))
        res[retkey] = sub

    # 环境分桶（原始候选层面，看大盘/板块环境本身的分布）
    print('\n── 环境分桶（原始候选，非 top5）──')
    for key, title in (('mkt', '大盘三态'), ('sec20_board', '板块成分20日')):
        g = {}
        for r in rows:
            if key == 'sec20_board':
                v = r.get('sec20_board')
                if v is None:
                    b = 'NA'
                elif v < -10:
                    b = '1_<-10%'
                elif v < 0:
                    b = '2_-10~0%'
                elif v <= 10:
                    b = '3_0~10%'
                else:
                    b = '4_>10%'
            else:
                b = r.get('mkt') or 'NA'
            g.setdefault(b, []).append(r['fwd5'])
        for b in sorted(g, key=str):
            s = _stat(g[b])
            print('  %-10s %-12s n=%-5d 均%+6.2f%% 胜%5.1f%% PF%5.2f'
                  % (title, b, s['n'], s['mean'], s['win_pct'], s['pf']))

    out = {
        'built_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'name': 'WBO 大盘/板块环境闸 组合级 A/B（多收益口径）',
        'src': os.path.basename(a.src),
        'candidates': len(rows), 'anchors': len(anchors),
        'metrics': [m[0] for m in METRICS],
        'modes': res,
        'rows': rows,
    }
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print('\n产物 → %s' % a.out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
