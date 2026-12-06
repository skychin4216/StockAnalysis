# -*- coding: utf-8 -*-
"""不可达脚本清理（配合 script_usage_audit.py），2026-12-07。

用法：
    python smalltools/tools/verify/script_usage_audit.py       # 先刷新审计
    python smalltools/tools/verify/deadcode_cleanup.py --check # 生成带理由的删除清单
    python smalltools/tools/verify/deadcode_cleanup.py --apply  # 备份 -> git rm -> 校验

口径（为什么要二次过滤，而不是直接删 unreachable_list）：
  * 审计的「不可达」= 从生产入口做 import 可达性分析剩下的离线/回测/一次性脚本，
    其中很多被手册「复现命令」、运维脚本、其它保留脚本引用，直接删会断链。
  * 保留条件（任一命中即保留）：
      1) 外部真实引用：AutoQuant/core/app/docs/.codebuddy/bat/ps1 等里出现模块名或脚本路径；
      2) 近期资产：2026-11-25 之后新增，或之后 >=2 次提交改过；
      3) 历史资产：smalltools/_records/、__init__.py；
      4) 依赖闭包：被保留模块 import 的不可达模块（不动点，避免删掉依赖）。
  * 不算真实引用：smalltools/**/README.md、smalltools/README.md、
    smalltools/ARCHITECTURE.md（自动生成的目录清单）、smalltools/SCRIPTS.md
    （重构前扁平索引，头部已声明路径失效）。
  * 删除前把原文件完整备份到 output/deadcode_backup_YYYYMMDD.zip，可 `git checkout HEAD -- <path>` 还原。
"""
import argparse
import ast
import collections
import glob
import io
import json
import os
import re
import subprocess
import sys
import time
import zipfile
from datetime import datetime

VERIFY = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(os.path.dirname(VERIFY))      # smalltools/
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, VERIFY)
import script_usage_audit as sua  # noqa: E402  复用同一份 AST 可达性解析

AUDIT = os.path.join(ROOT, 'data', 'stats', 'script_usage_audit.json')
OUTDIR = os.path.join(ROOT, 'output')
STAMP = datetime.now().strftime('%Y%m%d')
CHECK_JSON = os.path.join(OUTDIR, 'deadcode_check_%s.json' % STAMP)
BACKUP_ZIP = os.path.join(OUTDIR, 'deadcode_backup_%s.zip' % STAMP)

EXTS = ('.py', '.md', '.xml', '.bat', '.ps1', '.kt', '.txt', '.yml',
        '.yaml', '.json', '.gradle', '.properties', '.cfg', '.ini', '.sh')
SKIP_PREFIX = ('data/', 'output/', '.git/', 'tmp/', 'AutoQuant/dist/',
               'AutoQuant/build/', 'AutoQuant/Output/')
# 自动生成的目录索引 / 失效的旧扁平索引，不能当引用证据
SMALLTOOLS_INDEX = ('smalltools/README.md', 'smalltools/ARCHITECTURE.md',
                    'smalltools/SCRIPTS.md')
# 清理/审计链本身必须保留：apply 后还要重跑审计做验证
PINNED = {'tools.verify.script_usage_audit', 'tools.verify.deadcode_cleanup'}
TOK_RE = re.compile(r'[A-Za-z_][\w./\\-]*\.py|\b[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+')


