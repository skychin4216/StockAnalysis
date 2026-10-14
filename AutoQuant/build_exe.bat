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

echo [1/3] Building AutoQuant-GUI.exe...
python -m PyInstaller --onefile --noconfirm --noconsole --exclude-module PySide6 --paths "..\smalltools" --hidden-import backtest_selection --hidden-import charset_normalizer --hidden-import screen_smalltools --hidden-import _publish_candidates --hidden-import _technicals --hidden-import _walk_forward --hidden-import _recent_regime --hidden-import _update_cache_inc --hidden-import auto_fit_backtest --hidden-import usecase_pipeline --hidden-import _trade_params --hidden-import _t_range --hidden-import _dip_scan --hidden-import _dip_confirm --hidden-import _ssa --hidden-import _hot_sector_pool --hidden-import _market_support --collect-data akshare --add-data "data;data" --add-data "..\app\src\main\assets\usecases;app\src\main\assets\usecases" --add-data "..\data\kline_store.json;data" --add-data "..\smalltools\_records;_records" --add-data "cloud_config.json;." --add-data "ai_keys.properties;." --name "AutoQuant-GUI" run_gui.py
if exist dist\AutoQuant-GUI.exe (
    echo   [OK] AutoQuant-GUI.exe built successfully
) else (
    echo   [FAIL] AutoQuant-GUI.exe build failed
)

echo [2/3] Building AutoQuant-Qlib.exe...
python -m PyInstaller --onefile --noconfirm --exclude-module PySide6 --name "AutoQuant-Qlib" run_qlib_simple.py
if exist dist\AutoQuant-Qlib.exe (
    echo   [OK] AutoQuant-Qlib.exe built successfully
) else (
    echo   [FAIL] AutoQuant-Qlib.exe build failed
)

echo [3/3] Building AutoQuant-VNPY.exe...
python -m PyInstaller --onefile --noconfirm --exclude-module PySide6 --name "AutoQuant-VNPY" run_vnpy_simple.py
if exist dist\AutoQuant-VNPY.exe (
    echo   [OK] AutoQuant-VNPY.exe built successfully
) else (
    echo   [FAIL] AutoQuant-VNPY.exe build failed
)

echo.
echo ============================================
echo    Build Complete!
echo ============================================
echo.
dir dist
echo.
pause