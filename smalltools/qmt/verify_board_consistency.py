# -*- coding: utf-8 -*-
"""主板判据一致性校验（2026-12-14）。

## 为什么需要

QMT 的策略文件是**客户端加密的单文件**，跑在 QMT 自己的 Python 环境里，
不能 `import smalltools.util.stock_filter`。所以 `core/qmt/WBO.py::_is_main_board`
只能保留一份**等价实现**。

「等价」不能靠人工保证 —— 本脚本把 QMT 那份函数从源码里抽出来 exec，
再用同一组用例与 `stock_filter.is_main_board()` 逐条比对，任何漂移立刻报错。

用法：
    python smalltools/qmt/verify_board_consistency.py          # 比对，非零退出=漂移
    python smalltools/qmt/verify_board_consistency.py -v       # 打印每条用例
"""
from __future__ import print_function

import argparse
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, 'smalltools')
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

from util.stock_filter import is_main_board as pc_main_board  # noqa: E402

QMT_SRC = os.path.join(ROOT, 'core', 'qmt', 'WBO.py')

# 覆盖：主板 / 创业板 / 科创 / 北交 / B股 / 指数 / ETF，两种代码格式
CASES = [
    # 沪主板
    '600519.SH', 'sh600519', '600519', 'SH601318', '601318.SH',
    '603259.SH', '605499.SH',
    # 深主板
    '000001.SZ', 'sz000001', '002281.SZ', '003816.SZ', '001979.SZ',
    # 创业板（用户明确不能买）
    '300750.SZ', 'sz300750', '301001.SZ', '300750',
    # 科创板
    '688981.SH', 'sh688981', '689009.SH',
    # 北交所
    '430047.BJ', 'bj430047', '830799.BJ', '871981.BJ', '920002.BJ',
    # 指数
    '000001.SH', 'sh000001', '399006.SZ', 'sz399006', '000300.SH',
    # B 股
    '900901.SH', 'sh900901', '200011.SZ', 'sz200011',
    # ETF / LOF / 基金
    '510300.SH', 'sh510300', '159915.SZ', 'sz159915', '512880.SH', '161725.SZ',
]


def load_qmt_func():
    """从 core/qmt/WBO.py 源码里抽出 `_is_main_board` 并 exec 出来。"""
    src = open(QMT_SRC, encoding='utf-8').read()
    m = re.search(r'^def _is_main_board\(code\):\n(?:.*\n)*?(?=^\S)', src, re.M)
    if not m:
        raise SystemExit('找不到 core/qmt/WBO.py::_is_main_board')
    ns = {}
    exec(compile(m.group(0), '<qmt_is_main_board>', 'exec'), ns)
    return ns['_is_main_board']


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('-v', '--verbose', action='store_true')
    args = ap.parse_args()
    qmt = load_qmt_func()
    bad = []
    for c in CASES:
        a = bool(pc_main_board(c))
        b = bool(qmt(c))
        if a != b:
            bad.append((c, a, b))
        if args.verbose or a != b:
            print('%-12s PC=%-5s QMT=%-5s %s' % (c, a, b, '' if a == b else '<<< 漂移'))
    print('\n用例 %d 条，漂移 %d 条' % (len(CASES), len(bad)))
    if bad:
        print('请把 core/qmt/WBO.py::_is_main_board 改成与 stock_filter.is_main_board 同判据')
        sys.exit(1)
    print('✅ PC / QMT 主板判据一致')


if __name__ == '__main__':
    main()
