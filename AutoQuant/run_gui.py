"""AutoQuant 量化分析系统启动脚本（v2: 直接启动GUI，无阻塞预热）"""
import sys
import os

# ── 必须在任何 Qt import 之前完成（2026-12-12）────────────────────────────
# 1) 高 DPI：只走环境变量。PyQt5 打包版里静态 QApplication.setAttribute 会
#    在 Qt5Core.dll 触发 0xc0000409（实测旧 exe + 同样的 env 则正常清晰）。
os.environ.setdefault('QT_ENABLE_HIGHDPI_SCALING', '1')
os.environ.setdefault('QT_AUTO_SCREEN_SCALE_FACTOR', '1')


def _crash_log_path():
    """exe 同级 output/gui_stderr.log；源码态落 AutoQuant/output/。"""
    base = os.path.dirname(os.path.abspath(
        sys.executable if getattr(sys, 'frozen', False) else __file__))
    out = os.path.join(base, 'output')
    try:
        os.makedirs(out)
    except OSError:
        pass
    return os.path.join(out, 'gui_stderr.log')


_CRASH_FILE = None


def _setup_crash_log():
    """把 stdout/stderr 与 faulthandler 一起钉到 exe 同级 output/gui_stderr.log。

    windowed 打包下 sys.stdout 往往**不是 None**，而是一个指向无效句柄的
    wrapper：print 要么静默丢弃、要么抛 OSError，现场就全丢了。故无条件重定向。
    """
    global _CRASH_FILE
    try:
        import time
        import faulthandler
        p = _crash_log_path()
        f = open(p, 'a', encoding='utf-8', buffering=1)
        f.write('\n===== %s start frozen=%s pid=%d =====\n'
                % (time.strftime('%Y-%m-%d %H:%M:%S'),
                   bool(getattr(sys, 'frozen', False)), os.getpid()))
        f.flush()
        _CRASH_FILE = f
        sys.stdout = f
        sys.stderr = f
        # 2026-12-12：默认**不**开 faulthandler。它在 Windows 上挂 VEH，
        # 会截走 Qt/OpenBLAS 正常的 SEH 探测路径，实测导致运行期 0xc0000409。
        # 需要 C 层栈时用 AQ_FAULTHANDLER=1 单次开启。
        if os.environ.get('AQ_FAULTHANDLER') == '1':
            faulthandler.enable(f)
        return p
    except Exception:
        return ''


_CRASH_LOG = _setup_crash_log()


def _mark(msg):
    """崩溃定位打点：直接写文件，不依赖 sys.stdout 是否可用。"""
    try:
        if _CRASH_FILE is not None:
            _CRASH_FILE.write('[run_gui] %s\n' % msg)
            _CRASH_FILE.flush()
        else:
            print('[run_gui] %s' % msg, flush=True)
    except Exception:
        pass


_mark('start, crashlog=%s' % _CRASH_LOG)


def _setup_qt_message_log():
    """把 Qt 侧 qWarning/qFatal/qCritical 写进崩溃日志。

    ⚠ 2026-12-12：**不能**在 QApplication 之前安装 Python 回调——打包版实测
    在 Qt 初始化阶段的 qWarning 上直接 BEX64(0xc0000409)。已改到 app.py
    里 QApplication 构造完成后再装。
    """
    try:
        from PyQt5.QtCore import QtMsgType, qInstallMessageHandler

        def _h(mode, ctx, msg):
            try:
                if mode in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg,
                            QtMsgType.QtFatalMsg):
                    print('[qt] %s' % msg, flush=True)
            except Exception:
                pass

        qInstallMessageHandler(_h)
        return True
    except Exception:
        return False


def _looks_like_repo(p):
    """仓库根判定：有 core/qmt/WBO.py 为强标记；缺 core 时用三目录兜底。"""
    if not p or not os.path.isdir(p):
        return False
    if os.path.isfile(os.path.join(p, 'core', 'qmt', 'WBO.py')):
        return True
    return (os.path.isdir(os.path.join(p, 'smalltools'))
            and os.path.isdir(os.path.join(p, 'data'))
            and os.path.isdir(os.path.join(p, 'AutoQuant')))


