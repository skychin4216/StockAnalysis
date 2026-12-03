# -*- coding: utf-8 -*-
"""核心功能 CLI 冒烟（2026-12-03 目录重构后验证）：逐个跑真实入口，记录耗时/退出码/首行输出。

用法：python smalltools/tools/cli_smoke.py [--timeout 120]
"""
import json
import os
import subprocess
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)

CASES = [
    ('市场环境三态', ['smalltools/market/market_env.py']),
    ('大盘 regime 快照', ['smalltools/market/market_snapshot.py']),
    ('实时报价', ['smalltools/market/rt_quote.py', 'sz002281', 'sh600141']),
    ('板块实时', ['smalltools/sector/sector_quote.py', '--kw', '半导体']),
    ('交易日历', ['smalltools/trade/trade_calendar.py']),
    ('活跃事件库', ['smalltools/news/event_kb.py']),
    ('雷达 TOP10', ['smalltools/screen/ambush_rank.py', '--top', '5']),
    ('抄底扫描', ['smalltools/dip/dip_scan.py', '--json']),
    ('高息扫描', ['smalltools/dividend/dividend_watch.py', '--top', '5']),
    ('首板三闸', ['smalltools/first_limit/first_limit_gate.py']),
    ('共振信号', ['smalltools/resonance/resonance_signals.py']),
    ('做T区间', ['smalltools/t/t_range.py', 'sh600141']),
    ('解套算法', ['smalltools/unwind/unwind.py', '--help']),
    ('板块索引', ['smalltools/market/build_board_index.py', '--json']),
    ('QMT 状态', ['smalltools/qmt/qmt_status.py']),
    ('推送包体(--help)', ['smalltools/push/push_bundle.py', '--help']),
    ('统计工作台', ['smalltools/workbench/stats_workbench.py', '--help']),
    ('四相核心', ['smalltools/phase/phase_core.py', '--help']),
]


def main():
    timeout = 120
    if '--timeout' in sys.argv:
        timeout = int(sys.argv[sys.argv.index('--timeout') + 1])
    rows = []
    for name, cmd in CASES:
        t0 = time.time()
        try:
            r = subprocess.run([sys.executable] + cmd, cwd=ROOT, capture_output=True,
                               text=True, errors='ignore', timeout=timeout)
            code, out = r.returncode, (r.stdout or '') + (r.stderr or '')
        except subprocess.TimeoutExpired:
            code, out = 'TIMEOUT', ''
        first = ''
        for ln in out.splitlines():
            if ln.strip():
                first = ln.strip()[:80]
                break
        rows.append({'case': name, 'cmd': ' '.join(cmd), 'code': code,
                     'ms': int((time.time() - t0) * 1000), 'first': first})
        print('%-4s %-12s %5.1fs %s' % ('ok' if code == 0 else 'FAIL', name,
                                        rows[-1]['ms'] / 1000, first))
    out_path = os.path.join(ROOT, 'data', '_stats', 'cli_smoke.json')
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump({'generated': time.strftime('%Y-%m-%d %H:%M:%S'), 'rows': rows},
                  f, ensure_ascii=False, indent=1)
    bad = [r for r in rows if r['code'] != 0]
    print('\n通过 %d/%d，失败：%s' % (len(rows) - len(bad), len(rows),
                                    [b['case'] for b in bad] or '无'))
    print('结果 ->', out_path)


if __name__ == '__main__':
    main()
