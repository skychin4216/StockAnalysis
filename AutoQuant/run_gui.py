"""AutoQuant 量化分析系统启动脚本（v2: 直接启动GUI，无阻塞预热）"""
import sys
import os

# 添加项目路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# ── 远程任务分发入口（PyInstaller onefile 模式下，C/S 远程控制通过
#    [exe --aq-task <task_type> <params_file>] 复用以 exe 执行任务，不启动 GUI）──
if '--aq-task' in sys.argv:
    try:
        from autoquant.remote_runner import main as aq_task_main
    except ImportError:
        from remote_runner import main as aq_task_main
    sys.exit(aq_task_main())

# 确保日志目录存在
vnpy_log_dir = os.path.join(os.path.expanduser('~'), '.vntrader', 'log')
os.makedirs(vnpy_log_dir, exist_ok=True)

# 初始化日志系统
try:
    from autoquant.logger import setup_logger, get_logger
    setup_logger(log_level='DEBUG')
    logger = get_logger('run_gui')
    logger.info("=" * 60)
    logger.info("AutoQuant 量化分析系统启动")
    logger.info("=" * 60)
except Exception as e:
    print(f"日志系统初始化失败: {e}")
    logger = None

# 启动GUI（数据获取在GUI内部线程完成，窗口立即显示）
# ── exe 数据保鲜（2026-09-15）：后台线程自动把包内 K线缓存/公共库补到最新交易日，
#    修复「打包日之后数据不更新 → SAR/指标与实时行情对不上」。--no-refresh 可关闭。──
if '--no-refresh' not in sys.argv and os.environ.get('AQ_NO_AUTO_REFRESH') != '1':
    try:
        from autoquant.data_freshness import start_background
        start_background()
    except Exception as _e:
        print(f"数据保鲜线程启动失败(不影响使用): {_e}")

try:
    from autoquant.gui.app import main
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
