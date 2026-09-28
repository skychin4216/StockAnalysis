@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo   Building AutoQuant-GUI.exe
echo ============================================
python -m PyInstaller --onefile --noconfirm --noconsole --exclude-module PySide6 --paths "..\smalltools" --hidden-import backtest_selection --hidden-import charset_normalizer --hidden-import screen_smalltools --hidden-import _publish_candidates --hidden-import _walk_forward --hidden-import _recent_regime --hidden-import _update_cache_inc --hidden-import auto_fit_backtest --collect-data akshare --add-data "data;data" --add-data "..\data\kline_store.json;data" --add-data "..\smalltools\_records;_records" --add-data "cloud_config.json;." --add-data "ai_keys.properties;." --name "AutoQuant-GUI" run_gui.py
if exist dist\AutoQuant-GUI.exe (
    echo [OK] AutoQuant-GUI.exe built successfully
) else (
    echo [FAIL] AutoQuant-GUI.exe build failed
)
echo.
dir dist
echo.
echo BUILD_DONE
