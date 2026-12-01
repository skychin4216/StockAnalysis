@echo off
rem ============================================================
rem  2020 起点全量 walk-forward 回溯拟合（离线长任务，后台运行）
rem  产出 smalltools/_records/selected_YYYY-MM.json（增量，已跑窗口自动跳过）
rem  日志   smalltools/_wf_2020.log
rem ============================================================
cd /d "%~dp0\.."
set WF_START=2020-01-15
set WF_END=2026-09-15
python -u _walk_forward.py > _wf_2020.log 2>&1
