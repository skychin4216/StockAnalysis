# -*- coding: utf-8 -*-
"""切分支 / 合并前的「假冲突」预处理（2026-12-04）。

背景：仓库里有两类文件会让 `git checkout/merge/reset` 报
「Your local changes to ... would be overwritten」：
  1. **git-crypt 加密文件**（`data/_trade_orders.jsonl` 等）——工作区明文/索引密文；
  2. **被 .gitattributes 固定 eol 的文本文件**（`*.py` 全 CRLF）——被工具以 LF 重写后
     归一化前后不一致。

本脚本做两件事，然后你就能正常 checkout/merge：
  1. `git update-index --refresh`（刷新 mtime 缓存，清掉「仅时间戳变化」的假修改）；
  2. 对下列文件逐个 `git diff --quiet`：不干净就 `git add`（用 clean filter 重新生成
     规范内容：加密文件重新加密、文本文件按 eol 归一），再 `git restore --staged`，
     这样工作区不变、索引恢复一致。

用法：
    python smalltools/tools/verify/git_prep_switch.py            # 只处理列表内文件
    python smalltools/tools/verify/git_prep_switch.py --check    # 只检查不修改
    python smalltools/tools/verify/git_prep_switch.py --all      # 处理全部假修改
"""
import argparse
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
# 已知会假冲突的文件（加密 + eol 敏感）
KNOWN = [
    'smalltools/util/secrets_util.py',
    'data/_trade_orders.jsonl',
    'data/_trade_orders.json',
    'data/_auto_positions.json',
    'data/_paper_account.json',
    'data/_pick_codes.json',
]


def git(*args, cwd=ROOT):
    return subprocess.run(['git'] + list(args), cwd=cwd, capture_output=True, text=True)


def dirty_files():
    r = git('status', '--porcelain')
    out = []
    for ln in (r.stdout or '').splitlines():
        if len(ln) < 4:
            continue
        path = ln[3:].strip().strip('"')
        if ' -> ' in path:
            path = path.split(' -> ')[-1].strip('"')
        out.append(path)
    return out


def main():
    ap = argparse.ArgumentParser(description='切分支前清理 git 假冲突')
    ap.add_argument('--check', action='store_true', help='只检查，不改动')
    ap.add_argument('--all', action='store_true', help='处理全部假修改（不只是已知加密/eol 文件）')
    a = ap.parse_args()

    git('update-index', '--refresh')
    dirty = dirty_files()
    targets = [p for p in dirty if a.all or p.replace('\\', '/') in KNOWN]
    others = [p for p in dirty if p not in targets]

    if not targets:
        print('✓ 无假冲突文件（可直接 checkout / merge）')
        if others:
            print('  另有 %d 个真实改动未处理：%s' % (len(others), others[:5]))
        return 0

    print('发现 %d 个疑似假冲突：' % len(targets))
    for p in targets:
        if a.check:
            print('  -', p)
            continue
        git('add', '--', p)
        git('restore', '--staged', '--', p)
        still = git('diff', '--quiet', '--', p).returncode != 0
        print('  %s %s' % ('仍不一致' if still else '已对齐  ', p))

    if a.check:
        print('\n去掉 --check 即可修复。')
    elif others:
        print('\n注意：以下 %d 个文件是真实改动，不会被处理：%s' % (len(others), others[:5]))
    return 0


if __name__ == '__main__':
    sys.exit(main())
