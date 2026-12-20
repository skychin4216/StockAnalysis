@echo off
REM 守护看门狗启动器（由登录触发任务 StockAnalysis_Watchdog 或手动启动）。
REM 单例：watchdog.py 内部用 _watchdog.lock 排他锁，重复启动会自动退出。
"C:\Program Files\Python313\python.exe" -u "E:\Android\StockAnalysis\smalltools\daemon\watchdog.py" >> "E:\Android\StockAnalysis\smalltools\daemon\run\_daemon_watchdog.log" 2>&1
