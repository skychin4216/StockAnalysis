"""AutoQuant 量化分析系统启动脚本（v2: 直接启动GUI，无阻塞预热）"""
import sys
import os

# 添加项目路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# ── 远程任务分发入口（PyInstaller onefile 模式下，C/S 远程控制通过
#    [exe --aq-task <task_type> <params_file>] 复用以 exe 执行任务，不启动 GUI）──
if '--aq-task' in sys.argv:
    try:
        from ui.remote_runner import main as aq_task_main
    except ImportError:
        from remote_runner import main as aq_task_main
    sys.exit(aq_task_main())

# 确保日志目录存在
vnpy_log_dir = os.path.join(os.path.expanduser('~'), '.vntrader', 'log')
os.makedirs(vnpy_log_dir, exist_ok=True)

# 初始化日志系统（冻结 exe 未打包 autoquant 包：静默降级，不在启动刷无用告警）
import importlib.util  # noqa: E402
try:
    if not importlib.util.find_spec("autoquant"):
        raise ImportError("autoquant 未打包（exe 默认无此模块）")
    from autoquant.logger import setup_logger, get_logger
    setup_logger(log_level='DEBUG')
    logger = get_logger('run_gui')
    logger.info("=" * 60)
    logger.info("AutoQuant 量化分析系统启动")
    logger.info("=" * 60)
except Exception as e:
    if "未打包" not in str(e):
        print(f"日志系统初始化失败: {e}")
    logger = None

# 启动GUI（数据获取在GUI内部线程完成，窗口立即显示）
# ── exe 数据保鲜（2026-09-15）：后台线程自动把包内 K线缓存/公共库补到最新交易日，
#    修复「打包日之后数据不更新 → SAR/指标与实时行情对不上」。--no-refresh 可关闭。
#    2026-10-29 启动提速：保鲜要解析并回写 240MB kline_store（JSON 解析 20~40s，
#    且 C 层解析期间一直占着 GIL），启动瞬间跑会把主窗口一起拖死 →
#    改为延后 AQ_REFRESH_DELAY 秒（默认 90）再启动。
if '--no-refresh' not in sys.argv and os.environ.get('AQ_NO_AUTO_REFRESH') != '1':
    try:
        import threading as _th
        from ui.data_freshness import start_background
        _delay = int(os.environ.get('AQ_REFRESH_DELAY', '300'))
        if _delay <= 0:
            start_background()
        else:
            _t = _th.Timer(_delay, start_background)
            _t.daemon = True
            _t.start()
    except Exception as _e:
        print(f"数据保鲜线程启动失败(不影响使用): {_e}")

# ── 后台预热 K 线存储（2026-10-29）：首屏不等它，但用户点「做T/合并持仓」时已在内存，免等 20s。
#    走 _kline_store 的 pickle 二级缓存（命中约 3s，冷启一次性 20s）。AQ_NO_WARMUP=1 可关。──
if os.environ.get('AQ_WARMUP', '0') == '1' and os.environ.get('AQ_NO_WARMUP') != '1':
    def _warm_kline_store():
        import time as _t
        _t.sleep(6)                     # 让窗口先画出来
        try:
            import sys as _sys
            _here = os.path.dirname(os.path.abspath(__file__))
            _st = os.path.normpath(os.path.join(_here, '..', 'smalltools'))
            if _st not in _sys.path:
                _sys.path.insert(0, _st)
            from kline.kline_store import load_store
            load_store()
        except Exception as _e:          # noqa: BLE001
            try:
                from autoquant.logger import get_logger
                get_logger('run_gui').warning("K线预热失败(不影响使用，仅首次用到时慢): %r", _e)
            except Exception:
                pass
    try:
        import threading as _th2
        _w = _th2.Thread(target=_warm_kline_store, daemon=True)
        _w.start()
    except Exception:
        pass

try:
    from ui.gui.app import main
    if logger:
        logger.info("GUI启动中...")
    main()
except ImportError as e:
    print("=" * 60)
    print("AutoQuant GUI v1.0")
    print("=" * 60)
    print(f"GUI导入失败: {e}")
    print("请确保已安装 PyQt5: pip install PyQt5")
    print("=" * 60)
    input("\n按Enter键退出...")
except Exception as e:
    if logger:
        logger.error(f"GUI启动失败: {e}", exc_info=True)
    print(f"GUI启动失败: {e}")
    input("\n按Enter键退出...")
