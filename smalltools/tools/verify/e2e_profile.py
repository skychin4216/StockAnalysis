# -*- coding: utf-8 -*-
"""exe 启动慢定位（2026-11-29）：monkey-patch 关键函数，逐阶段计时。

非离屏真实窗口，记录：
  - MainWindow.__init__ / init_ui / _build_ui_phase2 各阶段
  - 每个 Tab widget 构造耗时（findChildren 前后差值）
  - 各 Python 模块 import 耗时（通过 import hook）
  - 后台线程启动（DAG/云端）
输出 data/stats/e2e_profile.json + 控制台 TOP10。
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
import time
import json

os.environ.pop('QT_QPA_PLATFORM', None)
ROOT = _ROOT
sys.path.insert(0, os.path.join(ROOT, 'AutoQuant'))
OUT = os.path.join(ROOT, 'data', 'stats', 'e2e_profile.json')

from PyQt5.QtWidgets import QApplication, QTabWidget, QMessageBox
from PyQt5.QtCore import QEventLoop, QTimer, QThread

app = QApplication([])
_orig_question = QMessageBox.question
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes if '云端' in str(a[1] if len(a)>1 else '') else _orig_question(*a, **k))

T = time.perf_counter()
marks = []


def mark(label):
    global T
    now = time.perf_counter()
    marks.append((label, round((now - T) * 1000, 1)))
    T = now


# ── import hook：记录慢 import ──
slow_imports = []
_orig_import = __builtins__.__import__
def _timed_import(name, *args, **kwargs):
    t = time.perf_counter()
    try:
        return _orig_import(name, *args, **kwargs)
    finally:
        dt = (time.perf_counter() - t) * 1000
        if dt > 250:
            slow_imports.append((name, round(dt, 1)))
__builtins__.__import__ = _timed_import

mark('QApplication 就绪')

# ── 包裹关键类方法 ──
import ui.gui.app as APP
_orig_init = APP.MainWindow.__init__
def timed_init(self):
    t = time.perf_counter(); _orig_init(self)
    marks.append(('MainWindow.__init__', round((time.perf_counter()-t)*1000, 1)))
APP.MainWindow.__init__ = timed_init

_orig_b2 = APP.MainWindow._build_ui_phase2
def timed_b2(self):
    t = time.perf_counter()
    try:
        return _orig_b2(self)
    finally:
        marks.append(('_build_ui_phase2 总', round((time.perf_counter()-t)*1000, 1)))
APP.MainWindow._build_ui_phase2 = timed_b2

# ── 包裹 QThread.start 记录后台线程 ──
_orig_start = QThread.start
def timed_start(self, *a, **k):
    marks.append(('QThread.start:' + type(self).__name__, 0))
    return _orig_start(self, *a, **k)
QThread.start = timed_start

w = APP.MainWindow()
w.resize(1600, 1000)
w.show()
mark('MainWindow show 完成')

# 等自动构建（单次 QTimer），再 pump
loop = QEventLoop(); QTimer.singleShot(12000, loop.quit); loop.exec_()
mark('pump 12s 后（后台DAG跑完）')

tabs = w.findChildren(QTabWidget)
print('QTabWidget', len(tabs), 'marks so far', len(marks))

# 逐 Tab 切换 + 渲染耗时（只切第一个 tab widget 的 6 页）
tab_cost = []
if tabs:
    tw = tabs[0]
    for i in range(tw.count()):
        t = time.perf_counter()
        tw.setCurrentIndex(i)
        loop = QEventLoop(); QTimer.singleShot(200, loop.quit); loop.exec_()
        tab_cost.append((tw.tabText(i), round((time.perf_counter()-t)*1000, 1)))
    mark('逐Tab切换完成')

doc = {'ts': time.time(), 'marks': marks, 'slow_imports': sorted(slow_imports, key=lambda x:-x[1])[:20],
       'tab_switch_ms': tab_cost, 'total_ms': round((time.perf_counter() - (time.perf_counter()-sum(m[1] for m in marks)))*1000,1)}
json.dump(doc, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)

print('\n=== 阶段耗时（ms）===')
for k, v in sorted(marks, key=lambda x: -x[1])[:20]:
    print(' %8.1f  %s' % (v, k))
print('\n=== 慢 import（ms，>250）===')
for k, v in sorted(slow_imports, key=lambda x:-x[1])[:15]:
    print(' %8.1f  %s' % (v, k))
print('\n=== Tab 切换（ms）===')
for k, v in tab_cost:
    print(' %8.1f  %s' % (v, k))
print('\n落盘', OUT)
w.close()
