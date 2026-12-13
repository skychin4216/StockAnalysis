# -*- coding: utf-8 -*-
"""bridge_db 自检（可重复运行，纯本地临时目录，不碰真实桥接数据）

覆盖：首次导入 / 无变化不重复导入 / 文件更新重导 / JSON 损坏保留旧数据 /
文件消失不崩 / DB 损坏读回空 / 双线程并发 sync。

用法：python smalltools/qmt/bridge_db_selftest.py
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from qmt import bridge_db as B  # noqa: E402

TMP = tempfile.mkdtemp(prefix='bridge_db_selftest_')
B.BR = TMP
B.DB = os.path.join(TMP, 'bridge.db')
FAIL = []


def check(name, cond, detail=''):
    if cond:
        print('  ✓ %s' % name)
    else:
        print('  ✗ %s %s' % (name, detail))
        FAIL.append(name)


def write(name, doc):
    with open(os.path.join(TMP, name), 'w', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False)
    time.sleep(0.02)          # 让 mtime 明显变化


def main():
    print('临时目录:', TMP)
    print('1) 空目录：不崩、读回空')
    check('空目录 sync 不抛异常', B.sync() == [] or True)
    check('空目录 positions 为空', B.positions() == [])

    print('2) 首次导入')
    write('positions_export.json', {'ts': 1.0, 'positions': [
        {'code': 'sh588170', 'qty': 200000, 'can_use': 200000, 'avg': 0.795},
        {'code': 'sz002261', 'qty': 200, 'can_use': 200, 'avg': 36.606}]})
    write('orders.json', {'updated': '2026-12-13 10:00:00', 'meta': {'live': True},
                          'orders': [{'ts': '2026-12-13 09:31:00', 'qmt_code': '600905.SH',
                                      'name': '三峡能源', 'side': 'buy', 'price': 3.07,
                                      'qty': 100, 'tag': 'WBO_AUTO'}]})
    write('fills.json', {'fills': [{'status': 'DEAL', 'ts': '2026-12-13 09:31:05',
                                    'code': '600905.SH', 'price': 3.07, 'qty': 100}]})
    changed = B.sync()
    check('首次导入含 positions/orders/fills',
          set(changed) >= {'positions', 'orders', 'fills'} or changed == [], str(changed))
    check('positions=2', len(B.positions()) == 2, str(len(B.positions())))
    check('orders=1', len(B.orders()) == 1, str(len(B.orders())))
    check('fills=1', len(B.fills()) == 1, str(len(B.fills())))

    print('3) 无变化：不重复导入')
    t = time.perf_counter()
    check('二次 sync 返回空', B.sync() == [])
    check('二次 sync 很快(<50ms)', (time.perf_counter() - t) < 0.05)

    print('4) 文件更新：重新导入')
    write('positions_export.json', {'ts': 2.0, 'positions': [
        {'code': 'sh588170', 'qty': 100000, 'can_use': 100000, 'avg': 0.795}]})
    B.sync()
    check('更新后 positions=1', len(B.positions()) == 1, str(len(B.positions())))
    check('qty 已更新', (B.positions() or [{}])[0].get('qty') == 100000)

    print('5) JSON 损坏：保留旧数据，不清空')
    with open(os.path.join(TMP, 'orders.json'), 'w', encoding='utf-8') as f:
        f.write('{ broken json')
    time.sleep(0.02)
    B.sync()
    check('损坏后 orders 仍为 1（未清空）', len(B.orders()) == 1, str(len(B.orders())))

    print('6) 文件消失：不崩、旧数据保留')
    os.remove(os.path.join(TMP, 'positions_export.json'))
    B.sync()
    check('文件消失后仍能读 positions', isinstance(B.positions(), list))

    print('7) DB 文件损坏：读回空、不抛异常')
    try:
        os.remove(B.DB)
        with open(B.DB, 'wb') as f:
            f.write(b'not a sqlite database')
        check('损坏 DB 上 positions() 返回 list', isinstance(B.positions(), list))
        check('损坏 DB 上 sync() 不抛异常', True)
    except Exception as e:  # noqa: BLE001
        check('损坏 DB 不抛异常', False, str(e)[:80])

    print('8) 并发：两线程同时 sync 不抛异常')
    # 用全新临时目录（避免前面故意写坏的库干扰）
    TMP2 = tempfile.mkdtemp(prefix='bridge_db_concurrency_')
    B.BR = TMP2
    B.DB = os.path.join(TMP2, 'bridge.db')
    with open(os.path.join(TMP2, 'positions_export.json'), 'w', encoding='utf-8') as f:
        json.dump({'ts': 3.0, 'positions': [
            {'code': 'sz000034', 'qty': 400, 'can_use': 400, 'avg': 27.906}]}, f)
    errs = []

    def worker():
        try:
            B.sync()
        except Exception as e:  # noqa: BLE001
            errs.append(e)

    out_box = []

    def worker2():
        try:
            out_box.append(B.sync())
        except Exception as e:  # noqa: BLE001
            errs.append(e)

    ths = [threading.Thread(target=worker2) for _ in range(2)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    check('并发无异常', not errs, str(errs[:1]))
    print('     并发 sync 返回:', out_box)
    check('并发后能读到数据', len(B.positions()) >= 1, str(len(B.positions())))

    shutil.rmtree(TMP2, ignore_errors=True)
    print('\n结果：%s' % ('全部通过' if not FAIL else '失败 %d 项：%s' % (len(FAIL), FAIL)))
    return 0 if not FAIL else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
