# -*- coding: utf-8 -*-
"""exe 真实交互测试（2026-11-29）：非离屏启动 → 真实点击控件 → 截图存 PNG。

与 smoke_exe_ui.py（offscreen 构造）不同，本脚本：
  · 使用真实窗口（windows 平台插件），控件有真实坐标/尺寸
  · 用 QTest.mouseClick 真点按钮、切 Tab
  · 用 widget.grab() 截图落 data/stats/e2e_shots/*.png，供人眼验证

用法：python smalltools/verify/e2e_click_test.py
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

os.environ.pop('QT_QPA_PLATFORM', None)   # 关键：不用 offscreen
ROOT = _ROOT
sys.path.insert(0, os.path.join(ROOT, 'AutoQuant'))
SHOT_DIR = os.path.join(ROOT, 'data', 'stats', 'e2e_shots')
os.makedirs(SHOT_DIR, exist_ok=True)

from PyQt5.QtWidgets import QApplication, QTabWidget, QPushButton, QWidget, QMessageBox
from PyQt5.QtCore import QEventLoop, QTimer, QPoint
from PyQt5.QtTest import QTest

app = QApplication([])

# 2026-11-29：退出时若云端同步未完会弹 QMessageBox（app.py closeEvent），
# 测试里自动点「是」强制退出，避免进程挂住等 10 分钟。
_orig_question = QMessageBox.question
def _auto_no_cloud_wait(*args, **kwargs):
    title = str(args[1]) if len(args) > 1 else ''
    if '云端同步' in title or '同步进行中' in title:
        return QMessageBox.Yes
    return _orig_question(*args, **kwargs)
QMessageBox.question = staticmethod(_auto_no_cloud_wait)
log = []


def save_shot(widget, name):
    path = os.path.join(SHOT_DIR, name + '.png')
    try:
        pm = widget.grab()
        pm.save(path, 'PNG')
        log.append(('shot', name, pm.width(), pm.height(), path))
        return path
    except Exception as e:
        log.append(('shot-fail', name, str(e)[:120]))
        return None


def pump(ms):
    """跑事件循环 ms 毫秒（让渲染/异步落定）。"""
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec_()


print('=== exe 真实交互测试 ===')
t0 = time.time()
from ui.gui.app import MainWindow
w = MainWindow()
w.resize(1600, 1000)
w.show()
pump(1200)   # 等首帧
log.append(('MainWindow shown', w.isVisible(), '%.1fs' % (time.time() - t0)))
save_shot(w, '00_main_window')

# 主标签树由 MainWindow 内部 QTimer.singleShot(50) 自动构建，
# 上面 pump(1200) 已触发；不要手动再调（会二次执行→QLabel已删除）。
pump(2500)   # 再等标签树建完
has_tabs = len(w.findChildren(QTabWidget)) > 0
log.append(('自动构建标签树', has_tabs, '%d个QTabWidget' % len(w.findChildren(QTabWidget))))
save_shot(w, '01_after_build')

# 找所有 QTabWidget，逐个切 Tab 并截图（只截前3个 tab widget，避免过多）
tabs = w.findChildren(QTabWidget)
log.append(('QTabWidget count', len(tabs), ''))
for ti, tw in enumerate(tabs[:3]):
    for i in range(min(tw.count(), 8)):
        name = tw.tabText(i)
        tw.setCurrentIndex(i)
        pump(350)
        safe = ''.join(c if c.isalnum() else '_' for c in name)[:16]
        save_shot(tw, 'tab%d_%d_%s' % (ti, i, safe))

# QMT 监控 Tab：切过去、点刷新、点 WBO 加载，各截图
qmt = getattr(w, 'qmt_monitor_tab', None)
if qmt is None:
    # 兜底：按名字找
    for tw in tabs:
        for i in range(tw.count()):
            if 'QMT' in tw.tabText(i).upper():
                tw.setCurrentIndex(i)
                qmt = tw.widget(i)
                break
        if qmt:
            break

if qmt is not None:
    log.append(('QMT tab found', type(qmt).__name__, ''))
    # 让 QMT tab 成为当前显示页
    for tw in tabs:
        for i in range(tw.count()):
            if tw.widget(i) is qmt:
                tw.setCurrentIndex(i)
    pump(600)
    save_shot(qmt, '10_qmt_initial')

    # 记录控件坐标（用户要求：控件应有坐标）
    btns = qmt.findChildren(QPushButton)
    coords = [(b.text()[:12], b.x(), b.y(), b.width(), b.height(), b.isVisible())
              for b in btns[:12]]
    log.append(('QMT buttons', len(btns), str(coords)))

    # 真点「刷新」类按钮
    clicked = []
    for b in btns:
        t = b.text()
        if any(k in t for k in ('刷新', '查询', '状态')):
            QTest.mouseClick(b, __import__('PyQt5.QtCore', fromlist=['Qt']).Qt.LeftButton)
            clicked.append(t)
            pump(2500)   # 等 worker 取数
            break
    log.append(('QMT clicked', clicked, ''))
    save_shot(qmt, '11_qmt_after_refresh')

    # 点 WBO「打开」（按钮实际文本 = "📂 打开"）
    for b in btns:
        if '打开' in b.text():
            QTest.mouseClick(b, __import__('PyQt5.QtCore', fromlist=['Qt']).Qt.LeftButton)
            pump(900)
            txtlen = len(qmt.wbo_edit.toPlainText()) if hasattr(qmt, 'wbo_edit') else -1
            log.append(('QMT clicked 打开', b.text(), 'wbo_edit=%d字符 status=%s'
                        % (txtlen, qmt.status.text()[:60] if hasattr(qmt, 'status') else '')))
            break
    save_shot(qmt, '12_qmt_wbo')
else:
    log.append(('QMT tab', False, 'not found'))

print('\n=== 结果 ===')
for row in log:
    print(row)
print('\n截图目录:', SHOT_DIR)
w.close()
