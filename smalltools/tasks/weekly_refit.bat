@echo off
rem 每周参数保鲜：增量回溯 → 导出参数 → 上传 COS（与盘中守护解耦）
rem 计划任务 StockAnalysis_WeeklyRefit：每周一 16:00
rem 注：原任务是坏的（<Command> 为空、整条命令塞进 <Arguments>，Last Result -2147024809
rem     即 0x80070057 参数错误），从未真正执行过 —— 2026-09-22 改为调用本 bat 重建。
cd /d E:\Android\work\dev\StockAnalysis\smalltools
python _weekly_refit.py
