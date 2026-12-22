# -*- coding: utf-8 -*-
"""K 线按年分片导出 + USB 直推手机（2026-12-04）。

用户口径（2026-12-04）：不走 COS，走 USB：
  PC 导出 `kline_snap_YYYY.jsonl.gz`（每年一个文件，约 3~8MB/年）
  → `adb push` 到手机 app 外部私有目录 `.../files/push/kline/`
  → APK 侧 `KlineYearImporter` 启动时扫描该目录，按年导入 Room（已存在的年份跳过）

为什么按年：APK 不需要全量历史（回测在 PC 端做），但**冷热分层**后热表只留 3 年，
若用户想在手机上看更早年份，push 对应年份即可，不必重下整包。

用法：
    python smalltools/push/push_kline_years.py --export            # 只导出到 data/kline_years/
    python smalltools/push/push_kline_years.py --export --push     # 导出并 adb push
    python smalltools/push/push_kline_years.py --push --years 2023,2024
    python smalltools/push/push_kline_years.py --list              # 看已导出/手机目录
"""
import argparse
import gzip
import json
import os
import subprocess
import sys
import time
from collections import defaultdict

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
sys.path.insert(0, ROOT)

OUT_DIR = os.path.join(ROOT, 'data', 'kline_years')
PHONE_DIR = '/sdcard/Android/data/com.chin.stockanalysis/files/push/kline'
PKG = 'com.chin.stockanalysis'


def _adb(*args, **kw):
    return subprocess.run(['adb'] + list(args), capture_output=True, text=True, **kw)


def load_store():
    from kline import kline_store as K
    return K.load_store_sanitized()[0] if hasattr(K, 'load_store_sanitized') else K.load_store()


def export(years=None, min_bars=30):
    """按年写出 jsonl.gz：每行 {"code","name","snaps":[...]} 里只保留该年的 snaps。"""
    store = load_store()
    by_year = defaultdict(list)
    for code, ent in store.items():
        snaps = ent.get('snaps') or []
        if len(snaps) < min_bars:
            continue
        per = defaultdict(list)
        for s in snaps:
            d = str(s.get('date') or '')[:4]
            if d.isdigit():
                per[d].append(s)
        for y, arr in per.items():
            if len(arr) >= 20:
                by_year[y].append({'code': code, 'name': ent.get('name') or '',
                                   'snaps': arr})
    os.makedirs(OUT_DIR, exist_ok=True)
    made = []
    for y, rows in sorted(by_year.items()):
        if years and y not in years:
            continue
        p = os.path.join(OUT_DIR, 'kline_snap_%s.jsonl.gz' % y)
        with gzip.open(p, 'wt', encoding='utf-8') as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + '\n')
        made.append((y, len(rows), os.path.getsize(p)))
        print('  %s: %d 只  %.1f MB' % (y, len(rows), os.path.getsize(p) / 1048576))
    print('导出 %d 个年份 -> %s' % (len(made), OUT_DIR))
    return made


def push(years=None):
    r = _adb('devices')
    if PKG not in (_adb('shell', 'pm', 'list', 'packages', PKG).stdout or ''):
        print('⚠ 未检测到设备/未安装 ' + PKG + '，跳过 push')
        return False
    _adb('shell', 'mkdir', '-p', PHONE_DIR)
    files = sorted(f for f in os.listdir(OUT_DIR) if f.endswith('.jsonl.gz')) if os.path.isdir(OUT_DIR) else []
    if years:
        files = [f for f in files if any(y in f for y in years)]
    if not files:
        print('没有可推送的分片（先 --export）')
        return False
    for f in files:
        src = os.path.join(OUT_DIR, f)
        rr = _adb('push', src, PHONE_DIR + '/' + f)
        print('  push %-26s %s' % (f, 'OK' if rr.returncode == 0 else rr.stderr.strip()[:60]))
    print('已推到手机：%s（APK 启动时自动导入）' % PHONE_DIR)
    return True


def main():
    ap = argparse.ArgumentParser(description='K线按年分片导出/直推')
    ap.add_argument('--export', action='store_true')
    ap.add_argument('--push', action='store_true')
    ap.add_argument('--years', default='', help='逗号分隔，如 2023,2024')
    ap.add_argument('--list', action='store_true')
    a = ap.parse_args()
    yrs = [x.strip() for x in a.years.split(',') if x.strip()]

    if a.list:
        if os.path.isdir(OUT_DIR):
            for f in sorted(os.listdir(OUT_DIR)):
                p = os.path.join(OUT_DIR, f)
                print('  %-28s %.1f MB' % (f, os.path.getsize(p) / 1048576))
        r = _adb('shell', 'ls', '-l', PHONE_DIR)
        print('手机目录 %s：\n%s' % (PHONE_DIR, (r.stdout or r.stderr or '').strip()[:500]))
        return
    if a.export:
        t0 = time.time()
        export(yrs or None)
        print('导出耗时 %.0fs' % (time.time() - t0))
    if a.push:
        push(yrs or None)


if __name__ == '__main__':
    main()
