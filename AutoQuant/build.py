# -*- coding: utf-8 -*-
"""AutoQuant exe 打包（唯一入口，2026-12-08 合并原 3 个 bat）。

## 三种模式的区别（运行后按数字选，或 --mode 1|2|3）

| 模式 | 产物 | 启动速度 | 体积 | hidden-import |
|---|---|---|---|---|
| 1 onedir（默认/推荐） | `dist/AutoQuant-GUI/` 整个目录 | 4~8s | ~1.2GB | 全量（含 --collect-submodules ui.gui / smalltools） |
| 2 onefile（单文件） | `dist/AutoQuant-GUI.exe` | 25~35s | ~300MB | 与 1 相同，只是打成一个 exe（每次解压到临时目录） |
| 3 onefile 精简（历史 gui_only） | `dist/AutoQuant-GUI.exe` | 25s+ | ~300MB | 只 10 个，**不推荐**：漏页风险高 |

> 2026-12-08 用户遇到的 `no module named 'ui.gui.qmt_monitor_tab'` 就是模式 3 打出来的包
> （精简列表里没有 ui.gui 的页面模块）。现在 1/2 都带 `--collect-submodules ui.gui`。

## 用法
```
python build.py                # 交互选择
python build.py --mode 1       # 直接 onedir
python build.py --mode 2 --no-pause
python build.py --mode 1 --no-pause --name AutoQuant-GUI1   # 指定并存名
python build.py --mode 1 --no-pause --kill                  # 覆盖默认名（关旧 exe）
build.bat                      # 双击（等同交互选择）

> 2026-12-27 并存打包：默认**不关正在运行的 exe**。若 `dist/AutoQuant-GUI/AutoQuant-GUI.exe`
> 正在跑，自动顺延到 `AutoQuant-GUI1.exe` … `AutoQuant-GUI9.exe`（各自独立目录），
> 新旧版可同时运行；只有显式 `--kill` 才关闭同名旧 exe 覆盖打包。
```

## 注意
- 清理 `build/`、`dist/AutoQuant-GUI/` 时若被安全软件/沙箱拦住，只告警不中断。
- onedir 打包后自动把 `app/src/main/assets/usecases/*.xml` 同步进产物（否则 exe 用旧选股链）。
- 打包前会检查 kline_store.json / pklcache / usecases 是否存在。
- 2026-12-24 外置源码模式：`run_gui.py::_enable_external_source()` 在冻结 exe 启动时把
  PathFinder 提到 PyiFrozenImporter 之前，优先从 `STOCKANALYSIS_ROOT` 仓库加载
  `smalltools/` 与 `AutoQuant/ui/` 源码 → 改 Python 代码只需重启 exe，无需重打包；
  `AQ_EXTERNAL_SRC=0` 或仓库缺失时回退内置冻结版。因此**只有改 run_gui.py / 依赖库/
  打包数据时才需要重打包**。
"""
from __future__ import print_function

import argparse
import glob
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))

