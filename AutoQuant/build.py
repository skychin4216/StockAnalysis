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
build.bat                      # 双击（等同交互选择）
```

## 注意
- 清理 `build/`、`dist/AutoQuant-GUI/` 时若被安全软件/沙箱拦住，只告警不中断。
- onedir 打包后自动把 `app/src/main/assets/usecases/*.xml` 同步进产物（否则 exe 用旧选股链）。
- 打包前会检查 kline_store.json / pklcache / usecases 是否存在。
"""
from __future__ import print_function

import argparse
import glob
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# 完整参数（= 旧 build_exe.bat 的 onedir 参数，已含 --collect-submodules ui.gui/smalltools）
FULL = r"""--onedir --noconfirm --noconsole --exclude-module PySide6 --exclude-module fitz --exclude-module pymupdf --exclude-module pymupdf_layout --exclude-module pymupdf4llm --exclude-module onnxruntime --paths "..\smalltools" --paths "..\smalltools\qmt" --paths "..\smalltools\tools" --paths "..\smalltools\holding" --paths "..\smalltools\cloud" --paths ".." --hidden-import backtest_selection --hidden-import charset_normalizer --hidden-import screen_smalltools --hidden-import publish_candidates --hidden-import holding.holdings_daily_mail --hidden-import push.push_bundle --hidden-import util.useful_cols --hidden-import util.account_labels --hidden-import t.t_plan_text --hidden-import report.table_csv --hidden-import unwind.unwind --hidden-import screen.hold_age --hidden-import dividend.dividend_watch --hidden-import core.trading.security --hidden-import core.trading.instrument --hidden-import core.algorithms.boll_signal --hidden-import core.broker_api.xtquant_full --hidden-import core.broker_api.qmt --hidden-import holding.holdings_mgmt --hidden-import t.tt_gap --hidden-import news.daily_intel --hidden-import signals.technicals --hidden-import bt.forward.walk_forward --hidden-import tools.recent_regime --hidden-import ingest.update_cache_inc --hidden-import auto_fit_backtest --hidden-import ingest.cybc_pool --hidden-import ingest.cybc_cache --hidden-import usecase_pipeline --hidden-import trade.trade_params --hidden-import t.t_range --hidden-import trade.trade_gateway --hidden-import market.rt_quote --hidden-import ingest.data_mode --hidden-import t.t_decision --hidden-import screen.ambush_rank --hidden-import ui.gui.ambush_tab --hidden-import util.user_vault --hidden-import resonance.resonance_signals --hidden-import screen.candidate_resonance_filter --hidden-import resonance.resonance_config --hidden-import resonance.resonance_pool --hidden-import resonance.resonance_quality --hidden-import resonance.resonance_order --hidden-import resonance.resonance_range --hidden-import resonance.resonance_executor --hidden-import resonance.resonance_ambush --hidden-import resonance.resonance_order --hidden-import resonance.resonance_range --hidden-import resonance.resonance_executor --hidden-import resonance.resonance_short_bt --hidden-import screen.trend_gate --hidden-import resonance.resonance_short_bt --hidden-import ui.gui.memory_body_dialog --hidden-import ui.memory_body --hidden-import dip.dip_scan --hidden-import dip.dip_confirm --hidden-import tools.ssa --hidden-import tools.data.hot_sector_pool --hidden-import market.market_support --hidden-import kline.kline_store --hidden-import cloud.cloud_download --hidden-import push.push_channel --hidden-import cloud.apk_picks --hidden-import holding.holdings_mirror_apply --hidden-import review.review_tools --hidden-import first_limit.limit_streak_hint --hidden-import first_limit.limit_streak_bt --hidden-import tools.streak_gate --hidden-import first_limit.first_limit_gate --hidden-import resonance.resonance_gate --hidden-import trade.resonance_gate_run --hidden-import pick.pick_history --hidden-import report.table_img --hidden-import signals.chip_dist --hidden-import sector.sector_quote --hidden-import market.board_peg_report --hidden-import ui.gui.qmt_monitor_tab --hidden-import qmt.qmt_status --hidden-import qmt.qmt_sim_audit --hidden-import qmt.qmt_sim_to_view --hidden-import qmt.qmt_history_sync --hidden-import qmt.qmt_sim_positions --hidden-import qmt.qmt_data_source --hidden-import qmt.qmt_live --hidden-import signals.engulf_bull --hidden-import ai.alpha158 --hidden-import bt.factor_ic --hidden-import ai.lgb_rank --hidden-import live.vnpy_broker --hidden-import screen.auction --hidden-import live.stop_order --hidden-import live.auto_orders --hidden-import qmt.qmt_order_keepalive --hidden-import recent_regime --hidden-import ai.postmortem_agents --hidden-import bt.ma_stack_bt --hidden-import bt.exchange --hidden-import bt.pattern.strong_pattern --collect-submodules ui.gui --collect-submodules smalltools --collect-data akshare --collect-binaries py_mini_racer --collect-data py_mini_racer --add-data "data;data" --add-data "..\app\src\main\assets\usecases;app\src\main\assets\usecases" --add-data "..\app\src\main\assets\data;app\src\main\assets\data" --add-data "..\data\kline_store.json;data" --add-data "..\data\kline_store.json.pklcache;data" --add-data "cloud_config.json;." --add-data "ai_keys.properties;." """


# 精简参数（= 旧 build_gui_only.bat，缺模块风险高，仅保留作对照）
MINIMAL = r"""--onefile --noconfirm --noconsole --exclude-module PySide6 --paths "..\smalltools" --hidden-import backtest_selection --hidden-import charset_normalizer --hidden-import screen_smalltools --hidden-import publish_candidates --hidden-import walk_forward --hidden-import recent_regime --hidden-import update_cache_inc --hidden-import auto_fit_backtest --collect-data akshare --add-data "data;data" --add-data "..\data\kline_store.json;data" --add-data "..\smalltools\_records;_records" --add-data "cloud_config.json;." --add-data "ai_keys.properties;." """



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
    if not os.path.exists(path):
        return
    try:
        shutil.rmtree(path)
    except Exception as e:  # noqa: BLE001
        print("  [warn] 清理失败（可忽略，PyInstaller 会覆盖）: " + str(e))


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


def run(mode=1):
    opts = MINIMAL if mode == 3 else FULL
    if mode == 2 and "--onedir" in opts:
        opts = opts.replace("--onedir", "--onefile")
    if mode == 1 and "--onefile" in opts:
        opts = opts.replace("--onefile", "--onedir")
    label = {1: "onedir 完整版（推荐）", 2: "onefile 单文件",
             3: "onefile 精简（不推荐）"}.get(mode, "?")
    print("== 打包模式 %d：%s" % (mode, label))
    _prepare_data()
    _rm(os.path.join(HERE, "build"))
    _rm(os.path.join(HERE, "dist", "AutoQuant-GUI"))
    args = ([sys.executable, "-m", "PyInstaller"] + split_args(opts)
            + ["--name", "AutoQuant-GUI", "run_gui.py"])
    print("  PyInstaller 参数 %d 个，开始（onedir 约 8~12 分钟）…" % len(args))
    rc = subprocess.call(args, cwd=HERE)
    if rc != 0:
        print("  [FAIL] PyInstaller rc=%d" % rc)
        return rc
    pc = os.path.join(HERE, "..", "data", "kline_store.json.pklcache")
    if os.path.exists(pc):
        dst_dir = os.path.join(HERE, "dist", "AutoQuant-GUI", "_internal", "data")
        try:
            os.makedirs(dst_dir, exist_ok=True)
            shutil.copy2(pc, os.path.join(dst_dir, "kline_store.json.pklcache"))
        except Exception as e:  # noqa: BLE001
            print("  [warn] pklcache 兜底复制失败: " + str(e))
    if mode == 1:
        _sync_usecases(os.path.join("dist", "AutoQuant-GUI"))
        exe = os.path.join(HERE, "dist", "AutoQuant-GUI", "AutoQuant-GUI.exe")
    else:
        exe = os.path.join(HERE, "dist", "AutoQuant-GUI.exe")
    if os.path.exists(exe):
        print("  [OK] %s  (%d MB)" % (exe, os.path.getsize(exe) // 1024 // 1024))
        return 0
    print("  [FAIL] 未找到产物 exe")
    return 1


def choose():
    print("AutoQuant 打包：")
    print("  1) onedir 完整版（推荐）  启动 4~8s，目录 ~1.2GB，功能最全")
    print("  2) onefile 单文件        启动 25~35s，单 exe ~300MB，便于分发")
    print("  3) onefile 精简（不推荐）只带少量 hidden-import，容易缺页")
    try:
        s = input("选择 [1/2/3，回车=1]：").strip() or "1"
    except (EOFError, KeyboardInterrupt):
        return 1
    return int(s) if s in ("1", "2", "3") else 1


def main():
    ap = argparse.ArgumentParser(description="AutoQuant exe 打包（合并原 3 个 bat）")
    ap.add_argument("--mode", type=int, choices=(1, 2, 3), default=None)
    ap.add_argument("--no-pause", action="store_true")
    a = ap.parse_args()
    mode = a.mode or choose()
    rc = run(mode)
    if not a.no_pause and sys.stdin and sys.stdin.isatty():
        try:
            input("\n按回车退出…")
        except (EOFError, KeyboardInterrupt):
            pass
    return rc


if __name__ == "__main__":
    sys.exit(main())
