# -*- coding: utf-8 -*-
"""smalltools 脚本使用情况审计（2026-12-03）。

口径：从「生产入口」出发做 import 可达性分析。
生产入口 = smalltools/publish_candidates.py + smalltools/daemon/* + app assets 的
usecase_pipeline（XML 节点实现）+ AutoQuant 的 GUI/入口脚本 + core/。
可达 = 该脚本被生产链路 import（含 from pkg import mod / import pkg.mod / _st("pkg.mod")）；
不可达 = 只能被其它不可达脚本引用 → 离线分析/回测工具。

输出：data/stats/script_usage_audit.json + 控制台摘要
用法：python smalltools/tools/verify/script_usage_audit.py
"""
import ast
import glob
import json
import os
import re
import sys
from collections import defaultdict, deque

TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)


def rel(p):
    return os.path.relpath(p, ROOT).replace('\\', '/')


def module_of(path):
    """smalltools/x/y.py -> x.y ; smalltools/publish_candidates.py -> publish_candidates"""
    r = os.path.relpath(path, TOOLS).replace('\\', '/')
    return r[:-3].replace('/', '.')


def collect_modules():
    mods = {}
    for p in glob.glob(os.path.join(TOOLS, '**', '*.py'), recursive=True):
        if '__pycache__' in p:
            continue
        m = module_of(p)
        if m.endswith('.__init__'):
            continue
        mods[m] = p
    return mods


def parse_imports(path, mods):
    """返回该文件 import 到的 smalltools 模块名集合（只保留 mods 里存在的）。"""
    try:
        src = open(path, encoding='utf-8', errors='ignore').read()
    except OSError:
        return set()
    out = set()
    try:
        tree = ast.parse(src)
    except SyntaxError:
        tree = None
    if tree is not None:
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.name in mods:
                        out.add(a.name)
                    parts = a.name.split('.')
                    for k in range(1, len(parts) + 1):
                        cand = '.'.join(parts[:k])
                        if cand in mods:
                            out.add(cand)
            elif isinstance(node, ast.ImportFrom):
                if node.level or not node.module:
                    continue
                base = node.module
                for a in node.names:
                    cand = base + '.' + a.name
                    if cand in mods:
                        out.add(cand)
                if base in mods:
                    out.add(base)
    # 路径方式调起（subprocess: "market/market_scan.py" / os.path.join(HERE, "x/y.py")）
    for m in re.findall(r'["\'](?:smalltools[/\\])?([\w./\\-]+)\.py["\']', src):
        cand = m.replace('\\', '/').lstrip('./').replace('smalltools/', '')
        cand = cand.replace('/', '.')
        if cand in mods:
            out.add(cand)
    # 动态导入（_st("pkg.mod") / import_module("pkg.mod")）
    for m in re.findall(r'(?:import_module|__import__|find_spec)\(\s*["\']([\w.]+)["\']', src):
        if m in mods:
            out.add(m)
    for m in re.findall(r'_st\(\s*["\']([\w.]+)["\']', src):
        if m in mods:
            out.add(m)
    return out


def main():
    mods = collect_modules()
    # 反向索引：目录 -> 模块
    by_dir = defaultdict(list)
    for m, p in mods.items():
        by_dir[m.split('.')[0] if '.' in m else '(root)'].append(m)

    # 生产入口：smalltools 外的所有 .py（AutoQuant/core/app assets）+ smalltools 根入口 + daemon
    roots_files = []
    for pat in ('AutoQuant/**/*.py', 'core/**/*.py',
                'app/src/main/assets/usecases/*.py', 'cloud/**/*.py'):
        for p in glob.glob(os.path.join(ROOT, pat), recursive=True):
            if any(k in p for k in ('dist', 'build', '__pycache__')):
                continue
            roots_files.append(p)
    roots_files += glob.glob(os.path.join(TOOLS, 'publish_candidates.py'))
    roots_files += glob.glob(os.path.join(TOOLS, 'daemon', '*.py'))

    reachable = set()
    q = deque()
    for p in roots_files:
        for m in parse_imports(p, mods):
            if m not in reachable:
                reachable.add(m)
                q.append(m)
    while q:
        m = q.popleft()
        p = mods.get(m)
        if not p:
            continue
        for dep in parse_imports(p, mods):
            if dep not in reachable:
                reachable.add(dep)
                q.append(dep)

    unused = sorted(set(mods) - reachable)
    summary = defaultdict(lambda: {'used': 0, 'unused': 0})
    for m in mods:
        d = m.split('.')[0] if '.' in m else '(root)'
        summary[d]['used' if m in reachable else 'unused'] += 1

    res = {
        'generated': __import__('time').strftime('%Y-%m-%d %H:%M:%S'),
        'total_modules': len(mods),
        'reachable': len(reachable),
        'unreachable': len(unused),
        'by_dir': dict(sorted(summary.items(), key=lambda kv: -(kv[1]['used'] + kv[1]['unused']))),
        'unreachable_list': unused,
    }
    out = os.path.join(ROOT, 'data', 'stats', 'script_usage_audit.json')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(res, f, ensure_ascii=False, indent=1)

    print('模块总数 %d：生产可达 %d，仅离线/未被引用 %d' %
          (len(mods), len(reachable), len(unused)))
    print('\n%-14s %6s %6s' % ('目录', '在用', '未引用'))
    for d, v in res['by_dir'].items():
        if v['used'] + v['unused'] < 3:
            continue
        print('%-14s %6d %6d' % (d, v['used'], v['unused']))
    print('\n结果 ->', out)


if __name__ == '__main__':
    main()