# 完整参数（= 旧 build_exe.bat 的 onedir 参数，已含 --collect-submodules ui.gui/smalltools）
FULL = r"""--onedir --noconfirm --noconsole --exclude-module PySide6 --exclude-module fitz --exclude-module pymupdf --exclude-module pymupdf_layout --exclude-module pymupdf4llm --exclude-module onnxruntime --paths "..\smalltools" --paths "..\smalltools\qmt" --paths "..\smalltools\tools" --paths "..\smalltools\holding" --paths "..\smalltools\cloud" --paths ".." --hidden-import backtest_selection --hidden-import charset_normalizer --hidden-import screen_smalltools --hidden-import publish_candidates --hidden-import holding.holdings_daily_mail --hidden-import push.push_bundle --hidden-import util.useful_cols --hidden-import util.account_labels --hidden-import t.t_plan_text --hidden-import report.table_csv --hidden-import unwind.unwind --hidden-import screen.hold_age --hidden-import dividend.dividend_watch --hidden-import core.trading.security --hidden-import core.trading.instrument --hidden-import core.algorithms.boll_signal --hidden-import core.broker_api.xtquant_full --hidden-import core.broker_api.qmt --hidden-import core.broker_api.qmt_channels --hidden-import holding.holdings_mgmt --hidden-import t.tt_gap --hidden-import news.daily_intel --hidden-import signals.technicals --hidden-import bt.forward.walk_forward --hidden-import tools.recent_regime --hidden-import ingest.update_cache_inc --hidden-import auto_fit_backtest --hidden-import ingest.cybc_pool --hidden-import ingest.cybc_cache --hidden-import usecase_pipeline --hidden-import trade.trade_params --hidden-import t.t_range --hidden-import trade.trade_gateway --hidden-import market.rt_quote --hidden-import ingest.data_mode --hidden-import t.t_decision --hidden-import screen.ambush_rank --hidden-import ui.gui.ambush_tab --hidden-import util.user_vault --hidden-import resonance.resonance_signals --hidden-import screen.candidate_resonance_filter --hidden-import resonance.resonance_config --hidden-import resonance.resonance_pool --hidden-import resonance.resonance_quality --hidden-import resonance.resonance_order --hidden-import resonance.resonance_range --hidden-import resonance.resonance_executor --hidden-import resonance.resonance_ambush --hidden-import resonance.resonance_order --hidden-import resonance.resonance_range --hidden-import resonance.resonance_executor --hidden-import resonance.resonance_short_bt --hidden-import screen.trend_gate --hidden-import resonance.resonance_short_bt --hidden-import ui.gui.memory_body_dialog --hidden-import ui.memory_body --hidden-import dip.dip_scan --hidden-import dip.dip_confirm --hidden-import tools.ssa --hidden-import tools.data.hot_sector_pool --hidden-import market.market_support --hidden-import kline.kline_store --hidden-import kline.kline_clean --hidden-import smalltools.kline.kline_store --hidden-import smalltools.kline.kline_clean --hidden-import cloud.cloud_download --hidden-import push.push_channel --hidden-import cloud.apk_picks --hidden-import holding.holdings_mirror_apply --hidden-import review.review_tools --hidden-import first_limit.limit_streak_hint --hidden-import first_limit.limit_streak_bt --hidden-import tools.streak_gate --hidden-import first_limit.first_limit_gate --hidden-import resonance.resonance_gate --hidden-import trade.resonance_gate_run --hidden-import pick.pick_history --hidden-import report.table_img --hidden-import signals.chip_dist --hidden-import sector.sector_quote --hidden-import market.board_peg_report --hidden-import ui.gui.qmt_monitor_tab --hidden-import ui.gui.qmt_status_tab --hidden-import ui.gui.paper_monitor_tab --hidden-import ui.gui.auto_trade_tab --hidden-import ui.gui.trade_ops_tab --hidden-import qmt.qmt_status --hidden-import qmt.qmt_signal_eval --hidden-import qmt.qmt_sim_audit --hidden-import qmt.qmt_sim_to_view --hidden-import qmt.qmt_history_sync --hidden-import qmt.qmt_sim_positions --hidden-import qmt.qmt_data_source --hidden-import qmt.qmt_live --hidden-import signals.engulf_bull --hidden-import ai.alpha158 --hidden-import bt.factor_ic --hidden-import ai.lgb_rank --hidden-import live.vnpy_broker --hidden-import screen.auction --hidden-import live.stop_order --hidden-import live.auto_orders --hidden-import qmt.qmt_order_keepalive --hidden-import recent_regime --hidden-import ai.postmortem_agents --hidden-import bt.ma_stack_bt --hidden-import bt.exchange --hidden-import bt.pattern.strong_pattern --collect-submodules ui.gui --collect-submodules smalltools --collect-data akshare --collect-binaries py_mini_racer --collect-data py_mini_racer --add-data "data;data" --add-data "..\app\src\main\assets\usecases;app\src\main\assets\usecases" --add-data "..\app\src\main\assets\data;app\src\main\assets\data" --add-data "..\data\kline_store.json;data" --add-data "..\data\kline_store.json.pklcache;data" --add-data "cloud_config.json;." --add-data "ai_keys.properties;." """


# 精简参数（= 旧 build_gui_only.bat，缺模块风险高，仅保留作对照）
MINIMAL = r"""--onefile --noconfirm --noconsole --exclude-module PySide6 --paths "..\smalltools" --hidden-import backtest_selection --hidden-import charset_normalizer --hidden-import screen_smalltools --hidden-import publish_candidates --hidden-import walk_forward --hidden-import recent_regime --hidden-import update_cache_inc --hidden-import auto_fit_backtest --collect-data akshare --add-data "data;data" --add-data "..\data\kline_store.json;data" --add-data "..\smalltools\records;records" --add-data "cloud_config.json;." --add-data "ai_keys.properties;." """



def split_args(s):
    out, cur, q = [], "", False
    for ch in s:
        if ch == '"':
            q = not q
            cur += ch
        elif ch.isspace() and not q:
            if cur:
                out.append(cur)
                cur = ""
        else:
            cur += ch
    if cur:
        out.append(cur)
    return [x.strip('"') for x in out]


