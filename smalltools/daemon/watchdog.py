#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""守护看门狗（保活核心 / 防挂死）。

每 INTERVAL 秒做三层巡检：
  ① 探针自检（2026-12-16 新增）：**先确认探针自己能不能用**，不能用就整轮跳过并告警。
     - 2026-12-15 事故：IDE 沙箱内 tasklist/psutil 探测失效 → 把「探不到」当成「全灭了」
       → 每 60 秒派生一批注定秒退的重复实例（scan/responder/qmt_heartbeat 各被拉起 27~33 次）。
       - 根治：`daemon_health.probe_self_test()` 看得到「自己」才允许判断别人；
         探针失效 → **不动手**（绝不派生实例），只写告警。
  ② 进程级保活：对 DAEMONS 调 start_one()，**确认死了**才拉起（自愈崩溃）。
     - 存活判定用 `daemon_health.probe_alive()` 的三态：ALIVE / DEAD / UNKNOWN。
       UNKNOWN（探不到）**不等于 DEAD**，一律不动手。
  ③ 挂死探测（2026-10-07 新增）：进程在但「不干活」也重启——
     - data_api：直接 HTTP 探 127.0.0.1:8888/health（端口卡死的一线检测）；
     - 其余守护：扫 status_all() 的 state=="stale"（日志心跳超时→疑假死）。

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
from daemon import daemon_health as DH   # noqa: E402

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

# 2026-12-24：防止 Windows Modern Standby（空闲超时）冻结全部守护。
# 当天 13:29:56 系统进入 Modern Standby，20:40:43 才唤醒 → 8 个守护 14:32~14:34 集体停跳，
# 且无 Python 崩溃日志。SetThreadExecutionState 不需要管理员权限，仅交易日保活。
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


