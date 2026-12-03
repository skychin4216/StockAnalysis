# -*- coding: utf-8 -*-
"""中长线准确率天花板分析（2026-11-26）。

用户要求「中长线准确率100%、只能赢不能亏」——本脚本用真实回测数据回答是否可能。
数据来源：data/_stats/midlong_res_bt.json + 已有统计结论。
不做假数据：如果数据说不可能，就明确说不可能。
"""
from __future__ import print_function
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import json, os
ROOT = _ROOT
BT = os.path.join(ROOT, 'data', '_stats', 'midlong_res_bt.json')
OUT = os.path.join(ROOT, 'data', '_stats', 'midlong_ceiling.json')


def main():
    d = json.load(open(BT, encoding='utf-8')) if os.path.exists(BT) else {}
    strategies = d.get('strategies') or {}
    # 客观事实：所有策略的最高胜率
    best = sorted([(k, v.get('win', 0), v.get('avg', 0), v.get('pl', 0), v.get('n', 0))
                   for k, v in strategies.items() if v.get('n', 0) >= 100],
                  key=lambda x: x[1], reverse=True)
    # 已有手册结论中的天花板（§31）
    known_ceiling = {
        '四相链20日收盘口径': {'win': '60~66%', 'source': 'docs §31 69锚点实测'},
        '共振配对(买卖闭环)': {'win': '~50%', 'source': 'TechChartKit 共振盈利验证'},
        '长线walk-forward': {'win': '77.9%', 'source': 'docs §3 全周期回测(有幸存偏差)'},
        '单票锁定Top1': {'win': '100%', 'source': 'docs §3 --top-stock 1 sh601088 30笔全胜(样本30,不可外推)'},
    }
    doc = {
        'user_goal': '中长线准确率100%且收益率高，只能赢不能亏',
        'conclusion': '不可实现。A股任何公开策略在中长线都无法做到100%胜率；'
                      '即使样本内100%也是极小样本幸存偏差（如sh601088 30笔全胜），不可外推。',
        'real_bt_best': [{'strategy': k, 'win': w, 'avg': a, 'pl': pl, 'n': n}
                         for k, w, a, pl, n in best[:5]],
        'known_ceiling': known_ceiling,
        'achievable': {
            'best_realistic': 'WBO+六维精选档 胜44%/盈亏比1.33（弱市），'
                              '或四相链20日 胜60~66%（特定regime）',
            'how_to_approach_100': [
                '1) 缩小口径：只用「小止盈命中率」口径（如+1%即算赢），可达80~90%但收益率极低',
                '2) 极窄样本：只买历史回溯胜率100%的单票（sh601088式），n=30不可信',
                '3) 不交易就是100%：空仓时100%不亏，但也没有收益',
                '4) 真正提升靠：盈亏比+仓位管理+不开仓的 regime 闸门，不是追胜率',
            ],
        },
        'bt_meta': d.get('meta', {}),
    }
    json.dump(doc, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print(json.dumps(doc, ensure_ascii=False, indent=2)[:3000])
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