def _rm(path):
    """移走旧目录而不是 rmtree：CodeBuddy/杀软沙箱会拦截 safe-delete 的 trash helper，
    直接 shutil.rmtree 会抛 OSError，导致 PyInstaller COLLECT 清理失败。"""
    if not os.path.exists(path):
        return True
    try:
        root = os.path.dirname(HERE)
        bak = os.path.join(root, "tmp", "_build_backup", "%s_%s"
                          % (os.path.basename(path), time.strftime("%Y%m%d_%H%M%S")))
        os.makedirs(os.path.dirname(bak), exist_ok=True)
        os.rename(path, bak)
        print("  [ok] 旧目录已移走: %s" % os.path.relpath(bak, root))
        return True
    except Exception as e:  # noqa: BLE001
        print("  [warn] 移走失败，尝试直接删除: " + str(e))
    try:
        shutil.rmtree(path)
        return True
    except Exception as e:  # noqa: BLE001
        print("  [FAIL] 无法清理 %s: %s" % (path, e))
        print("         请关闭占用该目录的 exe/资源管理器，或手动改名后重试。")
        return False


def _prepare_data():
    """--add-data 的源文件检查：kline_store / pklcache / usecases 必须存在。"""
    need = [
        os.path.join(HERE, "..", "data", "kline_store.json"),
        os.path.join(HERE, "..", "data", "kline_store.json.pklcache"),
        os.path.join(HERE, "..", "app", "src", "main", "assets", "usecases"),
        os.path.join(HERE, "..", "app", "src", "main", "assets", "data"),
    ]
    for p in need:
        if not os.path.exists(p):
            print("  [warn] 缺数据（打包会跳过/报错）: " + os.path.normpath(p))


def _sync_usecases(dist_dir):
    """onedir 产物内有一份 assets/usecases 副本 —— 改过 XML 必须同步，否则 exe 用旧链。"""
    src = os.path.join(HERE, "..", "app", "src", "main", "assets", "usecases")
    for base in (os.path.join(HERE, dist_dir, "_internal"), os.path.join(HERE, dist_dir)):
        dst = os.path.join(base, "app", "src", "main", "assets", "usecases")
        if os.path.isdir(dst):
            n = 0
            for f in glob.glob(os.path.join(src, "*.xml")):
                try:
                    shutil.copy2(f, dst)
                    n += 1
                except Exception:  # noqa: BLE001
                    pass
            print("  已同步 usecase XML %d 个 -> %s" % (n, os.path.relpath(dst, HERE)))
            return


def _running_exe_pids():
    """返回 {exe名: [pid,...]}，覆盖 AutoQuant-GUI.exe / AutoQuant-GUI1.exe ... AutoQuant-GUIX.exe。"""
    try:
        out = subprocess.check_output(
            ["tasklist", "/FO", "CSV", "/NH"],
            stderr=subprocess.DEVNULL, text=True, encoding="mbcs", errors="replace")
    except Exception:
        return {}
    found = {}
    for line in out.splitlines():
        parts = line.split(",")
        if len(parts) < 2:
            continue
        img = parts[0].strip('"')
        low = img.lower()
        if not (low.startswith("autoquant-gui") and low.endswith(".exe")):
            continue
        stem = low[:-4]
        if stem != "autoquant-gui" and not stem[len("autoquant-gui"):].isdigit():
            continue
        found.setdefault(img, []).append(parts[1].strip('"'))
    return found


