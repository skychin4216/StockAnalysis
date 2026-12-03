# -*- coding: utf-8 -*-
"""批次迁移一体化：git mv → 引导块（os/sys 之后）→ 全仓引用改写。

用法：python smalltools/tmp/migrate.py <map.json>
"""
import glob
import json
import os
import re
import subprocess
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
SKIP = {'\\.git', '__pycache__', '\\build', '\\.gradle', '\\.idea', 'node_modules', '\\dist', '\\data'}
EXTS = {'.py', '.md', '.bat', '.ps1', '.spec', '.json', '.txt', '.yml', '.yaml', '.kt'}
MAXSZ = 3 * 1024 * 1024


def read(p):
    with open(p, 'r', encoding='utf-8', errors='ignore', newline='') as f:
        return f.read()


def write(p, s):
    with open(p, 'w', encoding='utf-8', newline='') as f:
        f.write(s)


def ensure_boot(path):
    raw = read(path)
    nl = '\r\n' if '\r\n' in raw else '\n'
    lines = raw.split(nl)
    # 摘掉旧块
    for i, ln in enumerate(lines):
        if ln.startswith('TOOLS = os.path.dirname(os.path.dirname'):
            if i + 3 < len(lines) and lines[i + 3].startswith('sys.path.insert'):
                del lines[i:i + 4]
            break
    body = nl.join(lines)
    if 'os.path.' not in body and 'sys.path' not in body and 'HERE' not in body:
        return False
    want_here = 'HERE' in body
    want_uhere = '_HERE' in body
    block = ['TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))',
             'ROOT = os.path.dirname(TOOLS)']
    if want_uhere:
        block.append('_HERE = TOOLS')
    block.append('HERE = TOOLS')
    block.append('sys.path.insert(0, TOOLS)')
    has_os = re.search(r'^import os\b|^import os,', body, re.M) is not None
    has_sys = re.search(r'^import .*\bsys\b|^from sys import', body, re.M) is not None
    if not has_os:
        block.insert(0, 'import os')
    if not has_sys:
        block.insert(0, 'import sys')
    ins = None
    heads = ''.join('import os' + nl + 'import sys' + nl).count('')
    for i, ln in enumerate(lines[:80]):
        if re.match(r'^import (os|sys)\b', ln) or re.match(r'^import .*\bsys\b', ln):
            ins = i + 1
    if ins is None:
        fi = [i for i, ln in enumerate(lines[:60]) if ln.startswith('from __future__')]
        if fi:
            ins = fi[-1] + 1
        else:
            ins = 0
    lines[ins:ins] = block
    write(path, nl.join(lines))
    return True


def iter_repo():
    for dp, dn, fn in os.walk(ROOT):
        full = dp + os.sep
        dn[:] = [d for d in dn if not any(s.strip('\\') == d for s in SKIP)]
        for f in fn:
            p = os.path.join(dp, f)
            if os.path.splitext(f)[1].lower() not in EXTS:
                continue
            try:
                if os.path.getsize(p) <= MAXSZ:
                    yield p
            except OSError:
                pass


def build_rules(mapping):
    out = []
    for group, mods in mapping.items():
        for mod in sorted(mods, key=len, reverse=True):
            esc = re.escape(mod)
            out.append((mod, [
                (re.compile(r'smalltools([/\\])' + esc + r'\.py'),
                 r'smalltools\1' + group + r'\1' + mod + '.py'),
                (re.compile(r'(?<![\w.])smalltools\.' + esc + r'\b'),
                 'smalltools.' + group + '.' + mod),
                (re.compile(r'^([ \t]*)import[ \t]+' + esc + r'([ \t]+as[ \t]+\w+)?[ \t]*(#.*)?\r?$', re.M),
                 r'\1from ' + group + r' import ' + mod + r'\2 \3'),
                (re.compile(r'^([ \t]*)from[ \t]+' + esc + r'[ \t]+import[ \t]+', re.M),
                 r'\1from ' + group + '.' + mod + r' import '),
                (re.compile(r'(["\'])(' + esc + r')\.py(["\'])'),
                 lambda m, g=group: m.group(1) + g + '/' + m.group(2) + '.py' + m.group(3)),
            ]))
    return out


def main():
    mapping = json.loads(read(sys.argv[1]))
    for group, mods in mapping.items():
        os.makedirs(os.path.join(TOOLS, group), exist_ok=True)
        init = os.path.join(TOOLS, group, '__init__.py')
        if not os.path.exists(init):
            write(init, '')
        for mod in mods:
            src = os.path.join(TOOLS, mod + '.py')
            dst = os.path.join(TOOLS, group, mod + '.py')
            if os.path.exists(src):
                r = subprocess.run(['git', 'mv', src, dst], cwd=ROOT, capture_output=True, text=True)
                if r.returncode:
                    print('MVFAIL', mod, r.stderr.strip()[:80])
            ensure_boot(dst)
            print('moved+boot', group + '/' + mod)
    rules = build_rules(mapping)
    changed = 0
    for p in iter_repo():
        try:
            s = read(p)
        except Exception:
            continue
        o = s
        for mod, rs in rules:
            if mod not in s:
                continue
            for pat, rep in rs:
                s = pat.sub(rep, s)
        if s != o:
            write(p, s)
            changed += 1
    print('refs changed', changed)


if __name__ == '__main__':
    main()
