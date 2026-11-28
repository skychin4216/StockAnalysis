# -*- coding: utf-8 -*-
"""QMT 全景监控 Tab（2026-11-28）。

把此前要靠命令行/翻日志才能看到的信息集中到 exe：
  · 数据源 DATA_SOURCE 档位 / QMT 策略版本 banner / 日志心跳
  · QMT 策略关键工作日志（KLINE_EXPORT/QMT_HIST/SUBMIT/PASSORDER/DEAL...）
  · 全历史导出进度 qmt_kline_store.json（导出只数/日期范围）
  · 桥接文件新鲜度 + 心跳状态
  · 模拟盘对账（已报未成交 / 已成交）
  · 一键操作：请求全历史 / 查状态 / 台账桥接到 PC 银泰账户

数据全部来自 smalltools/_qmt_status.py（与 CLI 单一事实源），不另写取数逻辑。
"""
import io
import os
import sys

from PyQt5.QtWidgets import QApplication
from PyQt5.QtCore import QTimer, QThread, pyqtSignal, Qt
from PyQt5.QtWidgets import (QCheckBox, QFileDialog, QFrame, QGroupBox, QHBoxLayout,
                             QLabel, QMessageBox, QPlainTextEdit, QPushButton,
                             QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

def _find_repo():
    """定位真实仓库根（frozen exe 时 __file__ 指向打包目录，必须多候选）。"""
    cands = [os.environ.get('STOCKANALYSIS_ROOT', '')]
    here = os.path.dirname(os.path.abspath(__file__))
    cands += [os.path.normpath(os.path.join(here, '..', '..', '..')),
              os.path.dirname(os.path.abspath(sys.executable)),
              r'E:\Android\StockAnalysis', r'D:\StockAnalysis']
    for root in cands:
        if root and os.path.isfile(os.path.join(root, 'core', 'qmt', 'WBO.py')):
            return root
    # 找不到时退回源码推导路径（至少不崩）
    return os.path.normpath(os.path.join(here, '..', '..', '..'))


_REPO = _find_repo()
_SMALL = os.path.join(_REPO, 'smalltools')
WBO_PATH = os.path.join(_REPO, 'core', 'qmt', 'WBO.py')
# 2026-11-28：worker 线程里 import _qmt_status/_qmt_sim_audit 依赖 smalltools 在 sys.path，
# 必须在模块加载时就准备好（不能等 worker.run() 里才加，否则子线程首次 import 竞态失败）。
if os.path.isdir(_SMALL) and _SMALL not in sys.path:
    sys.path.insert(0, _SMALL)


def _load_status():
    if _SMALL not in sys.path:
        sys.path.insert(0, _SMALL)
    import _qmt_status as QS
    return QS


class _QmtWorker(QThread):
    """后台取数：collect / request_history / bridge_sim，避免主线程加载大JSON+COS网络假死。"""
    done = pyqtSignal(str, object)   # action, result

    def __init__(self, action, parent=None):
        super().__init__(parent)
        self.action = action

    def run(self):
        try:
            if self.action == 'refresh':
                QS = _load_status()
                self.done.emit('refresh', QS.collect())
            elif self.action == 'request':
                import _qmt_history_sync as QH
                QH.request(all_=True)
                self.done.emit('request', True)
            elif self.action == 'bridge':
                import _qmt_sim_to_view as BR
                self.done.emit('bridge', BR.bridge(dry=False, push=True))
        except Exception as e:
            self.done.emit('error', str(e))


class QmtMonitorTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setInterval(15000)
        self._timer.timeout.connect(self.refresh)
        self._worker = None
        self._init_ui()
        QTimer.singleShot(1800, self.refresh)

    def _init_ui(self):
        lay = QVBoxLayout(self)

        tip = QLabel(
            "QMT 全景监控（与命令行 `_qmt_status.py` 共用一个事实源）\n"
            "· 数据源 DATA_SOURCE=QMT 走 QMT 全历史；OFFLINE/AUTO 走本地 kline_store（回测例外）\n"
            "· QMT 策略 print 输出在 XtClient_FormulaOutput_YYYYMMDD.log（非 Formula.log）\n"
            "· 「全历史导出」由 QMT 每轮拉 50 只写 qmt_kline_store.json（断点续传），勾选自动刷新可盯进度")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#9aa0a6;")
        lay.addWidget(tip)

        ctl = QHBoxLayout()
        self.refresh_btn = QPushButton("🔄 刷新")
        self.refresh_btn.clicked.connect(self.refresh)
        ctl.addWidget(self.refresh_btn)
        self.auto_chk = QCheckBox("自动刷新(15s)")
        self.auto_chk.toggled.connect(self._on_auto)
        ctl.addWidget(self.auto_chk)
        ctl.addStretch()
        b_req = QPushButton("📥 请求全历史")
        b_req.setToolTip("生成 830 只 QMT 全历史请求（status=pending）")
        b_req.clicked.connect(self.request_history)
        ctl.addWidget(b_req)
        b_bridge = QPushButton("🔗 台账→PC银泰")
        b_bridge.setToolTip("把 sim_positions.json 模拟成交桥接到 PC qmt_live 账户 + 推 APK")
        b_bridge.clicked.connect(self.bridge_sim)
        ctl.addWidget(b_bridge)
        lay.addLayout(ctl)

        # 顶部状态卡
        self.info = QPlainTextEdit()
        self.info.setReadOnly(True)
        self.info.setMaximumBlockCount(120)
        self.info.setStyleSheet("background:#121A24; color:#CFD8E3; font-family:Consolas; font-size:11px;")
        lay.addWidget(self.info, 1)

        # 桥接文件表
        box = QGroupBox("📁 桥接文件新鲜度")
        bl = QVBoxLayout(box)
        self.tbl = QTableWidget(0, 4)
        self.tbl.setHorizontalHeaderLabels(["文件", "大小", "更新时间", "距今(分)"])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tbl.horizontalHeader().setStretchLastSection(True)
        bl.addWidget(self.tbl)
        lay.addWidget(box, 1)

        # 关键日志
        logbox = QGroupBox("📝 QMT 关键工作日志（QMT_HIST/SUBMIT/PASSORDER/DEAL/BLOCKED）")
        ll = QVBoxLayout(logbox)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(500)
        self.log.setStyleSheet("background:#0E1116; color:#FFB74D; font-family:Consolas; font-size:11px;")
        ll.addWidget(self.log, 1)
        lay.addWidget(logbox, 1)

        # WBO.py 源码查看/编辑/复制（2026-11-28：避免每次去 core/qmt 找文件）
        wbo_box = QGroupBox("📄 WBO.py 源码（core/qmt/WBO.py · 可编辑后复制进 QMT 编辑器）")
        wl = QVBoxLayout(wbo_box)
        wrow = QHBoxLayout()
        wrow.addWidget(QLabel("文件："))
        self.wbo_path_label = QLabel(WBO_PATH)
        self.wbo_path_label.setStyleSheet("color:#9aa0a6;")
        wrow.addWidget(self.wbo_path_label, 1)
        for text, slot, tip_ in (
                ("📂 打开", self.wbo_open, "从磁盘重新加载 WBO.py"),
                ("📋 复制全部", self.wbo_copy, "复制源码到剪贴板，粘贴进 QMT 策略编辑器"),
                ("💾 保存", self.wbo_save, "保存编辑到 core/qmt/WBO.py（明文单一事实源）"),
                ("💾 另存为", self.wbo_saveas, "另存到指定路径")):
            b = QPushButton(text)
            b.setToolTip(tip_)
            b.clicked.connect(slot)
            wrow.addWidget(b)
        wl.addLayout(wrow)
        self.wbo_edit = QPlainTextEdit()
        self.wbo_edit.setStyleSheet(
            "background:#0E1116; color:#CFD8E3; font-family:Consolas; font-size:11px;")
        wl.addWidget(self.wbo_edit, 2)
        lay.addWidget(wbo_box, 2)

        self.status = QLabel("就绪")
        self.status.setStyleSheet("color:#9aa0a6;")
        lay.addWidget(self.status)

    # ── WBO.py 源码 ────────────────────────────────────────
    def wbo_open(self):
        try:
            src = io.open(WBO_PATH, encoding='utf-8').read()
            self.wbo_edit.setPlainText(src)
            self.status.setText("已加载 WBO.py（%d 字符）" % len(src))
        except Exception as e:
            self.status.setText("加载失败：%s" % e)

    def wbo_copy(self):
        QApplication.clipboard().setText(self.wbo_edit.toPlainText())
        self.status.setText("源码已复制到剪贴板（粘贴进 QMT 策略编辑器后重编译）")

    def wbo_save(self):
        try:
            src = self.wbo_edit.toPlainText()
            tmp = WBO_PATH + '.tmp'
            io.open(tmp, 'w', encoding='utf-8', newline='').write(src)
            os.replace(tmp, WBO_PATH)
            # 同步明文留档
            readable = os.path.join(_REPO, '_qmt_readonly', 'python', 'WBO_readable.py')
            if os.path.isfile(readable):
                io.open(readable, 'w', encoding='utf-8', newline='').write(src)
            self.status.setText("已保存 WBO.py 到 core/qmt（%d 字符）" % len(src))
        except Exception as e:
            QMessageBox.warning(self, "保存失败", str(e))

    def wbo_saveas(self):
        path, _ = QFileDialog.getSaveFileName(self, "另存 WBO.py", WBO_PATH, "Python (*.py)")
        if not path:
            return
        try:
            io.open(path, 'w', encoding='utf-8', newline='').write(self.wbo_edit.toPlainText())
            self.status.setText("已另存：%s" % path)
        except Exception as e:
            QMessageBox.warning(self, "另存失败", str(e))

    def _on_auto(self, on):
        if on:
            self._timer.start()
        else:
            self._timer.stop()

    def refresh(self):
        if self._worker is not None and self._worker.isRunning():
            return
        self._worker = _QmtWorker('refresh', self)
        self._worker.done.connect(self._on_worker_done)
        self._worker.start()

    def _on_worker_done(self, action, result):
        if action == 'error':
            self.status.setText("操作失败：%s" % result)
            return
        if action == 'request':
            self.status.setText("已生成 830 只全历史请求（status=pending），QMT 下轮开始拉")
            self.refresh()
            return
        if action == 'bridge':
            self.status.setText("已桥接 %d 只模拟持仓到 PC 银泰账户" % len(result or []))
            self.refresh()
            return
        self._render(result)

    def _render(self, d):
        hb = d['heartbeat']
        hs = d['history']
        sm = d['sim']
        lg = d['log']
        info = (
            "数据源 DATA_SOURCE = %s\n"
            "策略版本 banner = %s\n"
            "日志 %s 更新于 %s (%.1f 分钟前)\n"
            "心跳 live=%s sim=%s account=%s age=%ss\n"
            "全历史导出 status=%s  %d/%d 只  中位 %d 根  %s ~ %s  文件=%s\n"
            "模拟盘 QMT日志 passorder %s 次 / 台账持仓 %s 只\n"
            "关键计数 %s"
        ) % (
            d['data_source'], lg['banner'], lg['file'], lg['last_mtime'], lg['age_min'] or 0,
            hb['live'], hb['sim'], hb['account'], hb['age_sec'],
            hs['req_status'], hs['exported'], hs['req_total'], hs['bars_median'],
            hs['first_date'], hs['last_date'], hs['exists'],
            sm.get('passorder_total'), sm.get('sim_positions'),
            ', '.join('%s=%d' % (k, v) for k, v in sorted(lg['counts'].items())))
        self.info.setPlainText(info)

        files = d['bridge_files']
        self.tbl.setRowCount(len(files))
        for i, (n, f) in enumerate(files.items()):
            cells = [n, '%d B' % f['size'], f['mtime'] or '-',
                     '%.1f' % f['age_min'] if f['age_min'] is not None else '-']
            for j, t in enumerate(cells):
                self.tbl.setItem(i, j, QTableWidgetItem(t))
        self.tbl.resizeColumnsToContents()

        self.log.setPlainText('\n'.join(lg['recent']) or '（暂无关键日志）')
        self.status.setText("刷新于 %s" % lg['last_mtime'])

    def _start_action(self, action):
        if self._worker is not None and self._worker.isRunning():
            self.status.setText("上一步仍在执行，请稍候")
            return
        self._worker = _QmtWorker(action, self)
        self._worker.done.connect(self._on_worker_done)
        self._worker.start()

    def request_history(self):
        self._start_action('request')

    def bridge_sim(self):
        self._start_action('bridge')