def _target_name(requested=None, kill=False):
    """2026-12-27：选一个不冲突的产物名，默认目标正在运行时自动顺延 AutoQuant-GUI1..9。

    这样正在运行的 exe 不会被关闭，也不必等它退出；新包落在 dist/AutoQuant-GUI1/ 等并存目录。
    """
    running = _running_exe_pids()
    if requested:
        exe_name = requested + ".exe"
        pids = running.get(exe_name) or []
        if pids and not kill:
            print("  [阻断] %s 正在运行（PID %s）；请加 --kill 关闭它，或去掉 --name 自动并存打包。"
                  % (exe_name, ", ".join(pids)))
            return None
        return requested
    for i in range(0, 10):
        name = "AutoQuant-GUI" if i == 0 else "AutoQuant-GUI%d" % i
        exe_name = name + ".exe"
        pids = running.get(exe_name) or []
        target = os.path.join(HERE, "dist", name, exe_name)
        # 目标 exe 没在跑，但目录里已有同名 exe 且被占用（锁文件）时也顺延
        if pids:
            if kill:
                print("  [ok] --kill：关闭 %s（PID %s）" % (exe_name, ", ".join(pids)))
                try:
                    subprocess.call(["taskkill", "/IM", exe_name, "/F"],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except Exception as e:  # noqa: BLE001
                    print("  [warn] taskkill 失败: %s" % e)
                time.sleep(1.0)
                return name
            print("  [并存] %s 正在运行（PID %s）→ 改用 %s.exe，不关闭当前 exe"
                  % (exe_name, ", ".join(pids), "AutoQuant-GUI%d" % (i + 1)))
            continue
        if i == 0 and os.path.isfile(target):
            try:
                with open(target, "rb"):
                    pass
                os.rename(target, target + ".lockprobe")
                os.rename(target + ".lockprobe", target)
            except Exception:
                print("  [并存] %s 被占用 → 改用 AutoQuant-GUI1.exe" % exe_name)
                continue
        return name
    print("  [FAIL] AutoQuant-GUI~AutoQuant-GUI9 均在占用，请手动清理或指定 --name")
    return None


def _ensure_exe_closed(name, kill=False):
    """目标 exe 若正在运行，则按 kill 决定关闭或阻断（并存模式下目标名本就空闲）。"""
    pids = (_running_exe_pids().get(name + ".exe") or [])
    if not pids:
        return True
    print("  [阻断] %s.exe 正在运行（PID %s）。" % (name, ", ".join(pids)))
    if not kill and sys.stdin and sys.stdin.isatty():
        try:
            ans = input("         关闭它继续覆盖打包？[Y/n]：").strip().lower()
            kill = ans not in ("n", "no")
        except (EOFError, KeyboardInterrupt):
            kill = False
    if not kill:
        print("  [FAIL] 请加 --kill 关闭它，或去掉 --name 让脚本自动并存打包。")
        return False
    try:
        subprocess.call(["taskkill", "/IM", name + ".exe", "/F"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:  # noqa: BLE001
        print("  [FAIL] taskkill 失败: %s" % e)
        return False
    time.sleep(1.5)
    if _running_exe_pids().get(name + ".exe"):
        print("  [FAIL] exe 仍在运行，请手动关闭后重试。")
        return False
    print("  [OK] 已关闭 %s.exe" % name)
    return True


def _sync_kline_assets(dist_dir):
    """把「按票分片缓存」同步到 exe 产物（2026-12-12）。

    exe 的合并持仓/做T页只读需要的几只票 + 指数，不再解析 395MB 全库
    （8.6s/+1.5GB → 毫秒级/几 MB）。分片新鲜度按**内容指纹**判，
    因此仓库建的分片可直接随 exe 复用（内容一致即有效）。

    同步两处（都要）：
      · `_internal/data/kline_shards` = **包内**，是首次运行的播种源；
      · `dist/<name>/data/kline_shards` = **exe 旁持久位**，
        这才是 `kline_store.store_path()` 旁边那个目录，运行时优先读它
        （exe 旁 data/ 目录是持久数据位，首次运行才由 store_path() 创建）。
    """
    src_dir = os.path.join(HERE, "..", "data", "kline_shards")
    if not os.path.isdir(src_dir):
        print("  [skip] 仓库无 data/kline_shards（先跑 python -m kline.kline_store --build-shards）")
        return
    targets = [
        os.path.join(HERE, dist_dir, "_internal", "data", "kline_shards"),
        os.path.join(HERE, dist_dir, "data", "kline_shards"),
    ]
    for dst in targets:
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if os.path.isdir(dst):
                shutil.rmtree(dst, ignore_errors=True)
            shutil.copytree(src_dir, dst)
            n = len([f for f in os.listdir(dst) if f.endswith(".pkl")])
            print("  已同步分片缓存 %d 只 -> %s" % (n, os.path.relpath(dst, HERE)))
        except Exception as e:  # noqa: BLE001
            print("  [warn] 分片缓存同步失败(%s): %s" % (os.path.relpath(dst, HERE), e))


def run(mode=1, kill=False, name=None):
    t0 = time.time()
    target = _target_name(requested=name, kill=kill)
    if not target:
        return 2
    if not _ensure_exe_closed(target, kill=kill):
        return 2
    opts = MINIMAL if mode == 3 else FULL
    if mode == 2 and "--onedir" in opts:
        opts = opts.replace("--onedir", "--onefile")
    if mode == 1 and "--onefile" in opts:
        opts = opts.replace("--onefile", "--onedir")
    label = {1: "onedir 完整版（推荐）", 2: "onefile 单文件",
             3: "onefile 精简（不推荐）"}.get(mode, "?")
    print("== 打包模式 %d：%s → %s.exe" % (mode, label, target))
    _prepare_data()
    if not _rm(os.path.join(HERE, "build")):
        return 3
    if not _rm(os.path.join(HERE, "dist", target)):
        return 3
    args = ([sys.executable, "-m", "PyInstaller"] + split_args(opts)
            + ["--name", target, "run_gui.py"])
    print("  PyInstaller 参数 %d 个，开始（onedir 约 8~12 分钟）…" % len(args))
    rc = subprocess.call(args, cwd=HERE)
    if rc != 0:
        print("  [FAIL] PyInstaller rc=%d" % rc)
        return rc
    pc = os.path.join(HERE, "..", "data", "kline_store.json.pklcache")
    if os.path.exists(pc):
        dst_dir = os.path.join(HERE, "dist", target, "_internal", "data")
        try:
            os.makedirs(dst_dir, exist_ok=True)
            shutil.copy2(pc, os.path.join(dst_dir, "kline_store.json.pklcache"))
        except Exception as e:  # noqa: BLE001
            print("  [warn] pklcache 兜底复制失败: " + str(e))
    if mode == 1:
        _sync_usecases(os.path.join("dist", target))
        _sync_kline_assets(os.path.join("dist", target))
        exe = os.path.join(HERE, "dist", target, target + ".exe")
    else:
        exe = os.path.join(HERE, "dist", target + ".exe")
    if os.path.exists(exe):
        print("  [OK] %s  (%d MB)  耗时 %.1f 秒（%.1f 分钟）"
              % (exe, os.path.getsize(exe) // 1024 // 1024, time.time() - t0, (time.time() - t0) / 60.0))
        if target != "AutoQuant-GUI":
            print("  旧版 AutoQuant-GUI.exe 未受影响；新版请用：%s" % exe)
        return 0
    print("  [FAIL] 未找到产物 exe（耗时 %.1f 秒）" % (time.time() - t0))
    return 1


def choose():
    print("")
    print("AutoQuant 打包：")
    print("  1) onedir 完整版（推荐）  启动 4~8s，目录 ~1.2GB，功能最全")
    print("  2) onefile 单文件        启动 25~35s，单 exe ~300MB，便于分发")
    print("  3) onefile 精简（不推荐）只带少量 hidden-import，容易缺页")
    print("  0) 一次性编译所有（1 + 2 + 3）")
    print("  q) 退出")
    while True:
        try:
            s = input("选择 [0/1/2/3，回车=1，q=退出]：").strip().lower() or "1"
        except (EOFError, KeyboardInterrupt):
            return None
        if s == "q":
            return None
        if s in ("0", "1", "2", "3"):
            return int(s)
        print("  输入无效，请选 0/1/2/3/q")


def main():
    ap = argparse.ArgumentParser(description="AutoQuant exe 打包（合并原 3 个 bat）")
    ap.add_argument("--mode", type=int, choices=(0, 1, 2, 3), default=None)
    ap.add_argument("--no-pause", action="store_true")
    ap.add_argument("--kill", action="store_true", help="关闭同名正在运行的 exe 后覆盖打包（默认不关旧 exe，自动并存新版本）")
    ap.add_argument("--name", default=None, help="指定产物名（如 AutoQuant-GUI1）；默认自动选空闲名并存")
    a = ap.parse_args()
    t_all = time.time()
    if a.mode is not None:
        modes = [1, 2, 3] if a.mode == 0 else [a.mode]
        rc = 0
        for m in modes:
            rc = run(m, kill=a.kill or m != modes[0], name=a.name)
            if rc != 0:
                break
        print("== 总计耗时 %.1f 秒（%.1f 分钟）" % (time.time() - t_all, (time.time() - t_all) / 60.0))
        return rc
    # 交互模式：每次编译完回到选择界面，允许连续编译。
    rc = 0
    first = True
    while True:
        mode = choose()
        if mode is None:
            break
        modes = [1, 2, 3] if mode == 0 else [mode]
        for m in modes:
            rc = run(m, kill=(not first) or a.kill, name=a.name)
            if rc == 2:
                break
            first = False
        try:
            ans = input("\n编译结束（累计 %.1f 秒）。回车返回选择界面，输入 q 退出："
                        % (time.time() - t_all)).strip().lower()
        except (EOFError, KeyboardInterrupt):
            break
        if ans == "q":
            break
    return rc


if __name__ == "__main__":
    sys.exit(main())
