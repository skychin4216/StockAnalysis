# -*- coding: utf-8 -*-
"""全量回溯拟合驱动（后台 detached 运行，小时级）：
  ① walk_forward.py 全量（WF_START=2008-08-15，无缓存则 216 窗口）→ _records/selected_*.json
  ② export_params.py（默认读 selected_*.json，自洽不依赖 refit 缓存）→ 刷新 backtest_params.json
  ③ 自动 git 提交刷新后的 backtest_params.json
  ④ 写 DONE 标记文件
由 `python -c` 以 DETACHED_PROCESS 拉起，父进程立即返回，本进程独立跑完。
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import subprocess
import sys
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import datetime

ROOT = r"e:\Android\StockAnalysis"
SMALL = os.path.join(ROOT, "smalltools")
os.chdir(SMALL)
PY = sys.executable

print("[fit] ① walk-forward 全量开始", flush=True)
r1 = subprocess.run([PY, "-u", "bt/forward/walk_forward.py"],
                    env={**os.environ, "WF_START": "2008-08-15"},
                    check=False)
print("[fit] ① 结束 rc=%s" % r1.returncode, flush=True)

print("[fit] ② 导出 backtest_params.json", flush=True)
r2 = subprocess.run([PY, "-u", "util/export_params.py"], check=False)
print("[fit] ② 结束 rc=%s" % r2.returncode, flush=True)

subprocess.run(["git", "add", "app/src/main/assets/backtest_params.json"],
                cwd=ROOT, check=False)
subprocess.run(["git", "commit", "-m",
                "回溯拟合(全量walk-forward)：刷新 backtest_params.json"],
              cwd=ROOT, check=False)

flag = os.path.join(ROOT, "data", "_records",
                    "_fit_done_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + ".flag")
with open(flag, "w", encoding="utf-8") as f:
    f.write("wf=%s exp=%s" % (r1.returncode, r2.returncode))
print("[fit] DONE flag=%s" % flag, flush=True)
