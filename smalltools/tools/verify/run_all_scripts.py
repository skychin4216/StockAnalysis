# -*- coding: utf-8 -*-
"""全量脚本跑批（2026-12-04）：smalltools 下每个 .py 逐个「安全执行」并分类。

安全策略（避免误删/误跑）：
  · 文件里有 argparse/ArgumentParser → 跑 `python <script> --help`（不产生副作用），
    超时 6s，退出码 0 记 `help_ok`；
  · 无 argparse 的脚本（通常是「直接跑一次就干活」的一次性/回测脚本）→ **不执行**，
    只记 `no_cli`（执行它们可能写数据、跑十几分钟、甚至联网下单，不适合无脑跑）；
  · `--help` 非 0 退出 → `fail`（附 stderr 末行）。

产物：data/stats/script_run_report.json
用法：python smalltools/tools/verify/run_all_scripts.py [--workers 8] [--timeout 6] [--only-argparse]
"""
import argparse
import glob
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
sys.path.insert(0, ROOT)

OUT = os.path.join(ROOT, 'data', 'stats', 'script_run_report.json')


def has_argparse(path):
    try:
        src = open(path, encoding='utf-8', errors='ignore').read()
    except OSError:
        return False
    return ('argparse' in src) or ('ArgumentParser' in src)


def run_one(path, timeout):
    rel = os.path.relpath(path, ROOT).replace('\\', '/')
    t0 = time.time()
    try:
        r = subprocess.run([sys.executable, path, '--help'], cwd=ROOT,
                           capture_output=True, text=True, errors='ignore', timeout=timeout)
        code = r.returncode
        out = (r.stdout or '') + (r.stderr or '')
    except subprocess.TimeoutExpired:
        code, out = 'TIMEOUT', ''
    first = next((ln.strip() for ln in out.splitlines() if ln.strip()), '')
    return {'file': rel, 'code': code, 'ms': int((time.time() - t0) * 1000),
            'first': first[:120]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--workers', type=int, default=8)
    ap.add_argument('--timeout', type=int, default=6)
    ap.add_argument('--only-argparse', action='store_true')
    a = ap.parse_args()

    files = [p for p in glob.glob(os.path.join(TOOLS, '**', '*.py'), recursive=True)
             if '__pycache__' not in p and not p.endswith('__init__.py')]
    files.sort()
    cli = [p for p in files if has_argparse(p)]
    nocl = [p for p in files if not has_argparse(p)]
    print('脚本 %d：有 argparse %d，无 argparse %d' % (len(files), len(cli), len(nocl)))

    results = []
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs = {ex.submit(run_one, p, a.timeout): p for p in cli}
        done = 0
        for f in as_completed(futs):
            results.append(f.result())
            done += 1
            if done % 50 == 0:
                print('  已跑 %d/%d（%.0fs）' % (done, len(cli), time.time() - t0))
    results.sort(key=lambda r: r['file'])
    fails = [r for r in results if r['code'] != 0]

    no_cli_rows = [{'file': os.path.relpath(p, ROOT).replace('\\', '/'), 'code': 'no_cli'}
                   for p in nocl]
    report = {'generated': time.strftime('%Y-%m-%d %H:%M:%S'),
              'total': len(files), 'argparse': len(cli), 'no_cli': len(nocl),
              'help_ok': len(results) - len(fails), 'fail': len(fails),
              'elapsed_s': round(time.time() - t0, 1),
              'fails': fails, 'rows': results + no_cli_rows}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(report, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)

    print('help_ok %d / fail %d / no_cli %d，耗时 %.0fs' %
          (report['help_ok'], report['fail'], report['no_cli'], report['elapsed_s']))
    for r in fails[:15]:
        print('  FAIL %-56s %s' % (r['file'], (r['first'] or r['code'])[:70]))
    print('报告 ->', OUT)


if __name__ == '__main__':
    main()
