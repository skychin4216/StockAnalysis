# -*- coding: utf-8 -*-
"""导出 wave 高胜率信号提醒给 APK（2026-11-23 用户要求同步分级到 APK）。

独立文件 data/wave_alerts.json，不动现有 push_latest.json 结构（零风险）。
APK 读取后在「工作台 → 持仓」顶部显示提醒卡片。

结构：
{
  "updated": "2026-11-23 15:30",
  "kc_dev": -6.2,                        # 科创50距MA20
  "alerts": [                            # 仅 S/A 级
    {"code":"sh600188","name":"兖矿能源","grade":"S","label":"⚡ 极好",
     "disc":6.1,"win":74.2,"avg":9.78,"action":"建议重仓（3成）",
     "reason":"折价6.1% + 科创50跌-6.2%（双底）"}
  ],
  "watch": [...]                         # B/C 级（只展示不弹提醒）
}
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json, os, sys, time

HERE = TOOLS
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from util import bootstrap as _bs_path # noqa: E402
_bs_path.ensure_path()  # leader_score.py 位于 leader/ 子目录

OUT = os.path.join(ROOT, 'data', 'wave_alerts.json')


def export(store=None):
    """扫描当前 wave 候选，按分级导出提醒文件。"""
    # 2026-11-26 题材龙头标记（🔥龙头/🎯游资龙头/🔄反包龙头/📈趋势龙头）
    theme_map = {}
    try:
        _yp = os.path.join(ROOT, 'data', '_records', '_theme_tags.json')
        _yd = json.load(open(_yp, encoding='utf-8'))
        for _r in (_yd.get('tags') or []):
            theme_map[_r.get('code')] = _r
    except Exception:
        pass
    try:
        from resonance import resonance_executor as RE 
        from wave import wave_signal_grade as WSG 
        if store is None:
            store = RE.load_store()
        cands = RE.candidates(store)
        try:
            from leader import leader_score as LS24 
        except Exception:
            LS24 = None
        alerts, watch = [], []
        for c in cands:
            g = c.get('grade')
            if not g:
                continue
            # 2026-12-03：龙头识别 v2.4 日线代理；标签并入 APK「强势」列，不新增列。
            lead = {}
            if LS24 is not None:
                try:
                    _snaps = (store.get(c.get('code')) or {}).get('snaps') or []
                    _theme = (theme_map.get(c.get('code')) or {}).get('tag', '')
                    lead = LS24.evaluate(_snaps, code=c.get('code'), name=c.get('name', ''),
                                         health=0.65 if _theme else 0.4)
                except Exception:
                    lead = {}
            item = {
                'code': c.get('code'), 'name': c.get('name', ''),
                'grade': g, 'label': c.get('grade_label', ''),
                'disc': c.get('disc', 0), 'win': c.get('grade_win'),
                'avg': c.get('grade_avg'), 'action': c.get('grade_action', ''),
                'reason': c.get('grade_reason', ''),
                'price': c.get('price'),
                # 2026-11-25 双向 wave：向上高抛留 T / 向下低吸 / 拐头回补
                'wave_dir': c.get('wave_dir'),
                'wave_action': c.get('wave_action'),
                'wave_why': c.get('wave_why'),
                'wave_keep_ratio': c.get('wave_keep_ratio', 0),
                'buy_type': c.get('buy_type', ''),
                # 2026-11-25 主战场标记：⚡C·ZigZag陡拐 / 📈B·分形突破 / ▲A·缠论谷拐
                'main_flag': c.get('main_flag', ''),
                'main_scheme': c.get('main_scheme', ''),
                'main_color': c.get('main_color', ''),
                # 2026-11-26 题材龙头标记
                'theme_tag': (theme_map.get(c.get('code')) or {}).get('tag', ''),
                'theme_buyable': bool((theme_map.get(c.get('code')) or {}).get('buyable', False)),
                # 龙头 v2.4：APK 合并显示在「强势」列
                'leader_tag': lead.get('tag', ''),
                'leader_role': lead.get('role', ''),
                'leader_score': lead.get('ls', 0),
                'leader_reason': lead.get('reason', ''),
            }
            (alerts if g in ('S', 'A') else watch).append(item)
        # 科创50状态
        kc = None
        try:
            from screen.kechuang_gate_verify import kc_states
            st = kc_states(store) or {}
            if st:
                kc = (st.get(max(st.keys())) or {}).get('dev')
        except Exception:
            pass
        doc = {
            'updated': time.strftime('%Y-%m-%d %H:%M'),
            'kc_dev': kc,
            'alerts': alerts,
            'watch': watch,
        }
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        tmp = OUT + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
        os.replace(tmp, OUT)
        return doc
    except Exception as e:
        return {'error': str(e)[:120]}


if __name__ == '__main__':
    d = export()
    print(json.dumps(d, ensure_ascii=False, indent=2)[:900])
    print('\n落盘', OUT)
