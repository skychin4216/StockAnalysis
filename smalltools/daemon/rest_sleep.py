# -*- coding: utf-8 -*-
"""休市日原地休眠（2026-12-14 根治「周一 08:00 没人拉起」）。

## 为什么需要
2026-12-06 用户口径「非交易日就没必要运行了」→ `publish` / `scan` / `holdings_flow`
在休市日直接 `return`，进程退出。但退出后**没有任何可靠机制**在下一交易日 08:00
把守护拉起来：
  · `daemon_ctl.py rest-wait` 只在手工执行时存在（不常驻）；
  · `daemon_guard.py` 的 08:55 计划任务需手工 `schtasks` 注册，一直没注册；
  · `watchdog.py` 当时未纳入受管清单、也没进开机自启 → 无人接管。
结果：2026-12-13（周六）收盘自动退出后，12-14（周一）08:00 三个盘段守护全停，
当天盘前情报/竞价选股全没跑。**这已是第三次复发**（12-08、12-13、12-14）。

## 做法
休市日不退出，改为「原地休眠到下一交易日 08:00 再继续」：
  · 进程常驻但不干活，成本≈0（一个长 sleep），不依赖任何外部拉起器；
  · 休眠期间每 5 分钟写一行心跳日志，避免 `status_all` 判 `stale` 后被看门狗误重启；
  · 机器睡眠/休眠后 `time.sleep` 会被拉长，每轮按目标时刻重算剩余秒数，醒来自动对齐；
  · `stop` / Ctrl+C 直接杀进程即可中断。

## 用法
```python
from daemon.rest_sleep import sleep_to_next_open
...
if _skip_rest:
    sleep_to_next_open(log)     # 醒来即下一交易日 08:00
    continue
```
`log` 是各守护自己的日志函数（签名 `log(str)`）；不传则静默。
"""
import datetime
import time

HEARTBEAT_SEC = 300.0       # 休眠期心跳间隔（防 stale 误判）
MAX_SLEEP_SEC = 300.0       # 单次 sleep 上限（便于按墙钟重算/响应中断）


def _next_open(now):
    """下一交易日 08:00；日历不可用时按「下一个工作日」兜底。"""
    try:
        from trade import trade_calendar as _tc
        return _tc.next_trading_at(now, 8, 0)
    except Exception:                                            # noqa: BLE001
        d = now.date() + datetime.timedelta(days=1)
        while d.weekday() >= 5:
            d += datetime.timedelta(days=1)
        return datetime.datetime.combine(d, datetime.time(8, 0))


def sleep_to_next_open(log=None, tag=""):
    """睡到下一交易日 08:00 返回。返回实际醒来时刻。"""
    def _log(msg):
        if log:
            try:
                log(msg)
            except Exception:                                    # noqa: BLE001
                pass

    now = datetime.datetime.now()
    target = _next_open(now)
    _log("[%s] 非交易日休市 → 原地休眠到 %s 08:00（不再退出进程，"
         "避免下一交易日无人拉起）" % (now.strftime("%m-%d %H:%M"),
                                       target.strftime("%m-%d")))
    last_hb = 0.0
    while True:
        now = datetime.datetime.now()
        left = (target - now).total_seconds()
        if left <= 0:
            break
        if time.time() - last_hb >= HEARTBEAT_SEC:
            _log("[%s] 休市休眠中（剩余 %.1f 小时），%s 08:00 自动恢复"
                 % (now.strftime("%m-%d %H:%M"), left / 3600.0, target.strftime("%m-%d")))
            last_hb = time.time()
        time.sleep(min(MAX_SLEEP_SEC, max(5.0, left)))
    woke = datetime.datetime.now()
    _log("[%s] 休市休眠结束 → 恢复盘段节奏" % woke.strftime("%m-%d %H:%M"))
    return woke