def _pin_repo_root():
    """冻结 exe：把 STOCKANALYSIS_ROOT 钉到真实仓库根。

    exe 在 AutoQuant/dist/AutoQuant-GUI，而 smalltools 的 repo_root() /
    qmt_monitor_tab._find_repo() 认 STOCKANALYSIS_ROOT 这个环境变量（第一候选）。
    不设会退回 _internal，读到的是打包那天的静态 data 副本（QMT 持仓/委托永远旧）。
    """
    if not getattr(sys, 'frozen', False):
        return ''
    if os.environ.get('STOCKANALYSIS_ROOT'):
        return os.environ['STOCKANALYSIS_ROOT']
    # 2026-12-22：换电脑时用户在 exe「我的→设置」保存的仓库根（%APPDATA%/AutoQuant/paths.json）最优先
    try:
        import json as _json
        _cfg = os.path.join(os.environ.get('APPDATA') or os.path.expanduser('~'),
                            'AutoQuant', 'paths.json')
        if os.path.isfile(_cfg):
            _r = str((_json.load(open(_cfg, encoding='utf-8')) or {}).get('repo_root') or '').strip()
            if _looks_like_repo(_r):
                os.environ['STOCKANALYSIS_ROOT'] = os.path.normpath(_r)
                return os.environ['STOCKANALYSIS_ROOT']
    except Exception:  # noqa: BLE001
        pass
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    cands = [exe_dir]
    for up in (2, 3, 4, 5):
        cands.append(os.path.abspath(os.path.join(exe_dir, *(['..'] * up))))
    cands += [r'E:\Android\StockAnalysis', r'D:\StockAnalysis']
    for c in cands:
        try:
            if _looks_like_repo(c):
                os.environ['STOCKANALYSIS_ROOT'] = c
                return c
        except OSError:
            continue
    return ''


_REPO_ROOT = _pin_repo_root()
_mark('repo_root=%s' % (_REPO_ROOT or '(未命中)'))


def enable_external_source(repo):
    """2026-12-24 外置源码模式：冻结 exe 优先加载仓库 smalltools / AutoQuant/ui 源码，
    改代码只重启 exe、不再重打包；仓库缺失或 AQ_EXTERNAL_SRC=0 时回退内置冻结版。

    PyInstaller 的 PyiFrozenImporter 位于 sys.meta_path 且优先于 PathFinder，
    仅插 sys.path 不足以覆盖 PYZ 内模块 → 必须把 PathFinder 提到最前。
    """
    if not getattr(sys, 'frozen', False) or not repo:
        return False
    if os.environ.get('AQ_EXTERNAL_SRC', '1').strip().lower() in ('0', 'off', 'false', 'no'):
        return False
    autoquant_dir = os.path.join(repo, 'AutoQuant')
    smalltools_dir = os.path.join(repo, 'smalltools')
    if not (os.path.isdir(os.path.join(autoquant_dir, 'ui'))
            and os.path.isdir(os.path.join(smalltools_dir, 'util'))):
        return False
    try:
        from importlib.machinery import PathFinder
        pf = next((m for m in sys.meta_path if m is PathFinder
                   or type(m).__name__ == 'PathFinder'), None)
        if pf is not None and sys.meta_path[0] is not pf:
            sys.meta_path.remove(pf)
            sys.meta_path.insert(0, pf)
    except Exception:  # noqa: BLE001
        pass
    for p in (autoquant_dir, os.path.join(autoquant_dir, 'ui'),
              smalltools_dir, os.path.join(smalltools_dir, 'qmt'),
              os.path.join(smalltools_dir, 'tools'),
              os.path.join(smalltools_dir, 'holding'),
              os.path.join(smalltools_dir, 'cloud'), repo):
        if p not in sys.path:
            sys.path.insert(0, p)
    os.environ['STOCKANALYSIS_ROOT'] = repo
    return True


