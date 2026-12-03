# -*- coding: utf-8 -*-
"""跨进程文件锁（单一事实源）。

用途：量化下单的 check→place→log 临界区、预算池占用必须跨进程串行，
避免「计划任务守护 + GUI exe + 手工 CLI」三方同时调用 place_buys 时对同一票重复下单、
各自从配置读到完整预算导致超买。

- Windows: msvcrt.locking(LK_NBLCK) 非阻塞抢锁，抢不到可跳过（不等待，避免守护卡死）。
- POSIX:   fcntl.flock(LOCK_EX | LOCK_NB)。
- 锁文件本身不删（删了会导致多进程各自新建inode、锁失效），只持有文件句柄。

用法：
    from tools.proc_lock import try_lock
    with try_lock("resonance_order") as got:
        if not got:
            return  # 别的进程正在下单，本轮跳过
        ... 临界区 ...
"""
from __future__ import print_function
import contextlib
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_LOCK_DIR = os.path.join(_ROOT, "data", "_locks")


def lock_path(tag):
    """锁文件路径（固定 tag → 固定 inode）。"""
    try:
        os.makedirs(_LOCK_DIR, exist_ok=True)
    except Exception:
        pass
    return os.path.join(_LOCK_DIR, "_%s.lock" % tag)


@contextlib.contextmanager
def try_lock(tag):
    """非阻塞跨进程锁。yield True=抢到锁；False=已被占用（调用方应跳过）。
    任何平台异常都降级为 yield True（宁可退化为进程内串行，也不能让下单链路因锁崩溃）。"""
    path = lock_path(tag)
    fh = None
    got = True
    try:
        fh = open(path, "a+b")
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            except Exception:
                got = False
        else:
            import fcntl
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except Exception:
                got = False
    except Exception:
        got = True  # 锁机制不可用 → 放行（退化为无跨进程保护，但保证功能可用）
    try:
        yield got
    finally:
        if fh is not None:
            try:
                if got:
                    if os.name == "nt":
                        import msvcrt
                        fh.seek(0)
                        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                fh.close()
            except Exception:
                pass
