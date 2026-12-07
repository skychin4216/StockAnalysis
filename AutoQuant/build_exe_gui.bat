@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo   Building AutoQuant-GUI.exe (EXE only)
echo ============================================
python -m pip install pyinstaller -q

python -m PyInstaller --onefile --noconfirm --noconsole ^
  --exclude-module PySide6 ^
  --exclude-module fitz ^
  --exclude-module pymupdf ^
  --hidden-import backtest_selection ^
  --hidden-import charset_normalizer ^
  --hidden-import screen_smalltools ^
  --hidden-import ui.ai_config ^
  --hidden-import ui.ai_client ^
  --hidden-import ui.agent_tools ^
  --hidden-import ui.agent_loop ^
  --hidden-import ui.gui.agent_tab ^
  --collect-submodules ui.gui ^
  --hidden-import smalltools.cos_utils ^
  --hidden-import smalltools.cloud_download ^
  --hidden-import smalltools.cloud_upload_params ^
  --hidden-import smalltools.build_app_params ^
  --hidden-import smalltools.auto_cloud_pipeline ^
  --hidden-import smalltools.util.secrets_util ^
  --hidden-import auto_fit_backtest ^
  --paths "%~dp0..\smalltools" ^
  --paths "%~dp0.." ^
  --hidden-import full_cycle_backtest ^
  --hidden-import walk_forward ^
  --hidden-import export_params ^
  --hidden-import t_decision ^
  --hidden-import gap_t_study ^
  --hidden-import backtest_guangmo ^
  --hidden-import technicals ^
  --add-data "%~dp0..\data\kline_store.json;data" ^
  --add-data "%~dp0..\app\src\main\assets\data;app\src\main\assets\data" ^
  --add-data "%~dp0cloud_config.json;." ^
  --add-data "%~dp0ai_keys.properties;." ^
  --collect-data akshare ^
  --add-data "data;data" ^
  --add-data "%~dp0..\smalltools\_records;_records" ^
  --name "AutoQuant-GUI" run_gui.py

if exist dist\AutoQuant-GUI.exe (
    echo [OK] AutoQuant-GUI.exe built successfully
    dir dist\AutoQuant-GUI.exe
) else (
    echo [FAIL] AutoQuant-GUI.exe build failed
)
echo.
echo BUILD_DONE
