"""
AutoQuant 远程任务执行器（PyInstaller frozen 模式专用）

PyInstaller onefile 打包后无法通过 subprocess 调用外部 smalltools 脚本，
因此在 exe 内注册 `--aq-task` 分发入口：run_gui.py 检测到该参数时，
不启动 GUI，直接在此按 task_type import 对应模块并执行（复用 exe 内已收集的引擎）。

remote_control.py 在 frozen 模式下将任务 cmd 构造为:
    [sys.executable, '--aq-task', <task_type>, <params_json_file>]

源码模式仍走 remote_control 的 subprocess 脚本方式（已验证）。
"""
import json
import os
import sys
import traceback

IS_FROZEN = bool(getattr(sys, 'frozen', False))


def _ensure_paths():
    """源码模式：确保 smalltools 目录在 sys.path（smalltools 无 _init__.py，非包）。"""
    if IS_FROZEN:
        # 2026-12-07：冻结包里 plotly 有时以顶层 `tools` 注册进 sys.modules，
        # 导致 `from tools import recent_regime` 从 plotly/tools.pyc 导入而失败。
        # smalltools/tools 是 PYZ 里的真包（有 __path__），把无 __path__ 的冒名者清掉即可。
        _t = sys.modules.pop('tools', None)
        if _t is not None:
            print('[remote_runner] 已清除顶层 tools 冒名模块: %s path=%s' %
                  (getattr(_t, '__name__', '?'), getattr(_t, '__file__', '?')), flush=True)
        return
    st = os.path.normpath(os.path.join(
        os.path.dirname(os.path.abspath(__file__)), '..', '..', 'smalltools'))
    if os.path.isdir(st) and st not in sys.path:
        sys.path.insert(0, st)
    # 2026-12-02：smalltools 子目录化后，任务模块可能位于 bt/tools 等子目录
    try:
        from util import bootstrap as _bs 
        _bs.ensure_path()
    except Exception:
        pass


def _load_params(params_file):
    if params_file and os.path.exists(params_file):
        try:
            with open(params_file, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def run_task(task_type: str, params_file: str = "") -> int:
    """按任务类型执行，返回进程退出码。stdout 由父进程(remote_control)流式收集。"""
    params = _load_params(params_file)
    _ensure_paths()
    # exe 保鲜(2026-09-15)：frozen 模式下 select/push 类任务前先同步补一次
    # K线缓存/公共库（幂等，已是最新则秒回），避免用打包日旧数据选股。
    if IS_FROZEN and task_type in ("select.run", "select.dry", "push.round"):
        try:
            from ui.data_freshness import refresh_once
            print("[remote_runner] 任务前数据保鲜…")
            # 2026-12-07：不再硬编码 workers=10，沿用 data_freshness 的
            # AQ_REFRESH_WORKERS 默认 4（§154 A/B：CPU 峰值 428%→286%）。
            refresh_once()
        except Exception as e:
            print(f"[remote_runner] 任务前保鲜失败(继续用现有数据): {e}")
    try:
        if task_type == "select.run":
            import publish_candidates as _publish_candidates
            # timed_push=True：整轮概览微信推送 + COS 上传（与 CLI --once --timed 同语义）
            _publish_candidates.run_once(dry=False, timed_push=True)
        elif task_type == "select.dry":
            import publish_candidates as _publish_candidates
            _publish_candidates.run_once(dry=True)
        elif task_type == "push.round":
            # 2026-09-15 新增：APK 工作台「推送」按钮 → 强制推送最新候选完整轮
            import publish_close_round
            publish_close_round.main()
        elif task_type == "backtest.walk":
            from bt.forward import walk_forward as _walk_forward 
            _walk_forward.main()
        elif task_type == "backtest.quarter":
            # 2026-12-07：冻结包里 `tools` 被 PYZ 误解析到 plotly/tools.pyc，
            # `from tools import recent_regime` 必失败。build_exe.bat 已把
            # smalltools/tools 加进 --paths 并以 --hidden-import recent_regime
            # 单独收成顶层模块；源码模式仍走原 tools.recent_regime。
            try:
                import recent_regime as _recent_regime
            except ImportError:
                from tools import recent_regime as _recent_regime
            _recent_regime.main()
        elif task_type == "fit.auto":
            import auto_fit_backtest
            auto_fit_backtest.main()
        elif task_type == "data.refresh":
            from ingest import update_cache_inc as _update_cache_inc 
            _update_cache_inc.main()
        elif task_type == "data.backfill":
            # 2026-10-31 修复：remote_control.TASKS['data.backfill'] 早已定义，但 frozen 分发器
            # 没有对应分支 → exe 上点「🗂 强制拉全历史」只会打印「未知任务类型」。
            # cybc_pool.py 的参数解析写在 __main__ 里（没有 main()），故用 runpy 以 __main__ 跑。
            import runpy
            sys.argv = ["ingest/cybc_pool.py", "--history", "--force"]
            runpy.run_module("cybc_pool", run_name="__main__")
        elif task_type == "cloud.upload":
            try:
                from cloudsync import cloud_upload_params  # frozen: cloudsync 包
            except ImportError:
                from cloud import cloud_upload_params # 兜底：顶层模块
            cloud_upload_params.main()
        else:
            print(f"[remote_runner] 未知任务类型: {task_type}")
            return 1
        return 0
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 0
        return code
    except Exception:
        traceback.print_exc()
        return 1


def main() -> int:
    """解析 sys.argv 中的 --aq-task 参数并执行。"""
    args = sys.argv
    task_type = ""
    params_file = ""
    if "--aq-task" in args:
        i = args.index("--aq-task")
        if len(args) > i + 1:
            task_type = args[i + 1]
        if len(args) > i + 2 and not args[i + 2].startswith("--"):
            params_file = args[i + 2]
    if not task_type:
        print("[remote_runner] 缺少 --aq-task 参数")
        return 2
    # 2026-12-07：任务模块常用 argparse 解析自己的参数；若不剥掉 exe 派发参数，
    # backtest.walk 等会报 unrecognized arguments: --aq-task ...。
    # 业务参数走 params_file（JSON），不需要留在 argv 里。
    sys.argv = [args[0]]
    print(f"[remote_runner] 开始执行任务: {task_type}")
    return run_task(task_type, params_file)


if __name__ == "__main__":
    sys.exit(main())
