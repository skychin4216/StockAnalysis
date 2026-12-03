# -*- coding: utf-8 -*-
"""拉取用户点名龙头票的日线进 kline_store（2026-11-26）。"""
import json, os, sys, time
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
from kline import kline_store as K 
from review.review_tools import _sina_snaps

LEADERS = {
    'sh600127': '金健米业', 'sz002821': '凯莱英', 'sz002900': '哈三联',
    'sz002242': '九阳股份', 'sh600103': '青山纸业', 'sz300024': '机器人',
    'sz002579': '中京电子', 'sz000593': '德龙汇能',
}
STORE = os.path.join(ROOT, 'data', 'kline_store.json')


def main():
    store = K.load_store()
    added = 0
    for code, name in LEADERS.items():
        if code in store and len(store[code].get('snaps') or []) >= 80:
            print(code, name, '已有', len(store[code]['snaps'])); continue
        try:
            snaps = _sina_snaps(code, 400)
            if not snaps or len(snaps) < 80:
                print(code, name, '拉取失败'); continue
            store[code] = {'name': name, 'snaps': snaps}
            added += 1
            print(code, name, '补入', len(snaps), snaps[-1].get('date'))
        except Exception as e:
            print(code, name, 'ERR', str(e)[:60])
    if added:
        json.dump(store, open(STORE, 'w', encoding='utf-8'), ensure_ascii=False)
        print('已保存', added, '只 ->', STORE)


if __name__ == '__main__':
    main()
