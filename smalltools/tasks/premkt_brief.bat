@echo off
rem 早盘策略简报（宏观+隔夜外盘 → 利好利空 → 微信推送 → 归档 docs/premkt/）
rem 计划任务 StockAnalysis_PremktBrief：交易日 08:00
cd /d "%~dp0\.."
python _premkt_brief.py
