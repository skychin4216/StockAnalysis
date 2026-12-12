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
python -m PyInstaller --onedir --noconfirm --noconsole --exclude-module PySide6 --exclude-module fitz --exclude-module pymupdf --exclude-module pymupdf_layout --exclude-module pymupdf4llm --exclude-module onnxruntime --paths "..\smalltools" --paths "..\smalltools\qmt" --paths "..\smalltools\tools" --paths "..\smalltools\holding" --paths "..\smalltools\cloud" --paths ".." --hidden-import backtest_selection --hidden-import charset_normalizer --hidden-import screen_smalltools --hidden-import publish_candidates --hidden-import holding.holdings_daily_mail --hidden-import push.push_bundle --hidden-import util.useful_cols --hidden-import util.account_labels --hidden-import t.t_plan_text --hidden-import report.table_csv --hidden-import unwind.unwind --hidden-import screen.hold_age --hidden-import dividend.dividend_watch --hidden-import core.trading.security --hidden-import core.trading.instrument --hidden-import core.algorithms.boll_signal --hidden-import core.broker_api.xtquant_full --hidden-import core.broker_api.qmt --hidden-import holding.holdings_mgmt --hidden-import t.tt_gap --hidden-import news.daily_intel --hidden-import signals.technicals --hidden-import bt.forward.walk_forward --hidden-import tools.recent_regime --hidden-import ingest.update_cache_inc --hidden-import auto_fit_backtest --hidden-import ingest.cybc_pool --hidden-import ingest.cybc_cache --hidden-import usecase_pipeline --hidden-import trade.trade_params --hidden-import t.t_range --hidden-import trade.trade_gateway --hidden-import market.rt_quote --hidden-import ingest.data_mode --hidden-import t.t_decision --hidden-import screen.ambush_rank --hidden-import ui.gui.ambush_tab --hidden-import ui.gui.resonance_ambush_tab --hidden-import ui.gui.resonance_trade_tab --hidden-import util.user_vault --hidden-import resonance.resonance_signals --hidden-import screen.candidate_resonance_filter --hidden-import resonance.resonance_config --hidden-import resonance.resonance_pool --hidden-import resonance.resonance_quality --hidden-import resonance.resonance_order --hidden-import resonance.resonance_range --hidden-import resonance.resonance_executor --hidden-import resonance.resonance_ambush --hidden-import resonance.resonance_order --hidden-import resonance.resonance_range --hidden-import resonance.resonance_executor --hidden-import resonance.resonance_short_bt --hidden-import screen.trend_gate --hidden-import resonance.resonance_short_bt --hidden-import ui.gui.memory_body_dialog --hidden-import ui.memory_body --hidden-import dip.dip_scan --hidden-import dip.dip_confirm --hidden-import tools.ssa --hidden-import tools.data.hot_sector_pool --hidden-import market.market_support --hidden-import kline.kline_store --hidden-import cloud.cloud_download --hidden-import push.push_channel --hidden-import cloud.apk_picks --hidden-import holding.holdings_mirror_apply --hidden-import review.review_tools --hidden-import first_limit.limit_streak_hint --hidden-import first_limit.limit_streak_bt --hidden-import tools.streak_gate --hidden-import first_limit.first_limit_gate --hidden-import resonance.resonance_gate --hidden-import trade.resonance_gate_run --hidden-import pick.pick_history --hidden-import report.table_img --hidden-import signals.chip_dist --hidden-import sector.sector_quote --hidden-import market.board_peg_report --hidden-import ui.gui.qmt_monitor_tab --hidden-import qmt.qmt_status --hidden-import qmt.qmt_sim_audit --hidden-import qmt.qmt_sim_to_view --hidden-import qmt.qmt_history_sync --hidden-import qmt.qmt_sim_positions --hidden-import qmt.qmt_data_source --hidden-import qmt.qmt_live --hidden-import signals.engulf_bull --hidden-import ai.alpha158 --hidden-import bt.factor_ic --hidden-import ai.lgb_rank --hidden-import live.vnpy_broker --hidden-import screen.auction --hidden-import live.stop_order --hidden-import live.auto_orders --hidden-import qmt.qmt_order_keepalive --hidden-import recent_regime --hidden-import ai.postmortem_agents --hidden-import bt.ma_stack_bt --hidden-import bt.exchange --hidden-import bt.pattern.strong_pattern --collect-submodules smalltools --collect-data akshare --add-data "data;data" --add-data "..\app\src\main\assets\usecases;app\src\main\assets\usecases" --add-data "..\app\src\main\assets\data;app\src\main\assets\data" --add-data "..\data\kline_store.json;data" --add-data "..\data\kline_store.json.pklcache;data" --add-data "cloud_config.json;." --add-data "ai_keys.properties;." --name "AutoQuant-GUI" run_gui.py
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
