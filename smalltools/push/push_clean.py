# -*- coding: utf-8 -*-
"""重建清洁的 push_latest.json（2026-11-26）：去占位符/乱码，更新wave_alerts。"""
import json, os, re, sys, datetime
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
PUSH = os.path.join(ROOT, 'data', 'push_latest.json')


def clean(s):
    if not isinstance(s, str):
        return s
    # 去掉各种占位符/乱码标记
    s = re.sub(r'\[see docs/[^\]]*\]', '', s)
    s = s.replace('\ufffd', '').replace('\x00', '')
    s = re.sub(r'\?{3,}', '', s)
    s = re.sub(r'\s{2,}', ' ', s)
    return s.strip()


def clean_obj(o):
    if isinstance(o, dict):
        return {k: clean_obj(v) for k, v in o.items()}
    if isinstance(o, list):
        return [clean_obj(x) for x in o]
    if isinstance(o, str):
        return clean(o)
    return o


def main():
    if not os.path.exists(PUSH):
        print('push_latest.json 不存在'); return
    d = json.load(open(PUSH, encoding='utf-8'))
    before = json.dumps(d, ensure_ascii=False)
    d = clean_obj(d)
    # 刷新wave_alerts
    try:
        from wave import wave_alert_export as X 
        d['wave_alerts'] = X.export()
    except Exception as e:
        print('wave_alerts刷新失败', e)
    d['generated_at'] = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    after = json.dumps(d, ensure_ascii=False)
    json.dump(d, open(PUSH, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('清洁完成', len(before), '->', len(after), 'bytes')
    print('alerts', len((d.get('wave_alerts') or {}).get('alerts') or []))
    # 校验无占位符
    bad = re.findall(r'\[see docs|[?]{4}|\ufffd', after)
    print('残留占位符', len(bad))


if __name__ == '__main__':
    main()
