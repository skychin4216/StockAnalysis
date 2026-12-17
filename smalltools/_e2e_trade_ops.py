# -*- coding: utf-8 -*-
"""trade_ops 页真实点击测试（2026-12-17）：复选框 + 统一操作栏 + 操作台旁两Tab。"""
import os
import sys
import time

os.environ.pop('QT_QPA_PLATFORM', None)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'AutoQuant'))
from PyQt5.QtWidgets import QApplication, QCheckBox, QPushButton, QMessageBox

app = QApplication([])
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
from ui.gui.trade_ops_tab import TradeOpsTab

w = TradeOpsTab()
w.show()
from PyQt5.QtCore import QEventLoop, QTimer
def pump(ms):
    l = QEventLoop(); QTimer.singleShot(ms, l.quit); l.exec_()
pump(500)

print('=== 结果 ===')
# 1. 复选框数量
chks = w.findChildren(QCheckBox)
print('复选框', len(chks), [c.text()[:24] for c in chks[:8]])
# 2. 统一操作栏按钮
btns = [b.text() for b in w.findChildren(QPushButton)]
print('执行按钮' in btns, [b for b in btns if '执行勾选' in b], '复制勾选的命令' in btns, '全选' in btns, '全不选' in btns)
print('按钮列表', btns[:16])
# 3. 旧每卡按钮应消失
print('旧单卡执行按钮数', sum(1 for b in btns if b == '▶ 执行'))
# 4. Tab
print('Tab', [w.main_tabs.tabText(i) for i in range(w.main_tabs.count())])
# 5. 勾选测试
w._toggle_all(False); print('全不选后', len(w._checked_steps()))
w._toggle_all(True); print('全选后', len(w._checked_steps()))
# 6. 复制勾选命令（不真执行）
w._copy_checked(); print('复制状态', w.runner.status.text()[:60])
# 截图
w.grab().save(os.path.join(ROOT, 'data', '_stats', 'e2e_shots', 'trade_ops_checkbox.png'))
w.close()
