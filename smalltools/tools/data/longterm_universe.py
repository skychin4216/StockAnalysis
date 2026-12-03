# -*- coding: utf-8 -*-
"""A股长期存续标的池（2026-11-22）—— 从 refer_docs 手册解析，供长线(四相)链使用。

来源：E:\\Android\\refer_docs\\A股长期存续标的池.md（13板块66只 + 补充28只）
用途：长线底仓候选池 / 波段标的池 / 做T标的池（不是闭眼买名单）
输出：data/params/longterm_universe.json
"""
from __future__ import print_function
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import json, os, re, sys
ROOT = _ROOT
OUT = os.path.join(ROOT, 'data', 'params', 'longterm_universe.json')
SRC = r'E:\Android\refer_docs\A股长期存续标的池.md'


def parse():
    """解析手册表格：| n | 代码 | 名称 | 壁垒 | 风险 |"""
    if not os.path.exists(SRC):
        return [], []
    s = open(SRC, encoding='utf-8', errors='ignore').read()
    rows = []
    for line in s.split('\n'):
        # 匹配 | 1 | 601857 | 中国石油 | ... |
        m = re.match(r'\|\s*\d+\s*\|\s*(\d{6})\s*\|\s*([^|]+?)\s*\|\s*([^|]*)\|\s*([^|]*)\|', line)
        if m:
            code6, name, moat, risk = m.group(1), m.group(2).strip(), m.group(3).strip(), m.group(4).strip()
            secid = ('sh' if code6.startswith('6') else 'sz') + code6
            rows.append({'code': secid, 'code6': code6, 'name': name,
                         'moat': moat[:60], 'risk': risk[:40]})
    return rows


def main():
    rows = parse()
    # 去重
    seen = set()
    uniq = []
    for r in rows:
        if r['code6'] in seen:
            continue
        seen.add(r['code6'])
        uniq.append(r)
    doc = {'updated': '2026-11-22',
           'note': 'A股长期存续标的池（存续性研究清单，不是买入清单）；用于长线底仓/波段/做T候选',
           'n': len(uniq), 'stocks': uniq}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(doc, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('解析 %d 只（去重后）' % len(uniq))
    for r in uniq[:10]:
        print('  %s %s | %s' % (r['code'], r['name'], r['moat'][:30]))
    print('落盘', OUT)


if __name__ == '__main__':
    main()
