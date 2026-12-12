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


def _code_files():
    """扫「会真正调 usecase」的代码文件（跳过编译产物/dist/legacy）。"""
    out = []
    pats = [(os.path.join(ROOT, 'smalltools'), 'py', 'PC'),
            (os.path.join(AQ), 'py', 'AQ'),
            (os.path.join(KT), 'kt', 'APK'),
            (US, 'py', 'DAG')]
    for base, ext, area in pats:
        for f in glob.glob(os.path.join(base, '**', '*.' + ext), recursive=True):
            p = os.path.abspath(f).replace(chr(92), '/')
            if '/build/' in p or '/dist/' in p or '/_legacy/' in p or '/__pycache__/' in p:
                continue
            out.append((f, area))
    return out


# 手写台账：确认「预留未接线」但保留的 usecase（不许再当孤儿删）
PRESERVED = {
    'inst_holding': '机构持仓池：PC 只读 data/_inst_holdings.json，usecase 留着等接线（2026-12-08 用户要求入册）',
}


def scan_usecase_refs(rows):
    """每个 usecase id 在 PC/AQ/APK/DAG 代码里的引用点（file:line）。"""
    ids = [r['id'] for r in rows if r['kind'] == 'usecase' and r['id']]
    # 引号字面量（UseCaseRunner("x") / PeriodPlan("x")）或 id_usecase / id_pipeline 形态；
    # 裸词不算（Python 变量 `common` 曾造成 79 处误报）。
    pats = {i: re.compile(
        r'''["']''' + re.escape(i) + r'''["']'''
        r'|' + re.escape(i) + r'(?=_(?:usecase|pipeline|dag)\b)') for i in ids}
    hits = {i: [] for i in ids}
    for f, area in _code_files():
        rel = os.path.relpath(f, ROOT).replace(chr(92), '/')
        try:
            lines = open(f, encoding='utf-8', errors='ignore').read().splitlines()
        except OSError:
            continue
        for ln, text in enumerate(lines, 1):
            s = text.strip()
            if s.startswith(('*', '//', '#', '/*')):
                continue                      # 注释/文档示例不算入口
            for i, pat in pats.items():
                if pat.search(text):
                    hits[i].append((area, rel, ln))
    return hits


def build_entry_map_md():
    """usecase → 谁在调（PC/EXE/APK/DAG）+ 孤儿判定（自动生成，勿手改）。"""
    rows = scan_xml()
    hits = scan_usecase_refs(rows)
    node_of = {}
    for r in rows:
        if r['kind'] == 'usecase':
            node_of[r['file']] = r['nodes']
    L = ['# usecase → 入口 映射（自动生成，勿手改）', '',
         '重跑：`python smalltools/tools/arch/arch_map.py`',
         '',
         '> 口径：只统计**代码里的真实字符串引用**（跳过注释/编译产物/dist）。',
         '> PC 列 = `smalltools/**` + `AutoQuant/**` 的引用点合计（两侧最终都调 smalltools 的节点实现，',
         '> 拆开只会误导；要看具体在哪，看「首个调用点」列）。',
         '> `phase_*` 家族由运行时按「周期 × 三态」拼 id（PC `usecase_screen` / APK `UseCaseLoader.resolvePhaseId`），',
         '> 查不到字面量属正常，不算孤儿。判孤儿前先看本表「状态」列。',
         '',
         '| usecase | 文件 | PC（合计） | APK | DAG | 状态 | 首个调用点 |',
         '|---|---|---|---|---|---|---|']
    orphans = []
    preserved = []
    diff = []
    for r in rows:
        if r['kind'] != 'usecase':
            continue
        i = r['id']
        h = hits.get(i, [])
        cnt = {a: len([x for x in h if x[0] == a]) for a in ('PC', 'AQ', 'APK', 'DAG')}
        dynamic = i.startswith('phase_')
        if sum(cnt.values()):
            state = '已接线'
        elif i in PRESERVED:
            state = '预留未接线（台账允许，勿删）'
            preserved.append((i, r['file'], PRESERVED[i]))
        elif dynamic:
            state = '动态生成（按周期×三态拼 id）'
        else:
            state = '**无代码引用（孤儿候选）**'
            orphans.append((i, r['file']))
        first = ''
        for pref in ('APK', 'PC', 'DAG', 'AQ'):
            got = [x for x in h if x[0] == pref]
            if got:
                first = '%s:%d（%s）' % (got[0][1], got[0][2], got[0][0])
                break
        # PC 不分 smalltools / AutoQuant：二者最终都调 smalltools 的节点实现，
        # 拆开统计只会让人误以为「AQ 里那套没走 smalltools」（2026-12-08 用户指出）。
        L.append('| `%s` | %s | %d | %d | %d | %s | %s |' % (
            i, r['file'], cnt['PC'] + cnt['AQ'], cnt['APK'], cnt['DAG'],
            state, first or '—'))
        # 端差异：PC 侧（smalltools+AutoQuant）有、APK 为 0，或反之（phase_* 动态家族跳过）
        pc_n = cnt['PC'] + cnt['AQ']
        if not dynamic and ((pc_n and not cnt['APK']) or (cnt['APK'] and not pc_n)):
            diff.append((i, pc_n, cnt['APK']))
    L += ['', '## 端差异（一侧有引用、另一侧为 0；先看是不是『可视化/回测专用』）', '',
          '| usecase | PC 合计 | APK | 说明 |', '|---|---|---|---|']
    if diff:
        for i, pn, an in diff:
            why = ('回测/工作台专用（PC 跑，APK 无对应页）' if pn and not an
                   else 'APK 直调（PC 由周期路由/节点复用间接覆盖）')
            L.append('| `%s` | %d | %d | %s |' % (i, pn, an, why))
    else:
        L.append('| （无） | 0 | 0 | — |')
    L += ['', '## 孤儿候选（有代码引用=0；删除前先人工确认是否『预留未接线』）', '']
    if orphans:
        for i, f in orphans:
            L.append('- `%s`（%s）' % (i, f))
    else:
        L.append('- （无）')
    if preserved:
        L += ['', '## 预留未接线（手写台账，勿删）', '',
              '| usecase | 文件 | 说明 |', '|---|---|---|']
        for i, f, why in preserved:
            L.append('| `%s` | %s | %s |' % (i, f, why))
    L += ['', '## 已知『看似孤儿但不是』的类型（历史踩坑）', '',
          '| 类型 | 例子 | 为什么不是孤儿 |', '|---|---|---|',
          '| 代码直接 import 算法模块，不经 DAG | `wbo_short` 曾走 `scan_short()`（2026-12-08 已改走 UseCaseRunner） | 入口在 `.py` 里而不在 XML |',
          '| 别的 usecase 的 `<pipeline ref>` 被复用 | `phase_*` 共用 `phase_c_score_pipeline.xml` | 被引用方是 pipeline 不是 usecase |',
          '| APK 用一次性 `UseCaseLoader.run("id")` | `signal_ttrade` / `signal_unwind`（`HoldingsMergedFragment`） | 字符串在 Kotlin 里，不在 assets |',
          '| 只在 exe 工作台跑 | `etf_pure_screen` / `sector_ambush_*` | 入口在 `AutoQuant/ui/**` |', '']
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
    docs = {'PIPELINES.md': build_pipelines_md(), 'UI_MAP.md': build_ui_md(),
            'USECASE_ENTRY_MAP.md': build_entry_map_md()}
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