EXTERNAL_SRC = enable_external_source(_REPO_ROOT)
_mark('external_source=%s' % EXTERNAL_SRC)

# 添加项目路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# 外置源码优先：上一行会把 _internal 顶到 sys.path[0]，这里把仓库 AutoQuant/smalltools
# 重新顶回最前，确保 import ui.gui.* / smalltools.* 命中仓库源码而非 PYZ 冻结副本。
if EXTERNAL_SRC and _REPO_ROOT:
    sys.path.insert(0, os.path.join(_REPO_ROOT, 'smalltools'))
    sys.path.insert(0, os.path.join(_REPO_ROOT, 'AutoQuant'))
_mark('sys.path ready (external=%s, first=%s, meta=%s)'
      % (EXTERNAL_SRC, sys.path[0], [type(m).__name__ for m in sys.meta_path]))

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
_mark('vntrader log dir ok')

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
_mark('autoquant logger ready (on=%s)' % bool(logger))

# 启动GUI（数据获取在GUI内部线程完成，窗口立即显示）
# ── exe 数据保鲜（2026-09-15）：后台线程自动把包内 K线缓存/公共库补到最新交易日，
#    修复「打包日之后数据不更新 → SAR/指标与实时行情对不上」。--no-refresh 可关闭。
#    2026-10-29 启动提速：保鲜要解析并回写 240MB kline_store（JSON 解析 20~40s，
#    且 C 层解析期间一直占着 GIL），启动瞬间跑会把主窗口一起拖死 →
#    改为延后 AQ_REFRESH_DELAY 秒（默认 90）再启动。
_mark('freshness: %s' % ('skipped' if ('--no-refresh' in sys.argv or
                                       os.environ.get('AQ_NO_AUTO_REFRESH') == '1')
                         else 'scheduled'))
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

# ── 后台预热实时行情连接（2026-12-13）：requests 首次导入 1.5s + TLS/代理握手 1s，
#    放后台线程做掉，用户点「持仓/做T/QMT」时不把这 2s 算进刷新。失败无影响。──
try:
    def _warm_rt_quote():
        import time as _t3
        _t3.sleep(2.5)
        try:
            import sys as _s3, os as _o3
            _st3 = _o3.path.normpath(_o3.path.join(
                _o3.path.dirname(_o3.path.abspath(__file__)), '..', 'smalltools'))
            if _st3 not in _s3.path:
                _s3.path.insert(0, _st3)
            from market.rt_quote import warmup
            warmup()
        except Exception:      # noqa: BLE001
            pass
    import threading as _th3
    _th3.Thread(target=_warm_rt_quote, daemon=True).start()
except Exception:
    pass

try:
    _mark('importing ui.gui.app ...')
    from ui.gui.app import main
    _mark('ui.gui.app imported | ui.__file__=%s | auto_trade_tab=%s'
          % (getattr(sys.modules.get('ui'), '__file__', '?'),
             getattr(sys.modules.get('ui.gui.auto_trade_tab'), '__file__', 'lazy')))
    if logger:
        logger.info("GUI启动中...")
    main()
    _mark('main() 正常返回（非崩溃退出）')
except ImportError as e:
    print("=" * 60)
    print("AutoQuant GUI v1.0")
    print("=" * 60)
    print(f"GUI导入失败: {e}")
    print("请确保已安装 PyQt5: pip install PyQt5")
    print("=" * 60)
    # windowed 打包下没有 stdin，input() 会直接抛 EOFError
    if not getattr(sys, 'frozen', False):
        input("\n按Enter键退出...")
except Exception as e:
    if logger:
        logger.error(f"GUI启动失败: {e}", exc_info=True)
    print(f"GUI启动失败: {e}")
    # windowed 打包下没有 stdin，input() 会直接抛 EOFError
    if not getattr(sys, 'frozen', False):
        input("\n按Enter键退出...")
