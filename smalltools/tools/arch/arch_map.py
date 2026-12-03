# -*- coding: utf-8 -*-
# 架构地图生成器（2026-10-25）
# 扫描 XML / Kotlin / AutoQuant，生成 .codebuddy/skills/stock-arch-map/reference/ 下的
#   PIPELINES.md（pipeline 与 usecase 引用关系 + 节点/边数 + 状态）
#   UI_MAP.md   （APK UI 到 usecase 的调用点；exe Tab 复用的 smalltools 模块）
# 改完 XML / 新增 usecase / 新增 exe Tab 后重跑本脚本，skill 文档即同步。
# 用法：python smalltools/arch/arch_map.py [--check]   （--check 只报差异不写盘）
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import glob
import os
import re
import sys
import xml.etree.ElementTree as ET

ROOT = _ROOT
US = os.path.join(ROOT, 'app', 'src', 'main', 'assets', 'usecases')
KT = os.path.join(ROOT, 'app', 'src', 'main', 'java')
AQ = os.path.join(ROOT, 'AutoQuant')
OUTDIR = os.path.join(ROOT, '.codebuddy', 'skills', 'stock-arch-map', 'reference')


def _links(text):
    # 大写方言：<Link>子元素</Link> 或 <Link source=/from= 属性>
    n_upper = len(re.findall(r'<Link>', text))
    n_upper += len(re.findall(r'<Link[^>]*\b(?:source|from)=', text))
    # 小写方言：<linkList><link from= to= />
    n_lower = len(re.findall(r'<link[^>]*\b(?:source|from)=', text))
    return n_upper + n_lower


def scan_xml():
    rows = []
    for f in sorted(glob.glob(os.path.join(US, '*.xml'))):
        base = os.path.basename(f)
        txt = open(f, encoding='utf-8', errors='ignore').read()
        try:
            root = ET.fromstring(txt)
        except Exception as e:                      # noqa: BLE001
            rows.append(dict(file=base, kind='?', id='PARSE_ERROR', nodes=0,
                             links=0, refs=[], err=str(e)[:60]))
            continue
        is_usecase = root.tag.lower() == 'usecase'
        nodes = len(root.findall('.//Node')) + len(root.findall('.//node'))
        refs = [os.path.basename(r) for r in re.findall(r'<pipeline\s+ref=\x22([^\x22]+)', txt)]
        rows.append(dict(file=base, kind='usecase' if is_usecase else 'pipeline',
                         id=root.get('id') or '', nodes=nodes,
                         links=_links(txt), refs=refs, err=''))
    return rows


def used_by(rows):
    m = {}
    for r in rows:
        if r['kind'] == 'usecase':
            for ref in r['refs']:
                m.setdefault(ref, []).append(r['file'])
    return m


def scan_kotlin():
    out = []
    for f in glob.glob(os.path.join(KT, '**', '*.kt'), recursive=True):
        lines = open(f, encoding='utf-8', errors='ignore').read().splitlines()
        for i, l in enumerate(lines):
            if l.strip().startswith(('*', '//', '/*')):
                continue                            # 跳过注释/KDoc 示例
            if 'UseCaseLoader.run(' in l or 'markSources(' in l:
                out.append((os.path.basename(f), i + 1, l.strip()[:120]))
    return sorted(out)


def scan_autoquant():
    out = []
    for f in sorted(glob.glob(os.path.join(AQ, '**', '*.py'), recursive=True)):
        t = open(f, encoding='utf-8', errors='ignore').read()
        mods = sorted(set(re.findall(r'^\s*(?:from|import)\s+(_(?!_)[a-z0-9_]+)', t, re.M)))
        if mods:
            out.append((os.path.relpath(f, AQ), mods))
    return out


def build_pipelines_md():
    rows = scan_xml()
    ub = used_by(rows)
    L = ['# Pipeline 与 usecase 全景（自动生成，勿手改）', '',
         '重跑：python smalltools/arch/arch_map.py', '',
         '## usecase（入口，被 UI 调用）', '',
         '| usecase | 步骤数 | 引用 pipeline |', '|---|---|---|']
    for r in rows:
        if r['kind'] == 'usecase':
            L.append('| %s | %d | %s |' % (r['file'], len(r['refs']),
                                           ', '.join(r['refs']) or '（无）'))
    L += ['', '## pipeline（DAG 本体）', '',
          '| pipeline | 节点 | 边 | 被哪些 usecase 引用 |', '|---|---|---|---|']
    for r in rows:
        if r['kind'] == 'pipeline':
            n = '0（运行时注入）' if r['nodes'] == 0 else str(r['nodes'])
            L.append('| %s | %s | %d | %s |' % (r['file'], n, r['links'],
                                               ', '.join(sorted(ub.get(r['file'], []))) or '**未引用**'))
    bad = [r for r in rows if r['err']]
    if bad:
        L += ['', '## 解析失败', '']
        for r in bad:
            L.append('- %s: %s' % (r['file'], r['err']))
    return chr(10).join(L) + chr(10)


def build_ui_md():
    L = ['# UI 到功能的映射（自动生成，勿手改）', '',
         '重跑：python smalltools/arch/arch_map.py', '',
         '## APK（Kotlin 调用点）', '',
         '| 文件 | 行 | 调用 |', '|---|---|---|']
    for f, ln, s in scan_kotlin():
        L.append('| %s | %d | %s |' % (f, ln, s.replace('|', '/')))
    L += ['', '## exe / AutoQuant（复用的 smalltools 模块）', '',
          '| 文件 | 引入的 _模块 |', '|---|---|']
    for f, mods in scan_autoquant():
        L.append('| %s | %s |' % (f, ', '.join(mods)))
    return chr(10).join(L) + chr(10)


def main():
    check = '--check' in sys.argv
    os.makedirs(OUTDIR, exist_ok=True)
    docs = {'PIPELINES.md': build_pipelines_md(), 'UI_MAP.md': build_ui_md()}
    for name, txt in docs.items():
        p = os.path.join(OUTDIR, name)
        old = open(p, encoding='utf-8').read() if os.path.exists(p) else ''
        changed = (old != txt)
        if not check:
            open(p, 'w', encoding='utf-8', newline=chr(10)).write(txt)
        print('%-14s %s  (%d 字节)' % (name, 'CHANGED' if changed else 'same', len(txt)))
    print('输出目录：%s' % OUTDIR)


if __name__ == '__main__':
    main()