def keep_awake(active):
    """交易日阻止系统进入现代待机；休市日释放。返回是否调用成功。"""
    try:
        import ctypes
        flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if active else 0)
        return bool(ctypes.windll.kernel32.SetThreadExecutionState(flags))
    except Exception:  # noqa: BLE001
        return False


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
    _probe_fail_streak = 0
    _start_fail_ts = {}     # 2026-12-18：守护名 → 上次 start_one 失败时间（失败退避 120s）
    # 2026-12-16：进入循环**之前**先写一次心跳 —— 否则启动自验（25s 窗口）
    # 可能赶不上首轮循环而把健康的 watchdog 当卡死杀掉。
    try:
        DH.write_heartbeat("watchdog", probe_fail_streak=0, phase="starting")
    except Exception:                                        # noqa: BLE001
        pass
    try:
        while True:
            try:
                # 2026-12-16：watchdog 自己也写独立心跳（否则启动自验会误判它「未建立心跳」
                # → 把它当卡死杀掉。自验是「进程活着且在推进」，watchdog 每轮写一次即达标）。
                DH.write_heartbeat("watchdog", probe_fail_streak=_probe_fail_streak)
                # 2026-12-23：每轮推进 QMT 全池 1m 分钟历史补数（幂等，pending 时等待，
                # done 时发下一批；从今天起逐日累积，供时段做T方向 A/B）
                try:
                    from qmt import qmt_minute_backfill as _MB
                    _MB.step()
                except Exception:  # noqa: BLE001
                    pass
                # 2026-12-16 ① 探针自检门槛 —— 「探不到」绝不等于「进程死了」。
                # 探针失效时本轮**完全不动手**（不拉起、不重启），只写告警：
                # 否则会重演 2026-12-15 的重复拉起事故（每 60s 派生注定秒退的实例）。
                _st = DH.probe_self_test()
                if not _st["ok"]:
                    _probe_fail_streak += 1
                    if _probe_fail_streak <= 3 or _probe_fail_streak % 10 == 0:
                        print("[watchdog] ⚠ 探针自检失败（第 %d 次）→ 本轮跳过，不拉起任何守护：%s"
                              % (_probe_fail_streak, _st["detail"]), flush=True)
                    DH.ops_note("probe_failed",
                                "streak=%d detail=%s" % (_probe_fail_streak, _st["detail"]))
                    time.sleep(INTERVAL)
                    continue
                if _probe_fail_streak:
                    print("[watchdog] 探针恢复（第 %d 次失败后）" % _probe_fail_streak, flush=True)
                    DH.ops_note("probe_recovered", "streak=%d" % _probe_fail_streak)
                    _probe_fail_streak = 0

                # 2026-12-14：休市日只守夜不动手（等 rest_day() 翻 False）；盘段型守护
                # 还要等到当天 08:00 —— 这两条就是「周末退出后周一没人拉起」的根治点。
                rest = dc.rest_day()
                keep_awake(not rest)
                now = _dt.datetime.now()
                early = now.hour < _START_HOUR
                for d in dc.DAEMONS:
                    if d["name"] == "watchdog":
                        continue                                     # 不自己拉自己
                    if rest:
                        continue                                     # 休市日全部交给 rest_day 判定
                    if d["name"] in _SESSION_DAEMONS and early:
                        continue                                     # 盘段型 08:00 前不点灯
                    # 2026-12-16：三态存活判定 —— 只有「确认死了」才拉起。
                    # UNKNOWN（探不到）→ 跳过本守护，绝不派生实例。
                    _alive = DH.probe_alive(d["name"])
                    if _alive["state"] == DH.UNKNOWN:
                        DH.ops_note("probe_unknown",
                                    "%s: %s" % (d["name"], _alive.get("detail")))
                        continue
                    if _alive["state"] == DH.ALIVE:
                        continue                                     # 活着 → 不动
                    try:
                        # 2026-12-18：启动失败要可见 + 退避（原来 ok=False 静默丢弃 →
                        # 子进程卡死时每 ~87s 盲目重拉起一次，整段时间日志里只有「publish 启动」空行）。
                        _fail_gap = time.time() - _start_fail_ts.get(d["name"], 0)
                        if _fail_gap < 120:
                            continue
                        r = dc.start_one(d)
                        msg = r.get("msg", "")
                        if r.get("ok") and msg not in _SKIP_MSGS:
                            print("[watchdog] 拉起 %s: %s" % (d["name"], msg), flush=True)
                            _start_fail_ts.pop(d["name"], None)
                        elif not r.get("ok"):
                            _start_fail_ts[d["name"]] = time.time()
                            print("[watchdog] 拉起 %s 失败: %s（120s 后重试）" % (
                                d["name"], msg), flush=True)
                            try:
                                DH.ops_note("watchdog_start_fail",
                                            "%s: %s" % (d["name"], msg))
                            except Exception:                    # noqa: BLE001
                                pass
                    except Exception:                            # noqa: BLE001
                        traceback.print_exc()

                # ② 挂死探测（休市日不做：没有活干，stale 无意义）
                # 2a. data_api 直接 HTTP 健康探（端口卡死一线检测）
                da = next((x for x in dc.DAEMONS if x["name"] == "data_api"), None)
                if not rest and da is not None and not _probe_data_api():
                    _maybe_restart(dc, da, "HTTP /health 无响应")

                # 2b. 通用 stale 扫（relay 等日志心跳超时→疑假死）
                # 2026-12-16：优先看**独立心跳文件**（daemon_health.write_heartbeat），
                # 只有心跳文件也没有/也陈旧时才退回日志 mtime 判定。
                # 原因：日志 mtime 不是可靠心跳（日志不写 ≠ 进程死了），
                # 这就是「心跳过期 529 分钟」的误报来源。
                if not rest:
                    try:
                        for s in dc.status_all():
                            if s.get("state") != "stale" or s.get("name") == "watchdog":
                                continue
                            _nm = s.get("name")
                            _hb_age = DH.heartbeat_age_min(_nm)
                            if _hb_age is not None:
                                # 有独立心跳 → 以它为准（age 小于阈值说明在干活）
                                if _hb_age <= (s.get("stale_min") or dc.stale_limit()):
                                    continue
                                d = next((x for x in dc.DAEMONS if x["name"] == _nm), None)
                                if d:
                                    _maybe_restart(dc, d,
                                                   "心跳文件超时 %s 分钟" % _hb_age)
                                continue
                            # 无独立心跳文件 → 老口径（日志 mtime）
                            d = next((x for x in dc.DAEMONS if x["name"] == _nm), None)
                            if d:
                                _maybe_restart(dc, d, "心跳超时 stale")
                    except Exception:                            # noqa: BLE001
                        traceback.print_exc()
            except Exception:                                    # noqa: BLE001
                traceback.print_exc()
            time.sleep(INTERVAL)
    finally:
        keep_awake(False)
        try:
            if lk is not None:
                import msvcrt
                msvcrt.locking(lk.fileno(), msvcrt.LK_UNLCK, 1)
                lk.close()
        except Exception:                                        # noqa: BLE001
            pass


if __name__ == "__main__":
    main()
