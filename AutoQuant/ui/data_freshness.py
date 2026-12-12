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
    from ui.data_freshness import start_background, refresh_once
    start_background()          # GUI：后台线程，不阻塞窗口
    refresh_once(workers=10)    # 任务前：同步跑一轮
关闭：GUI 加 --no-refresh 参数，或环境变量 AQ_NO_AUTO_REFRESH=1。

性能口径（2026-12-06 实测）：workers=10 时后台保鲜在启动约 90s 后把 CPU 打到
398~428%（10 线程全池增量）、RSS 在 0.9~2.3GB 反复波动，影响主界面响应；
默认改为 4，可用 AQ_REFRESH_WORKERS 覆盖（1~16）。后台线程不阻塞窗口，
并发度降低只会让刷新慢一些，不改变数据口径与幂等性。
"""
import gc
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
    """源码模式：smalltools 无 _init__.py，import 前需进 sys.path。"""
    here = os.path.dirname(os.path.abspath(__file__))
    st = os.path.normpath(os.path.join(here, "..", "..", "smalltools"))
    if os.path.isdir(st) and st not in sys.path:
        sys.path.insert(0, st)


def _default_workers():
    """后台保鲜并发度：2026-12-09 由 4 降到 2。

    真机冒烟：exe 启动后台保鲜后 RSS 达 2.0GB（VMS 3.6GB）；并发 4 会同时
    持有 4 份全历史 K 线片段。降为 2 牺牲少量刷新速度换峰值内存。
    需要更快可用 AQ_REFRESH_WORKERS=4 覆盖。
    """
    try:
        n = int(os.environ.get("AQ_REFRESH_WORKERS", "1"))
    except (TypeError, ValueError):
        n = 2
    return max(1, min(n, 16))


def refresh_once(workers=None, force_source=False, timeout_note=True):
    """同步跑一轮 K线增量刷新；返回 True=执行了刷新。幂等（已是最新则秒回）。

    frozen 模式默认执行；源码模式需 force_source=True（避免与守护重复跑）。
    """
    if workers is None:
        workers = _default_workers()
    if not IS_FROZEN and not force_source:
        return False
    if not _LOCK.acquire(blocking=False):
        _log("已有刷新在进行中，跳过本次触发")
        return False
    _RUNNING.set()
    t0 = time.time()
    try:
        _ensure_smalltools_path()
        from ingest import update_cache_inc as _update_cache_inc 
        _log("开始增量刷新 K线缓存/公共库（workers=%d）…" % workers)
        _update_cache_inc.main(["--workers", str(workers)])
        _refresh_shards_after()
        _log("刷新完成，耗时 %.0fs" % (time.time() - t0))
        return True
    except Exception as e:
        _log("刷新失败（不影响后续用现有数据）: %r" % e)
        return False
    finally:
        _RUNNING.clear()
        _LOCK.release()


def _refresh_shards_after():
    """保鲜后同步刷新「按票分片缓存」（2026-12-12）。

    合并持仓/做T页只读分片（毫秒级）而不解析 400MB 全库。
    保鲜线程改写 kline_store.json 后，源文件指纹会变 → 分片被标记为过期。
    这里补一次增量刷新（只重写末根日期变化的几十只），把指纹对齐回去。
    """
    try:
        from kline.kline_store import refresh_shards, load_store
        store = load_store()
        r = refresh_shards(store)
        _log("分片增量刷新：改写 %d 只 / 共 %d 只"
             % (r.get("changed", 0), r.get("codes", 0)))
    except Exception as e:  # noqa: BLE001
        _log("分片增量刷新失败（不影响主功能，分片会退回过期数据）: %r" % e)


def start_background(workers=None):
    """GUI 启动后台保鲜线程：失败静默，绝不阻塞/带崩主窗口。"""
    if workers is None:
        workers = _default_workers()
    if os.environ.get("AQ_NO_AUTO_REFRESH") == "1":
        _log("AQ_NO_AUTO_REFRESH=1，跳过启动保鲜")
        return None
    if not IS_FROZEN:
        _log("源码模式跳过（PC 守护维护缓存；手动刷新请调 refresh_once(force_source=True)）")
        return None

    def _worker():
        try:
            refresh_once(workers=workers)
            # 刷新时会把全历史 kline_store 读进内存；结束立刻归还缓存，
            # 避免 GUI 常驻后 RSS 一直挂在高位。
            gc.collect()
        except Exception as e:  # 双保险：线程内异常不外泄
            _log("后台线程异常: %r" % e)

    th = threading.Thread(target=_worker, name="data-freshness", daemon=True)
    th.start()
    _log("已启动后台保鲜线程（GUI 打开即自动补数据到最新交易日）")
    return th
