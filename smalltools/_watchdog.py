#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""守护看门狗（保活核心 / 护连接）。

每 INTERVAL 秒调用 daemon_ctl.start_all() 做幂等巡检：对某守护，若 pid 文件失效且进程
扫描也找不到实例，则拉起；已运行的原样跳过。因此某个守护崩溃后，下一轮（≤INTERVAL 秒）
即被自动拉起，APK↔PC 连接不中断（对应「中继不可达 / 读取失败」类故障的自愈）。

设计要点：
  - 单例：启动时用 _watchdog.lock 排他锁，重复启动自动退出（避免多个看门狗互相抢）。
  - 主循环吞掉一切异常并 sleep，进程绝不退出（比 Windows 计划任务的分钟重复更可靠，
    本机 schtasks 的 minute/daily 重复实测不触发）。
  - 仅在实际拉起某守护时才打印，避免刷屏。
停止：python _daemon_ctl.py stop watchdog  （或杀掉本进程）
"""
import os
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

INTERVAL = 60
LOCK = os.path.join(HERE, "_watchdog.lock")

# start_one 返回的「无需动作」消息，遇到这些不打日志
_SKIP_MSGS = ("已在运行", "已在运行(接管)", "已在运行(锁内复核)", "其他 start 进行中，跳过")


def _already_running():
    """尝试获取单例锁；拿到锁返回 (False, lockfile)；否则 (True, None)。"""
    try:
        import msvcrt
    except Exception:                                            # noqa: BLE001
        return False, None
    try:
        f = open(LOCK, "a+")
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        return False, f
    except Exception:                                            # noqa: BLE001
        return True, None


def main():
    running, lk = _already_running()
    if running:
        print("[watchdog] 已有实例在运行，退出", flush=True)
        return
    import _daemon_ctl as dc
    print("[watchdog] 启动，每 %ds 巡检一次（单例）" % INTERVAL, flush=True)
    try:
        while True:
            try:
                for d in dc.DAEMONS:
                    try:
                        r = dc.start_one(d)
                        msg = r.get("msg", "")
                        if r.get("ok") and msg not in _SKIP_MSGS:
                            print("[watchdog] 拉起 %s: %s" % (d["name"], msg), flush=True)
                    except Exception:                            # noqa: BLE001
                        traceback.print_exc()
            except Exception:                                    # noqa: BLE001
                traceback.print_exc()
            time.sleep(INTERVAL)
    finally:
        try:
            if lk is not None:
                import msvcrt
                msvcrt.locking(lk.fileno(), msvcrt.LK_UNLCK, 1)
                lk.close()
        except Exception:                                        # noqa: BLE001
            pass


if __name__ == "__main__":
    main()
