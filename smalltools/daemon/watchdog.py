#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""守护看门狗（保活核心 / 防挂死）。

每 INTERVAL 秒做两层巡检：
  ① 进程级保活：对 DAEMONS 调 start_one()，pid 没了就拉起（自愈崩溃）。
  ② 挂死探测（2026-10-07 新增）：进程在但「不干活」也重启——
     - data_api：直接 HTTP 探 127.0.0.1:8888/health（端口卡死的一线检测）；
     - 其余守护：扫 status_all() 的 state=="stale"（日志心跳超时→疑假死）。
  2026-10-07 事故：data_api 在 13:44 远程控制子系统未初始化完即卡死，
  进程存活但 :8888 不响应，导致 APK 远程命令卡 7 小时才"到达"。
  旧的看门狗只做①，抓不到②；现已补齐。

设计要点：
  - 单例：_watchdog.lock 排他锁，重复启动自动退出（避免多个看门狗互相抢）。
  - 主循环吞掉一切异常并 sleep，进程绝不退出（比 Windows 计划任务的分钟重复更可靠，
    本机 schtasks 的 minute/daily 重复实测不触发）。
  - 同一守护 5 分钟内不重复重启（RESTART_COOLDOWN，防抖动风暴）。
  - 仅在实际拉起/重启某守护时才打印，避免刷屏。
停止：杀掉本进程（或删除 _watchdog.lock 后重启）
"""
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time
import traceback
import urllib.error
import urllib.request

if HERE not in sys.path:
    sys.path.insert(0, HERE)
from util import bootstrap as _bs_path # noqa: E402
_bs_path.ensure_path()

INTERVAL = 60
LOCK = os.path.join(HERE, "_watchdog.lock")
HEALTH_TIMEOUT = 3.0       # data_api 健康探测超时（秒）
RESTART_COOLDOWN = 300     # 同一守护重启用冷却（秒），防抖动风暴
_DATA_API_HEALTH = "http://127.0.0.1:8888/health"

# 2026-12-14：盘段型守护（选股/情报/持仓流）只在交易日 08:00 之后拉起。
# 否则周一 00:00 一过 rest_day 变 False，就会在凌晨把三个盘段守护全部点亮空转一夜。
# bridge/responder 保持交易日 24h（APK 远程命令/消息应答夜间也要能通）。
_SESSION_DAEMONS = ("publish", "scan", "holdings_flow")
_START_HOUR = 8

# start_one 返回的「无需动作」消息，遇到这些不打日志
_SKIP_MSGS = ("已在运行", "已在运行(接管)", "已在运行(锁内复核)", "其他 start 进行中，跳过")

_restart_ts = {}           # name -> 上次重启 epoch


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


def _probe_data_api():
    """data_api :8888 是否存活（HTTP /health 秒级响应）。"""
    try:
        req = urllib.request.Request(_DATA_API_HEALTH)
        with urllib.request.urlopen(req, timeout=HEALTH_TIMEOUT) as resp:
            return resp.status == 200
    except Exception:                                            # noqa: BLE001
        return False


def _maybe_restart(dc, d, reason):
    """对疑似挂死的守护做 stop+start，带冷却。"""
    name = d["name"]
    now = time.time()
    last = _restart_ts.get(name, 0)
    if now - last < RESTART_COOLDOWN:
        return
    print("[watchdog] %s 疑似挂死（%s），重启中…" % (name, reason), flush=True)
    try:
        dc.stop_one(d)
    except Exception:                                            # noqa: BLE001
        traceback.print_exc()
    try:
        r = dc.start_one(d)
        print("[watchdog] %s 重启: %s" % (name, r.get("msg", "")), flush=True)
    except Exception:                                            # noqa: BLE001
        traceback.print_exc()
    _restart_ts[name] = time.time()


def main():
    running, lk = _already_running()
    if running:
        print("[watchdog] 已有实例在运行，退出", flush=True)
        return
    from daemon import daemon_ctl as dc 
    import datetime as _dt
    print("[watchdog] 启动，每 %ds 巡检（含挂死探测）" % INTERVAL, flush=True)
    try:
        while True:
            try:
                # 2026-12-14：休市日只守夜不动手（等 rest_day() 翻 False）；盘段型守护
                # 还要等到当天 08:00 —— 这两条就是「周末退出后周一没人拉起」的根治点。
                rest = dc.rest_day()
                now = _dt.datetime.now()
                early = now.hour < _START_HOUR
                for d in dc.DAEMONS:
                    if d["name"] == "watchdog":
                        continue                                     # 不自己拉自己
                    if rest:
                        continue                                     # 休市日全部交给 rest_day 判定
                    if d["name"] in _SESSION_DAEMONS and early:
                        continue                                     # 盘段型 08:00 前不点灯
                    try:
                        r = dc.start_one(d)
                        msg = r.get("msg", "")
                        if r.get("ok") and msg not in _SKIP_MSGS:
                            print("[watchdog] 拉起 %s: %s" % (d["name"], msg), flush=True)
                    except Exception:                            # noqa: BLE001
                        traceback.print_exc()

                # ② 挂死探测（休市日不做：没有活干，stale 无意义）
                # 2a. data_api 直接 HTTP 健康探（端口卡死一线检测）
                da = next((x for x in dc.DAEMONS if x["name"] == "data_api"), None)
                if not rest and da is not None and not _probe_data_api():
                    _maybe_restart(dc, da, "HTTP /health 无响应")

                # 2b. 通用 stale 扫（relay 等日志心跳超时→疑假死）
                if not rest:
                    try:
                        for s in dc.status_all():
                            if s.get("state") == "stale" and s.get("name") != "watchdog":
                                d = next((x for x in dc.DAEMONS if x["name"] == s["name"]), None)
                                if d:
                                    _maybe_restart(dc, d, "心跳超时 stale")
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
