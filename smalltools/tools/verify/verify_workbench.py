# -*- coding: utf-8 -*-
"""无头验证 AutoQuant 工作台（CI/沙箱用）。

验证项：
  1. PyQt5 可导入；GUI 模块（workbench_home_tab / workbench_tab）可导入。
  2. WorkbenchHomeTab 可在 offscreen 下实例化，点全部动作钮不崩
     （GUI 点击测试 monkeypatch subprocess.Popen 为「记录命令不执行」，避免真实网络子进程挂起）。
  3. _workbench_actions 调度器对 7 个动作返回 (bool, str) 结构（网络类动作 mock 掉）。
  4. 离线动作 action_unwind() 对实仓可跑出结果（kline_store，无需网络）。

用法：python smalltools/verify/verify_workbench.py
退出码 0=全部通过 / 1=有失败。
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

import os
import sys
import subprocess as _sp

ROOT = _ROOT
SMALL = os.path.join(ROOT, "smalltools")
AUTOQ = os.path.join(ROOT, "AutoQuant")
for _p in (SMALL, AUTOQ, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

_results = []


def check(name, cond, extra=""):
    _results.append(cond)
    print(f"[{'PASS' if cond else 'FAIL'}] {name} {extra}")


# 0. PyQt5 + offscreen
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PyQt5.QtWidgets import QApplication  # noqa: F401
    check("PyQt5 可导入", True)
except Exception as e:  # noqa: BLE001
    check("PyQt5 可导入", False, str(e))
    sys.exit(1)

# 1. GUI 模块导入
try:
    from ui.gui.workbench_home_tab import WorkbenchHomeTab  # noqa: F401
    from ui.gui.workbench_tab import WorkbenchBacktestTab  # noqa: F401
    check("GUI 模块导入", True)
except Exception as e:  # noqa: BLE001
    check("GUI 模块导入", False, str(e))
    print(e)
    sys.exit(1)

# 2. 实例化 + 点击（monkeypatch Popen，避免真实网络子进程挂起）
_real_popen = _sp.Popen
_calls = []


class _Dummy:
    def __init__(self, *a, **k):
        _calls.append(a)
        self.stdout = iter([])

    def wait(self):
        return 0


def _fake_popen(*a, **k):
    return _Dummy(*a, **k)


_sp.Popen = _fake_popen
try:
    app = QApplication.instance() or QApplication(sys.argv)
    tab = WorkbenchHomeTab(main_tabs=None)
    tab.show()
    for key in ["select", "holdings", "ttrade", "unwind", "backtest", "sync", "refresh"]:
        try:
            tab.on_action(key)
        except Exception as e:  # noqa: BLE001
            check(f"动作点击 {key}", False, str(e))
            break
    else:
        check("7 动作钮点击无异常", True, f"触发子进程命令 {len(_calls)} 次")
finally:
    _sp.Popen = _real_popen

# 3. 调度器结构（网络类动作 mock，避免沙箱真实联网）
from workbench.workbench import workbench_actions as wa # noqa: E402
for _fn in ("refresh_selection", "sync_holdings", "action_holdings", "action_ttrade"):
    setattr(wa, _fn, lambda: (True, "[mock]"))
try:
    for key in ["select", "holdings", "ttrade", "unwind", "backtest", "sync", "refresh"]:
        r = wa.run_action(key)
        assert isinstance(r, tuple) and len(r) == 2 and isinstance(r[1], str), f"{key}->{r!r}"
    check("调度器 7 动作返回 (bool,str)", True)
except Exception as e:  # noqa: BLE001
    check("调度器 7 动作返回 (bool,str)", False, str(e))

# 4. 离线 unwind 实跑（kline_store，无需网络）
try:
    ok, msg = wa.run_action("unwind")
    assert isinstance(msg, str)
    check("action_unwind 离线可跑", True, f"ok={ok} len={len(msg)}")
except Exception as e:  # noqa: BLE001
    check("action_unwind 离线可跑", False, str(e))

passed = sum(1 for _c in _results if _c)
total = len(_results)
print(f"\n==== 验证 {passed}/{total} 通过 {'PASS' if passed == total else 'FAIL'} ====")
sys.exit(0 if passed == total else 1)