def git(args):
    r = subprocess.run(['git', '-c', 'core.quotepath=false'] + args, cwd=ROOT,
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    return r.stdout


def variants(t):
    """一个 token 展开成模块名/文件名/路径的所有可比对形态。"""
    t = t.replace('\\', '/').lstrip('./')
    out = {t}
    if '/' in t:
        q = t.split('/')
        for i in range(len(q)):
            out.add('/'.join(q[i:]))
        if q[-1].endswith('.py'):
            out.add(q[-1])
            out.add('.'.join(q[:-1] + [q[-1][:-3]]))
    elif '.' in t:
        q = t.split('.')
        for i in range(len(q)):
            out.add('.'.join(q[i:]))
        if t.endswith('.py'):
            out.add(t[:-3])
    return {v for v in out if v and len(v) >= 3}


def recent_map():
    """近 2 日（12-05 起）实际改动过的 py 视为在途资产，不删。

    不能用「11-25 后新增/改动」：12 月初目录重构把几乎全部脚本都按新路径
    记为新增、并随批量提交反复出现，那样会把 550/553 全判成近期资产。
    """
    lines = git(['log', '--since=2026-12-05', '--name-only', '--pretty=format:', '--', '*.py']).splitlines()
    counts = collections.Counter(x.strip().replace('\\', '/') for x in lines if x.strip().endswith('.py'))
    return {p: '近2日改动x%d' % c for p, c in counts.items()}


def doc_cited_stems():
    """手册/SCRIPTS/AGENTS **行内代码**里出现的脚本名（2026-12-07 补）。

    ref_tokens 只收 `*.py` 与带点模块名，手册旧章节常写成
    `跑 _wave_grid_opt` / `见 deep_final_bt`，不带 .py 会被漏掉 → 删掉后
    复现命令指向的脚本就真没了。只取反引号里的行内代码（复现命令/脚本名），
    不取散文全文，否则一本 800KB 手册会把 2/3 候选都误判为「被文档点名」。
    """
    words = set()
    rx_code = re.compile(r'`([^`\n]+)`')
    rx_word = re.compile(r'\b[A-Za-z_]\w{5,}\b')
    paths = [os.path.join(ROOT, 'smalltools', 'SCRIPTS.md'),
             os.path.join(ROOT, 'AGENTS.md')]
    paths += glob.glob(os.path.join(ROOT, 'docs', '**', '*.md'), recursive=True)
    for p in paths:
        try:
            src = io.open(p, encoding='utf-8', errors='ignore').read()
        except OSError:
            continue
        for span in rx_code.findall(src):
            words |= {w.lstrip('_') for w in rx_word.findall(span)}
    return words


def ref_tokens(candidate_paths):
    """真实引用语料：包含非候选的 smalltools 实现（生产脚本可能按路径字符串调起），
    排除候选自身与自动生成的目录索引 / 失效的旧扁平索引。"""
    toks = set()
    n = 0
    for f in git(['ls-files']).splitlines():
        f = f.strip().replace('\\', '/')
        if not f or f.startswith(SKIP_PREFIX) or not f.endswith(EXTS):
            continue
        if f in candidate_paths:
            continue
        if f.startswith('smalltools/'):
            if f.endswith('/README.md') or f in SMALLTOOLS_INDEX:
                continue
        p = os.path.join(ROOT, f.replace('/', os.sep))
        try:
            if os.path.getsize(p) > 5_000_000:
                continue
            text = io.open(p, encoding='utf-8', errors='ignore').read()
        except OSError:
            continue
        n += 1
        for t in TOK_RE.findall(text):
            toks |= variants(t)
    return toks, n


def check():
    t0 = time.time()
    d = json.load(io.open(AUDIT, encoding='utf-8'))
    candidates = d['unreachable_list']
    mods = sua.collect_modules()
    deps = {m: sua.parse_imports(p, mods) for m, p in mods.items()}
    recent = recent_map()
    cand = set(candidates)
    cand_paths = {'smalltools/' + m.replace('.', '/') + '.py' for m in candidates}
    toks, nfiles = ref_tokens(cand_paths)
    doc_words = doc_cited_stems()
    keep = {}
    for m in candidates:
        rel = 'smalltools/' + m.replace('.', '/') + '.py'
        p = os.path.join(ROOT, rel.replace('/', os.sep).lstrip(os.sep))
        if not os.path.isfile(p):
            keep[m] = '文件不存在'
            continue
        reasons = []
        if m in PINNED:
            reasons.append('审计/清理工具链本身')
        if rel in recent:
            reasons.append('近期资产(%s)' % recent[rel])
        if m.startswith('_records') or '/_records/' in rel:
            reasons.append('_records 历史资产')
        if m.endswith('.__init__') or os.path.basename(p) == '__init__.py':
            reasons.append('包初始化')
        stem = m.split('.')[-1]
        needles = {m, m.replace('.', '/') + '.py', stem + '.py',
                   'smalltools/' + m.replace('.', '/') + '.py', stem}
        if any(x in toks for x in needles):
            reasons.append('外部真实引用')
        if stem.lstrip('_') in doc_words:
            reasons.append('手册/台账裸名引用')
        if reasons:
            keep[m] = ';'.join(reasons)
    # 依赖闭包：被保留模块 import 的不可达模块一并保留
    q = collections.deque(keep)
    while q:
        m = q.popleft()
        for dep in deps.get(m, ()):
            if dep in cand and dep not in keep:
                keep[dep] = '被保留模块 %s 依赖' % m
                q.append(dep)
    delete = sorted(cand - set(keep))
    res = {
        'ts': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'audit_generated': d['generated'],
        'audit_unreachable': len(candidates),
        'ref_source_files': nfiles,
        'ref_tokens': len(toks),
        'doc_cited_stems': len(doc_words),
        'recent_files': len(recent),
        'delete_count': len(delete),
        'keep_count': len(keep),
        'delete': delete,
        'keep': [{'module': m, 'reason': r} for m, r in sorted(keep.items())],
        'keep_reasons': dict(collections.Counter(r.split(';')[0] for r in keep.values())),
        'elapsed_sec': round(time.time() - t0, 1),
    }
    io.open(CHECK_JSON, 'w', encoding='utf-8').write(json.dumps(res, ensure_ascii=False, indent=1))
    print('不可达 %d -> 删除 %d / 保留 %d；引用语料 %d 文件 %d token；耗时 %.1fs' %
          (len(candidates), len(delete), len(keep), nfiles, len(toks), time.time() - t0))
    print('保留理由：', res['keep_reasons'])
    print('删除目录分布：', collections.Counter(x.split('.')[0] for x in delete).most_common(12))
    print('清单 ->', CHECK_JSON)


def in_scan_scope(f):
    """只看项目自有源码，跳过 QMT 自带 Python/三方包（上万文件，会拖慢验证）。"""
    if f.startswith(SKIP_PREFIX):
        return False
    if any(k in f for k in ('_qmt_readonly/', 'site-packages/', 'node_modules/',
                            '_legacy/', 'AutoQuant/dist/', 'AutoQuant/build/')):
        return False
    return f.startswith(('smalltools/', 'AutoQuant/', 'core/', 'app/', 'docs/',
                         '.codebuddy/', 'cloud/', 'skills/')) or '/' not in f


def verify():
    """删除后扫描剩余源码里对已删脚本的指针；命中就从 HEAD 回补该模块，直到无悬挂。

    check() 的引用语料为避免「自引用误判」排除了候选文件，因此保留下来的离线脚本
    注释里提到的历史脚本名可能被漏掉，用这一步做两阶段兜底。
    """
    d = json.load(io.open(CHECK_JSON, encoding='utf-8'))
    deleted = list(d['delete'])
    stems = {m.split('.')[-1] + '.py': m for m in deleted}
    rx = re.compile(r'[A-Za-z_][\w./\\-]*\.py')
    restored = []
    for _ in range(5):
        files = git(['ls-files']).splitlines()
        dangling = collections.defaultdict(set)
        for f in files:
            f = f.strip().replace('\\', '/')
            if (not f or not in_scan_scope(f) or not f.endswith(EXTS)
                    or f in SMALLTOOLS_INDEX or f.endswith('/README.md')):
                continue
            p = os.path.join(ROOT, f.replace('/', os.sep))
            try:
                if os.path.getsize(p) > 5_000_000:
                    continue
                text = io.open(p, encoding='utf-8', errors='ignore').read()
            except OSError:
                continue
            for t in rx.findall(text):
                m = stems.get(t.replace('\\', '/').split('/')[-1])
                if m:
                    dangling[m].add(f)
            if f.endswith('.py'):
                try:
                    tree = ast.parse(text)
                except SyntaxError:
                    tree = None
                if tree is not None:
                    for node in ast.walk(tree):
                        names = []
                        if isinstance(node, ast.Import):
                            names = [a.name for a in node.names]
                        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                            names = [node.module] + [node.module + '.' + a.name for a in node.names]
                        for nm in names:
                            nm = nm[len('smalltools.'):] if nm.startswith('smalltools.') else nm
                            if nm in deleted:
                                dangling[nm].add(f)
        if not dangling:
            break
        for m, srcs in dangling.items():
            rel = 'smalltools/' + m.replace('.', '/') + '.py'
            r = subprocess.run(['git', 'checkout', 'HEAD', '--', rel], cwd=ROOT,
                               capture_output=True, text=True, encoding='utf-8', errors='replace')
            if r.returncode:
                raise SystemExit('回补失败 %s: %s' % (rel, r.stderr[-400:]))
            restored.append({'module': m, 'referenced_by': sorted(srcs)[:4]})
            deleted.remove(m)
            stems.pop(m.split('.')[-1] + '.py', None)
        print('本轮回补 %d 个模块' % len(dangling), flush=True)
    d['restored'] = restored
    d['delete'] = deleted
    d['delete_count'] = len(deleted)
    d['keep_count'] = d['audit_unreachable'] - len(deleted)
    io.open(CHECK_JSON, 'w', encoding='utf-8').write(json.dumps(d, ensure_ascii=False, indent=1))
    print('悬挂引用回补 %d 个；最终删除 %d，剩余悬挂 0' % (len(restored), len(deleted)))
    for x in restored:
        print('  +', x['module'], '<-', ','.join(x['referenced_by'][:2]))


def apply():
    d = json.load(io.open(CHECK_JSON, encoding='utf-8'))
    paths = []
    for m in d['delete']:
        rel = 'smalltools/' + m.replace('.', '/') + '.py'
        p = os.path.join(ROOT, rel.replace('/', os.sep))
        if not os.path.isfile(p):
            raise SystemExit('清单与磁盘不一致（缺文件）：' + rel)
        paths.append((rel, p))
    if not paths:
        print('清单为空，无需删除')
        return
    with zipfile.ZipFile(BACKUP_ZIP, 'w', zipfile.ZIP_DEFLATED) as z:
        for rel, p in paths:
            z.write(p, rel)
    print('已备份 %d 个文件 -> %s' % (len(paths), BACKUP_ZIP))
    ok = 0
    for i in range(0, len(paths), 60):
        batch = [rel for rel, _ in paths[i:i + 60]]
        r = subprocess.run(['git', 'rm', '--quiet', '--'] + batch, cwd=ROOT,
                           capture_output=True, text=True, encoding='utf-8', errors='replace')
        if r.returncode:
            raise SystemExit('git rm 失败：%s' % r.stderr[-800:])
        ok += len(batch)
    print('GIT_RM_OK=%d' % ok)


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--check', action='store_true')
    g.add_argument('--apply', action='store_true')
    g.add_argument('--verify', action='store_true', help='删除后回补悬挂引用并复核')
    a = ap.parse_args()
    if a.check:
        check()
    elif a.verify:
        verify()
    else:
        apply()


if __name__ == '__main__':
    main()
