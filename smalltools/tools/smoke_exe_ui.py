# -*- coding: utf-8 -*-
"""exe UI 冒烟测试（2026-11-28）：离屏启动 MainWindow，遍历所有 Tab 检查加载。

用源码态 app.py（与 exe 同一份代码），不依赖打包环境。
检查：
  - MainWindow 构造无异常
  - 所有 Tab 可实例化、非空
  - QMT监控 Tab 的 refresh / WBO 编辑器可用
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---
from util import bootstrap as _bootstrap # noqa: E402
_bootstrap.ensure_path()  # 2026-12-02：QMT 子目录迁入 qmt/ 后仍需裸名可解析

import os, sys, time, traceback
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
ROOT = _ROOT
sys.path.insert(0, os.path.join(ROOT, 'AutoQuant'))

from PyQt5.QtWidgets import QApplication
from PyQt5.QtCore import QEventLoop, QTimer

app = QApplication([])
results = []

try:
    from ui.gui.app import MainWindow
    t0 = time.time()
    w = MainWindow()
    results.append(('MainWindow 构造', True, '%.1fs' % (time.time()-t0)))
    # 主标签树在 _build_ui_phase2 里延迟构建（main() 用 QTimer 调），冒烟测试手动触发
    try:
        t1 = time.time()
        w._build_ui_phase2()
        results.append(('_build_ui_phase2', True, '%.1fs' % (time.time()-t1)))
    except Exception as e:
        results.append(('_build_ui_phase2', False, str(e)[:200]))
except Exception as e:
    results.append(('MainWindow 构造', False, str(e)[:200]))
    w = None

if w:
    # 找 QTabWidget（可能有多个：left/right panel）
    from PyQt5.QtWidgets import QTabWidget
    tabs = w.findChildren(QTabWidget)
    total = 0
    for ti, tw in enumerate(tabs):
        for i in range(tw.count()):
            name = tw.tabText(i)
            widget = tw.widget(i)
            total += 1
            ok = widget is not None
            results.append(('Tab#%d %s' % (ti, name), ok, type(widget).__name__ if widget else 'None'))

    # QMT监控专项
    qmt = getattr(w, 'qmt_monitor_tab', None)
    if qmt:
        try:
            qmt.wbo_open()
            results.append(('QMT监控 WBO加载', len(qmt.wbo_edit.toPlainText()) > 1000,
                            '%d字符' % len(qmt.wbo_edit.toPlainText())))
        except Exception as e:
            results.append(('QMT监控 WBO加载', False, str(e)[:150]))
        try:
            # 冒烟测试直接验证 collect+render 通路（worker 异步在遍历77Tab后CPU争抢可能超时）
            from qmt import qmt_status as QS 
            d = QS.collect()
            # 2026-12-01：LazyTab 只代理非下划线属性，必须走公开入口 render_snapshot
            if hasattr(qmt, 'render_snapshot'):
                qmt.render_snapshot(d)
            else:
                qmt._render(d)
            results.append(('QMT监控 refresh(collect+render)',
                            len(qmt.info.toPlainText()) > 50 and qmt.tbl.rowCount() > 0,
                            '%d字符/%d行' % (len(qmt.info.toPlainText()), qmt.tbl.rowCount())))
        except Exception as e:
            results.append(('QMT监控 refresh', False, str(e)[:150]))
    else:
        results.append(('QMT监控 Tab存在', False, '未找到 qmt_monitor_tab 属性'))

    # 统计页专项（2026-12-01 新增「中线选股回测」子页）
    stats = getattr(w, 'stats_tab', None)
    if stats:
        try:
            subs = [stats.inner.tabText(i) for i in range(stats.inner.count())]
            results.append(('统计页子Tab', '中线选股回测' in subs, ' / '.join(subs)))
            results.append(('中线选股回测 总表',
                            stats.mid_table.rowCount() > 0,
                            '%d行 · %s' % (stats.mid_table.rowCount(), stats.mid_status.text()[:60])))
            results.append(('中线选股回测 分状态表',
                            stats.mid_state_table.rowCount() > 0,
                            '%d行' % stats.mid_state_table.rowCount()))
        except Exception as e:
            results.append(('统计页专项', False, str(e)[:150]))
    else:
        results.append(('统计页 Tab存在', False, '未找到 stats_tab 属性'))

    # 运维命令专项（2026-12-01 新增：K 线维护 / 云同步 / 事件与新闻）
    ops = getattr(w, 'ops_tab', None)
    if ops:
        try:
            subs = [ops.inner.tabText(i) for i in range(ops.inner.count())]
            results.append(('运维命令子Tab', len(subs) == 3, ' / '.join(subs)))
            results.append(('K线维护 概况', 'MB' in ops.kline.status.text(),
                            ops.kline.status.text()[:90]))
            results.append(('事件与新闻 概览', '事件库' in ops.intel.log.toPlainText(),
                            ops.intel.log.toPlainText().splitlines()[0][:60]
                            if ops.intel.log.toPlainText() else '空'))
        except Exception as e:
            results.append(('运维命令专项', False, str(e)[:150]))
    else:
        results.append(('运维命令 Tab存在', False, '未找到 ops_tab 属性'))

print('=== exe UI 冒烟测试 ===')
print('Tab 总数', total)
n_ok = sum(1 for _, ok, _ in results if ok)
for name, ok, detail in results:
    print(' ', '✅' if ok else '❌', name, '|', detail)
print('通过 %d/%d' % (n_ok, len(results)))
