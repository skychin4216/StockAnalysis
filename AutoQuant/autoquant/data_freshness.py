# -*- coding: utf-8 -*-
"""exe 数据保鲜（2026-09-15）：打开 exe 自动把 K线缓存/公共库补到最新交易日。

背景（用户 2026-09-15 反馈）：
  exe 打包时把 data/kline_store.json、_records 等静态附进包
  （--add-data），运行期从不更新 → exe 里跑选股时 SAR/均线等指标
  基于打包日旧数据计算，与实时行情完全对不上（SAR 完全匹配不上）。

本模块在两个时机触发增量刷新（幂等，只补缺失日期）：
  1. GUI 启动：run_gui.py 后台 daemon 线程调用 start_background()；
  2. 远程任务：remote_runner 在 select.run / select.dry / push.round
     任务前同步调用 refresh_once()（fresh 任务本身不需要）。

刷新内容（不止 K 线）：
  - _update_cache_inc.main(["--workers", N])：
      · K线增量（批量实时快路径 ~20s + 多源日K兜底）→ 覆盖包内缓存；
      · 同步 upsert 到 exe 同级 data/market_data.db（_market_db frozen 路径，
        2026-09-15 起 exe 侧公共库持久化在 exe 旁，不再指向临时目录）。

源码模式（非 frozen）默认跳过——PC 守护 _publish_candidates 已按时刻表
维护同一份缓存与库；如需手动可调 refresh_once(force_source=True)。

用法：
    from autoquant.data_freshness import start_background, refresh_once
    start_background()          # GUI：后台线程，不阻塞窗口
    refresh_once(workers=10)    # 任务前：同步跑一轮
关闭：GUI 加 --no-refresh 参数，或环境变量 AQ_NO_AUTO_REFRESH=1。
"""
import os
import sys
import threading
import time

IS_FROZEN = bool(getattr(sys, "frozen", False))
_LOCK = threading.Lock()
_RUNNING = threading.Event()


def _log(msg):
    line = "[data_freshness] %s" % msg
    print(line, flush=True)
    try:
        try:
            from .logger import get_logger
        except ImportError:
            from logger import get_logger
        get_logger("data_freshness").info(msg)
    except Exception:
        pass


def _ensure_smalltools_path():
    """源码模式：smalltools 无 __init__.py，import 前需进 sys.path。"""
    here = os.path.dirname(os.path.abspath(__file__))
    st = os.path.normpath(os.path.join(here, "..", "..", "smalltools"))
    if os.path.isdir(st) and st not in sys.path:
        sys.path.insert(0, st)


def refresh_once(workers=10, force_source=False, timeout_note=True):
    """同步跑一轮 K线增量刷新；返回 True=执行了刷新。幂等（已是最新则秒回）。

    frozen 模式默认执行；源码模式需 force_source=True（避免与守护重复跑）。
    """
    if not IS_FROZEN and not force_source:
        return False
    if not _LOCK.acquire(blocking=False):
        _log("已有刷新在进行中，跳过本次触发")
        return False
    _RUNNING.set()
    t0 = time.time()
    try:
        _ensure_smalltools_path()
        import _update_cache_inc
        _log("开始增量刷新 K线缓存/公共库（workers=%d）…" % workers)
        _update_cache_inc.main(["--workers", str(workers)])
        _log("刷新完成，耗时 %.0fs" % (time.time() - t0))
        return True
    except Exception as e:
        _log("刷新失败（不影响后续用现有数据）: %r" % e)
        return False
    finally:
        _RUNNING.clear()
        _LOCK.release()


def start_background(workers=10):
    """GUI 启动后台保鲜线程：失败静默，绝不阻塞/带崩主窗口。"""
    if os.environ.get("AQ_NO_AUTO_REFRESH") == "1":
        _log("AQ_NO_AUTO_REFRESH=1，跳过启动保鲜")
        return None
    if not IS_FROZEN:
        _log("源码模式跳过（PC 守护维护缓存；手动刷新请调 refresh_once(force_source=True)）")
        return None

    def _worker():
        try:
            refresh_once(workers=workers)
        except Exception as e:  # 双保险：线程内异常不外泄
            _log("后台线程异常: %r" % e)

    th = threading.Thread(target=_worker, name="data-freshness", daemon=True)
    th.start()
    _log("已启动后台保鲜线程（GUI 打开即自动补数据到最新交易日）")
    return th
