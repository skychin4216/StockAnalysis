@echo off
chcp 65001 >nul
echo ============================================
echo    AutoQuant Build Script
echo    Compile GUI EXE
echo ============================================
echo.

:: Check pyinstaller
python -m pip install pyinstaller -q

:: 2026-10-29 启动性能改造：默认改 **--onedir（目录版）**
::   实测 onefile：每次启动都要把 255MB 解压到 %TEMP%\_MEIxxxx，
::                 冷启 25~33 秒（改造前更慢：107 秒）；
::   实测 onedir ：无解压，双击到窗口 4~8 秒。
::   产物：dist\AutoQuant-GUI\AutoQuant-GUI.exe（整个 AutoQuant-GUI 目录一起分发/拷贝）
::   若确实需要单文件，把下面命令里的 --onedir 换成 --onefile（启动会慢 25 秒左右）。
::
:: 只清旧产物目录，保留 dist\data 等运行期数据
if exist dist\AutoQuant-GUI rmdir /s /q dist\AutoQuant-GUI
if exist build rmdir /s /q build

echo [0/1] 准备 K 线 pickle 缓存（首次启动免解析 240MB JSON，约 3s 级）...
python -c "import sys,os;sys.path.insert(0,os.path.join('..','smalltools'));import _kline_store as ks;ks.load_store();print('  cache:', ks.cache_path())"

echo [1/1] Building AutoQuant-GUI (onedir)...
rem 2026-10-26: 必须排除 fitz/pymupdf 整条链。pymupdf 2.0 会 import pymupdf.layout.onnx，
rem 导致 PyInstaller 的隔离子进程(importing package 'fitz')直接崩溃、打包失败；
rem GUI 侧 agent_tab.load_pdf 已做 ImportError 降级提示（exe 不支持 PDF 导入）。
python -m PyInstaller --onedir --noconfirm --noconsole --exclude-module PySide6 --exclude-module fitz --exclude-module pymupdf --exclude-module pymupdf_layout --exclude-module pymupdf4llm --exclude-module onnxruntime --paths "..\smalltools" --paths ".." --hidden-import backtest_selection --hidden-import charset_normalizer --hidden-import screen_smalltools --hidden-import _publish_candidates --hidden-import _holdings_daily_mail --hidden-import _push_bundle --hidden-import _useful_cols --hidden-import _account_labels --hidden-import _t_plan_text --hidden-import _table_csv --hidden-import _unwind --hidden-import _hold_age --hidden-import _dividend_watch --hidden-import core.trading.security --hidden-import core.trading.instrument --hidden-import core.algorithms.boll_signal --hidden-import core.broker_api.xtquant_full --hidden-import core.broker_api.qmt --hidden-import _holdings_mgmt --hidden-import _tt_gap --hidden-import _daily_intel --hidden-import _technicals --hidden-import _walk_forward --hidden-import _recent_regime --hidden-import _update_cache_inc --hidden-import auto_fit_backtest --hidden-import _cybc_pool --hidden-import _cybc_cache --hidden-import usecase_pipeline --hidden-import _trade_params --hidden-import _t_range --hidden-import _trade_gateway --hidden-import _rt_quote --hidden-import _data_mode --hidden-import _t_decision --hidden-import _ambush_rank --hidden-import autoquant.gui.ambush_tab --hidden-import autoquant.gui.resonance_ambush_tab --hidden-import autoquant.gui.resonance_trade_tab --hidden-import _user_vault --hidden-import _resonance_signals --hidden-import _candidate_resonance_filter --hidden-import _resonance_config --hidden-import _resonance_pool --hidden-import _resonance_quality --hidden-import _resonance_order --hidden-import _resonance_range --hidden-import _resonance_executor --hidden-import _resonance_ambush --hidden-import _resonance_order --hidden-import _resonance_range --hidden-import _resonance_executor --hidden-import _resonance_short_bt --hidden-import _trend_gate --hidden-import _resonance_short_bt --hidden-import autoquant.gui.memory_body_dialog --hidden-import autoquant.memory_body --hidden-import _dip_scan --hidden-import _dip_confirm --hidden-import _ssa --hidden-import _hot_sector_pool --hidden-import _market_support --hidden-import _kline_store --hidden-import cloud_download --hidden-import push_channel --hidden-import _apk_picks --hidden-import _holdings_mirror_apply --hidden-import _review_tools --hidden-import _limit_streak_hint --hidden-import _limit_streak_bt --hidden-import _streak_gate --hidden-import _first_limit_gate --hidden-import _resonance_gate --hidden-import _resonance_gate_run --hidden-import _pick_history --hidden-import _table_img --hidden-import _chip_dist --hidden-import _sector_quote --hidden-import _board_peg_report --hidden-import autoquant.gui.qmt_monitor_tab --hidden-import _qmt_status --hidden-import _qmt_sim_audit --hidden-import _qmt_sim_to_view --hidden-import _qmt_history_sync --hidden-import _qmt_sim_positions --hidden-import _qmt_data_source --hidden-import _qmt_live --hidden-import _engulf_bull --hidden-import _alpha158 --hidden-import _factor_ic --hidden-import _lgb_rank --hidden-import _vnpy_broker --hidden-import _auction --hidden-import _stop_order --hidden-import _postmortem_agents --hidden-import _ma_stack_bt --hidden-import _exchange --collect-submodules smalltools --collect-data akshare --add-data "data;data" --add-data "..\app\src\main\assets\usecases;app\src\main\assets\usecases" --add-data "..\app\src\main\assets\data;app\src\main\assets\data" --add-data "..\data\kline_store.json;data" --add-data "..\data\kline_store.json.pklcache;data" --add-data "cloud_config.json;." --add-data "ai_keys.properties;." --name "AutoQuant-GUI" run_gui.py
rem 2026-10-29：pickle 缓存有时没被 --add-data 收进 _internal\data，这里兜底补一份
rem （有它首次启动就不用现场解析 240MB JSON，做T/评估页首开从 20s+ 降到 ~3s）
if exist "..\data\kline_store.json.pklcache" (
    if not exist "dist\AutoQuant-GUI\_internal\data" mkdir "dist\AutoQuant-GUI\_internal\data"
    copy /y "..\data\kline_store.json.pklcache" "dist\AutoQuant-GUI\_internal\data\kline_store.json.pklcache" >nul
)

if exist dist\AutoQuant-GUI\AutoQuant-GUI.exe (
    echo   [OK] dist\AutoQuant-GUI\AutoQuant-GUI.exe built successfully
) else (
    echo   [FAIL] build failed
)

rem 2026-10-27 移除：AutoQuant-Qlib / AutoQuant-VNPY 只是 run_*_simple.py 的 demo 壳
rem （打印写死结果，无任何脚本/守护引用），源码与 spec 已删，历史产物归档 dist\_legacy_ref\。
rem 主线（选股/守护/GUI/APK）从未使用 qlib/vnpy，故不再打包。

echo.
echo ============================================
echo    Build Complete!
echo ============================================
echo.
dir dist
echo.
pause
