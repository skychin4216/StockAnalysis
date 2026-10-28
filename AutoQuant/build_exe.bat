@echo off
chcp 65001 >nul
echo ============================================
echo    AutoQuant Build Script
echo    Compile All EXE Files
echo ============================================
echo.

:: Check pyinstaller
python -m pip install pyinstaller -q

:: Clean old files
if exist dist rmdir /s /q dist
mkdir dist

::: [1/3] AutoQuant-Screen.exe（老龙头筛选 CLI）已归档到 _legacy\，
::: 选股统一走 screen_smalltools.py（与 smalltools 同引擎），不再单独打包。

echo [1/1] Building AutoQuant-GUI.exe...
rem 2026-10-26: 必须排除 fitz/pymupdf 整条链。pymupdf 2.0 会 import pymupdf.layout.onnx，
rem 导致 PyInstaller 的隔离子进程(importing package 'fitz')直接崩溃、打包失败；
rem GUI 侧 agent_tab.load_pdf 已做 ImportError 降级提示（exe 不支持 PDF 导入）。
python -m PyInstaller --onefile --noconfirm --noconsole --exclude-module PySide6 --exclude-module fitz --exclude-module pymupdf --exclude-module pymupdf_layout --exclude-module pymupdf4llm --exclude-module onnxruntime --paths "..\smalltools" --hidden-import backtest_selection --hidden-import charset_normalizer --hidden-import screen_smalltools --hidden-import _publish_candidates --hidden-import _technicals --hidden-import _walk_forward --hidden-import _recent_regime --hidden-import _update_cache_inc --hidden-import auto_fit_backtest --hidden-import usecase_pipeline --hidden-import _trade_params --hidden-import _t_range --hidden-import _trade_gateway --hidden-import _rt_quote --hidden-import _data_mode --hidden-import _t_decision --hidden-import _dip_scan --hidden-import _dip_confirm --hidden-import _ssa --hidden-import _hot_sector_pool --hidden-import _market_support --hidden-import _alpha158 --hidden-import _factor_ic --hidden-import _lgb_rank --hidden-import _vnpy_broker --hidden-import _auction --hidden-import _stop_order --hidden-import _exchange --collect-data akshare --add-data "data;data" --add-data "..\app\src\main\assets\usecases;app\src\main\assets\usecases" --add-data "..\app\src\main\assets\data;app\src\main\assets\data" --add-data "..\data\kline_store.json;data" --add-data "..\smalltools\_records;_records" --add-data "cloud_config.json;." --add-data "ai_keys.properties;." --name "AutoQuant-GUI" run_gui.py
if exist dist\AutoQuant-GUI.exe (
    echo   [OK] AutoQuant-GUI.exe built successfully
) else (
    echo   [FAIL] AutoQuant-GUI.exe build failed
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