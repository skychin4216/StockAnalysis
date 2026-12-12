# -*- coding: utf-8 -*-
"""QMT 分钟级历史请求（2026-12-05，B 方案数据前置）。

现状：`data/qmt_bridge/minute_export.json` 只有实时推送（几根 bar），没有历史分钟。
本脚本生成 `minute_history_request.json`，QMT 内置策略读到后按请求回补并写回
`minute_export_history.json`（QMT 端约定见 `qmt_inner_config.py`）。

用法：
    python smalltools/qmt/qmt_minute_history.py --codes sh600000,sz000001 --start 2026-10-01
    python smalltools/qmt/qmt_minute_history.py --from-picks        # 从今日候选生成请求
    python smalltools/qmt/qmt_minute_history.py --status            # 看已回补情况
"""
import argparse, json, os, sys, time
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS); sys.path.insert(0, ROOT)
BR = os.path.join(ROOT, 'data', 'qmt_bridge')
REQ = os.path.join(BR, 'minute_history_request.json')
HIST = os.path.join(BR, 'minute_export_history.json')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--codes', default='')
    ap.add_argument('--from-picks', action='store_true')
    ap.add_argument('--start', default='')
    ap.add_argument('--end', default='')
    ap.add_argument('--status', action='store_true')
    a = ap.parse_args()

    if a.status:
        if not os.path.exists(HIST):
            print('无 minute_export_history.json（QMT 尚未回补）')
            return
        d = json.load(open(HIST, encoding='utf-8'))
        bars = d.get('bars') or {}
        print('已回补 %d 只，最后更新 %s' % (len(bars), d.get('ts')))
        for k, v in list(bars.items())[:3]:
            arr = v if isinstance(v, list) else (v.get('bars') or [])
            print('  %s: %d 根 %s ~ %s' % (k, len(arr),
                  (arr[0] or {}).get('t', '?') if arr else '—',
                  (arr[-1] or {}).get('t', '?') if arr else '—'))
        return

    codes = [c.strip() for c in a.codes.split(',') if c.strip()]
    if a.from_picks:
        try:
            p = json.load(open(os.path.join(ROOT, 'data', 'push_latest.json'), encoding='utf-8'))
            rows = ((p.get('items') or {}).get('picks') or {}).get('rows') or []
            hdr = ((p.get('items') or {}).get('picks') or {}).get('header') or []
            ci = hdr.index('代码') if '代码' in hdr else 1
            for r in rows:
                if len(r) > ci:
                    c = str(r[ci])
                    codes.append(('sh' if c[:1] == '6' else 'sz') + c[-6:])
        except Exception as e:  # noqa: BLE001
            print('读今日候选失败:', e)
    if not codes:
        print('没有代码（--codes 或 --from-picks）')
        return
    req = {'ts': time.strftime('%Y-%m-%d %H:%M:%S'), 'codes': codes,
           'period': '1m', 'start': a.start or '2026-01-01', 'end': a.end or '',
           'note': 'QMT 端读到后回补分钟线，写 minute_export_history.json'}
    os.makedirs(BR, exist_ok=True)
    json.dump(req, open(REQ, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('已写 %s（%d 只）：%s' % (REQ, len(codes), ','.join(codes[:8])))


if __name__ == '__main__':
    main()
