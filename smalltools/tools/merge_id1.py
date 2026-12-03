# -*- coding: utf-8 -*-
# 从云端实时持仓(phone_20261006_125042)重建 PC 实仓 data/_holdings.json，
# 并补回原仓中兖矿/兴发的阈值、板块、备注（这些不在云端，需本地保留）。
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
ROOT = r'E:\Android\StockAnalysis'
pc = os.path.join(ROOT, 'data', '_holdings.json')
cloud = os.path.join(ROOT, 'smalltools', '_records', 'cloud', 'phone_20261006_125042', 'data.json')
NAME2CODE = {'恒瑞医药': 'sh600276', '光迅科技': 'sz002281', '金风科技': 'sz002202',
             '华东医药': 'sz000963', '东方电气': 'sh600875'}
CODE2NAME = {v: k for k, v in NAME2CODE.items()}


def clean(code):
    code = (code or '').strip()
    if code[:2] in ('sh', 'sz', 'bj'):
        code = code[2:]
    return code


def polluted(code):
    c = clean(code)
    return c != '' and not c.isdigit()


def iscode(x):
    x = (x or '').strip()
    if x.isdigit() and len(x) == 6:
        return True
    if x[:2] in ('sh', 'sz', 'bj') and x[2:].isdigit() and len(x[2:]) == 6:
        return True
    return False


def prefixed(code):
    code = (code or '').strip()
    if code[:2] in ('sh', 'sz', 'bj'):
        return code
    if len(code) == 6 and code.isdigit():
        return ('sh' if code[0] in '56' else ('bj' if code[0] in '48' else 'sz')) + code
    return code


def secid_of(code):
    return (('1.' if code[:2] == 'sh' else '0.') + code[2:]) if code[:2] in ('sh', 'sz', 'bj') else code


def norm(code, name):
    code = (code or '').strip()
    name = (name or '').strip()
    if polluted(code):
        if iscode(name):
            code, name = name, code
        elif name in NAME2CODE:
            code = NAME2CODE[name]
        elif code in NAME2CODE:
            code = NAME2CODE[code]
    if name[:2] in ('sh', 'sz', 'bj') and not name[2:].isdigit():
        name = name[2:]
    code = prefixed(code)
    if code in CODE2NAME:
        name = CODE2NAME[code]
    return code, name


# 原仓中需保留的阈值/板块/备注（云端不含这些）
THRESH = {
    ('sh600188', 'acc_1790471495857'): [
        {"dim": "价格", "op": ">", "val": 20.5, "action": "减半仓", "reason": "反弹至 20.5-21 区间按既定策略减半"},
        {"dim": "价格", "op": "<", "val": 19.0, "action": "止损", "reason": "破 19 按既定策略止损"},
        {"dim": "ROE", "op": ">", "val": 8.0, "action": "加仓候选", "reason": "盈利质量改善"},
        {"dim": "净利%", "op": "<", "val": 0, "action": "减仓", "reason": "盈利转负"},
        {"dim": "MACD", "op": "<", "val": 0, "action": "减仓", "reason": "技术破位"}],
    ('sh600188', 'acc_1790186079061'): [
        {"dim": "价格", "op": ">", "val": 20.5, "action": "减半仓", "reason": "反弹至 20.5-21 区间按既定策略减半"},
        {"dim": "价格", "op": "<", "val": 19.0, "action": "止损", "reason": "破 19 按既定策略止损"},
        {"dim": "ROE", "op": ">", "val": 8.0, "action": "加仓候选", "reason": "盈利质量改善"},
        {"dim": "净利%", "op": "<", "val": 0, "action": "减仓", "reason": "盈利转负"},
        {"dim": "MACD", "op": "<", "val": 0, "action": "减仓", "reason": "技术破位"}],
    ('sh600141', 'acc_1790186079061'): [
        {"dim": "PB", "op": "<", "val": 0.85, "action": "减仓", "reason": "破净逻辑破位"},
        {"dim": "PB", "op": ">", "val": 1.2, "action": "兑现", "reason": "破净修复超阈值"},
        {"dim": "ROE", "op": ">", "val": 3.0, "action": "加仓候选", "reason": "盈利质量改善"},
        {"dim": "ROE", "op": "<", "val": -2.0, "action": "减仓", "reason": "盈利质量恶化"},
        {"dim": "分红率", "op": ">", "val": 3.0, "action": "持有", "reason": "高分红维持"}],
}
NOTE = {
    'sh600188': '社保+28.9% 公募+47.1% 北向+9.8%，净利+48% PEG1.7；浮亏-6.7% 跌破MA20(21.65)（2026-09-16 实仓）',
    'sh600141': 'PB 0.91 破净 + 草甘膦景气 + 净利+85%（2026-09-17 留存）',
}
SP = {
    'sh600188': ('高股息', '煤炭'),
    'sh600141': ('高股息', '农药化肥'),
    'sz000960': ('', '小金属'),
}

cloud_d = json.load(open(cloud, encoding='utf-8'))
rp = cloud_d.get('real_positions') or []
seen = set()
holdings = []
for r in rp:
    code, name = norm(r.get('stock_code'), r.get('stock_name'))
    if not code:
        continue
    acc = r.get('account_id')
    key = (code, acc)
    if key in seen:
        continue
    seen.add(key)
    path, sector = SP.get(code, ('', ''))
    holdings.append({
        'code': code, 'name': name, 'secid': secid_of(code),
        'qty': r.get('quantity'), 'avg': r.get('avg_buy_price'),
        'path': path, 'sector': sector, 'note': NOTE.get(code, ''),
        'thresholds': THRESH.get(key, []), 'account': acc,
    })

json.dump(holdings, open(pc, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
print('PC holdings rebuilt:', len(holdings))
for h in holdings:
    print(' ', h.get('code'), h.get('name'), 'qty=' + str(h.get('qty')), h.get('account'),
          '| thr=' + str(len(h.get('thresholds'))))
