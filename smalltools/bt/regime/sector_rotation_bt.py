# -*- coding: utf-8 -*-
"""板块轮动分析：周五(11-27)强势板块 + 低位板块（2026-11-28 用户任务2）。

用户问题：周五国产半导体强，会不会轮动到 PCB/CPO/机器人/国产替代/算力/华为链？

方法：
1. 用本地 kline_store 全池，按股票名称/代码关键词映射到 9 大主题
2. 计算每个主题：周五涨幅、近5/10/20日涨幅、距60日高、量能变化
3. 生命周期判定：近20日涨幅>50%且距高<5%=鱼尾；低位< -15%且刚启动=潜伏
4. 输出：已启动(周五强) + 前瞻潜伏(低位缩量)

输出 data/stats/sector_rotation_20261128.json
"""
from __future__ import print_function
import io, json, os, sys, statistics, time

import os as _os, sys as _sys
import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
from kline import kline_store as K 

OUT = os.path.join(_ROOT, 'data', 'stats', 'sector_rotation_20261128.json')
ASOF = '2026-11-27'

# 主题关键词（按名称匹配，按优先级）
THEMES = {
    '国产半导体': ('半导体','芯片','微电子','芯原','中芯','北方华创','韦尔','兆易','澜起','海光','寒武纪','数字','集成电路','晶方','长电','通富','华虹'),
    'PCB': ('PCB','覆铜','生益','沪电','深南','景旺','胜宏','东山精密','鹏鼎','兴森'),
    'CPO光模块': ('光模块','中际旭创','新易盛','天孚','光迅','太辰光','剑桥科技','源杰'),
    '算力': ('算力','浪潮','中科曙光','紫光','工业富联','寒武纪','海光','云赛','首都在线','润泽'),
    '机器人': ('机器人','谐波','埃斯顿','绿的','汇川','拓普','三花','鸣志','双环','中大力德'),
    '国产替代': ('国产','信创','达梦','金山办公','中国软件','诚迈','麒麟','海光','龙芯'),
    '华为链': ('华为','鸿蒙','赛力斯','江淮','拓维','常山北明','润和','九联','诚迈'),
    '煤炭能源': ('煤炭','煤业','能源','兖矿','平煤','陕西煤业','中国神华','中煤'),
    '有色金属': ('黄金','紫金','铝业','铜业','钼','锂业','赣锋','天齐','洛阳钼业','西部矿业'),
    '医药生物': ('医药','生物','药','医疗','疫苗','CXO','药明'),
    '消费': ('酒','食品','家电','零售','牧','汤臣','伊利','茅台'),
}


def run():
    st = K.load_store()
    buckets = {k: [] for k in THEMES}
    for code, e in st.items():
        if code.startswith(('sh000','sz399','bj899','sh510','sz159')):
            continue
        snaps = [x for x in (e.get('snaps') or []) if float(x.get('close') or 0)>0
                 and str(x.get('date') or '') <= ASOF]
        if len(snaps) < 60 or snaps[-1].get('date') != ASOF:
            continue
        name = e.get('name') or ''
        theme = None
        for t, kws in THEMES.items():
            if any(k in name for k in kws):
                theme = t; break
        if not theme:
            continue
        c = [float(x['close']) for x in snaps]
        h = [float(x['high']) for x in snaps]
        v = [float(x.get('volume') or 0) for x in snaps]
        chg1 = (c[-1]/c[-2]-1)*100
        chg5 = (c[-1]/c[-6]-1)*100
        chg10 = (c[-1]/c[-11]-1)*100
        chg20 = (c[-1]/c[-21]-1)*100
        pos60 = (c[-1]/max(h[-60:])-1)*100
        vr5 = (sum(v[-5:])/5)/(sum(v[-25:-5])/20) if sum(v[-25:-5]) else 0
        buckets[theme].append({'code':code,'name':name,'chg1':chg1,'chg5':chg5,
                               'chg10':chg10,'chg20':chg20,'pos60':pos60,'vr5':vr5,
                               'close':c[-1]})
    results = {}
    print('=== 板块轮动（周五11-27）===')
    print('%-12s %5s %8s %8s %8s %8s %8s %7s' % (
        '主题','只数','周五','5日','10日','20日','距60高','量比5'))
    for t, arr in sorted(buckets.items(), key=lambda kv: -statistics.mean([x['chg1'] for x in kv[1]]) if kv[1] else 0):
        if not arr:
            continue
        m = lambda k: round(statistics.mean([x[k] for x in arr]),2)
        stage = ('鱼尾警戒' if m('chg20')>50 and m('pos60')>-5 else
                 '主升/鱼身' if m('chg5')>5 and m('pos60')>-15 else
                 '刚启动' if m('chg1')>2 and m('pos60')<-10 else
                 '低位潜伏' if m('pos60')<-20 else '震荡')
        results[t] = {'n':len(arr), 'chg1':m('chg1'),'chg5':m('chg5'),'chg10':m('chg10'),
                      'chg20':m('chg20'),'pos60':m('pos60'),'vr5':m('vr5'),'stage':stage,
                      'top':sorted(arr,key=lambda x:-x['chg1'])[:5]}
        print('%-12s %5d %+8.2f %+8.2f %+8.2f %+8.2f %+8.2f %7.2f  %s' % (
            t, len(arr), m('chg1'), m('chg5'), m('chg10'), m('chg20'), m('pos60'), m('vr5'), stage))
    doc = {'ts':time.time(),'asof':ASOF,'rows':results,
           'note':'周五强+低位缩量=轮动候选；鱼尾警戒=不追'}
    json.dump(doc, io.open(OUT,'w',encoding='utf-8'), ensure_ascii=False, indent=1)
    print('落盘', OUT)


if __name__ == '__main__':
    run()
