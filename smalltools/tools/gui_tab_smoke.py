# -*- coding: utf-8 -*-
"""exe/源码 GUI 全 Tab 功能冒烟（离屏，2026-12-03 目录重构后建立）。

做三件事：
  1) 递归遍历所有 QTabWidget → 逐个 setCurrentIndex + 强制 LazyTab 实例化，记录构造耗时与异常；
  2) 每个页面找「主动作」按钮（刷新/加载/查询/更新/重算/扫描/运行/开始/打开），离屏真点一次，
     记录耗时 + 状态文本；
  3) 结果落 data/stats/gui_verify.json，并在 stdout 打表。

用法：python smalltools/tools/gui_tab_smoke.py [--click] [--wait 1200]
  不加 --click 只验证 75 个页面能否实例化；加 --click 再对每个叶子页点一次主动作按钮。
  结果落 data/stats/gui_verify.json（页面耗时/异常/按钮状态）。
"""
import json
import os
import sys
import time
import traceback

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('AQ_NO_AUTO_REFRESH', '1')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'AutoQuant'))
sys.path.insert(0, os.path.join(ROOT, 'app', 'src', 'main', 'assets', 'usecases'))

from PyQt5.QtCore import QEventLoop, QTimer, Qt          # noqa: E402
from PyQt5.QtTest import QTest                          # noqa: E402
from PyQt5.QtWidgets import (QApplication, QDialog, QFileDialog,  # noqa: E402
                             QMessageBox, QPushButton, QTabWidget, QWidget)

WAIT = 1500
DANGER_MODE = '--danger' in sys.argv          # 只「记录」危险按钮，不点
DANGER_CLICK = '--danger-click' in sys.argv   # 真点（需同时 AQ_DRY=1）
CLICK = ('--click' in sys.argv) or ('--all' in sys.argv) or DANGER_MODE
if DANGER_CLICK and os.environ.get('AQ_DRY') != '1':
    print('⛔ --danger-click 需要同时设置 AQ_DRY=1（否则会真下单/真推送/真删数据）')
    sys.exit(2)
LIMIT = 4 if '--all' in sys.argv else 1
for i, a in enumerate(sys.argv):
    if a == '--wait' and i + 1 < len(sys.argv):
        WAIT = int(sys.argv[i + 1])

# 模态框自动放行，避免离屏挂死
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.Ok)
QMessageBox.critical = staticmethod(lambda *a, **k: QMessageBox.Ok)
QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.Ok)
QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: ('', ''))
QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: ('', ''))
QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: '')
QDialog.exec_ = lambda self: 0

ACTION_KW = ('刷新', '加载', '查询', '更新', '重算', '扫描', '运行', '开始', '打开', '读取', '评估',
             '计算', '生成', '导出', '预览', '检测', '分析', '合并', '同步', '拉起', '诊断')
# 会改状态/发钱/删数据的按钮，冒烟不点（--all 模式也跳过）
DANGER_KW = ('删除', '清空', '清理', '重置', '恢复默认', '下单', '买入', '卖出', '建仓', '推送',
             '上传', '发布', '导入', '覆盖', '退出', '终止', '强制', '停用')


def pump(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec_()


def status_of(w):
    for attr in ('status', 'status_label', 'statusLine', 'status_text', 'info'):
        v = getattr(w, attr, None)
        if v is not None and hasattr(v, 'text'):
            try:
                t = v.text()
                if t:
                    return str(t)[:90]
            except Exception:
                pass
    return ''


def ensure_real(w):
    """LazyTab 强制实体化。"""
    if hasattr(w, '_ensure_real'):
        t0 = time.time()
        w._ensure_real()
        return time.time() - t0
    return 0.0


def walk(tw, path='', out=None, depth=0, objs=None):
    out = out if out is not None else []
    objs = objs if objs is not None else []
    for i in range(tw.count()):
        title = tw.tabText(i)
        node = '%s/%s' % (path, title) if path else title
        w = tw.widget(i)
        row = {'path': node, 'title': title, 'depth': depth,
               'type': type(w).__name__, 'init_ms': 0, 'error': '', 'status': ''}
        try:
            tw.setCurrentIndex(i)
            pump(50)
            row['init_ms'] = int(ensure_real(w) * 1000)
            row['type'] = type(w).__name__
            pump(60)
            row['status'] = status_of(w)
        except Exception as e:
            row['error'] = '%s: %s' % (type(e).__name__, str(e)[:120])
        subs = w.findChildren(QTabWidget) if isinstance(w, QWidget) else []
        row['leaf'] = not subs
        out.append(row)
        objs.append((''.join(row['path']), w))
        for sub in subs:
            if sub is tw:
                continue
            walk(sub, node, out, depth + 1, objs)
    return out, objs


def click_primary(w, wait_ms, limit=1):
    """点本页动作按钮（limit 个），返回 [(按钮文本, 耗时ms, 状态, 错误), ...]。"""
    btns = []
    for b in w.findChildren(QPushButton):
        try:
            t = b.text() or ''
            if not b.isEnabled() or (not DANGER_CLICK and any(k in t for k in DANGER_KW)):
                continue
        except RuntimeError:
            continue
        if any(k in t for k in ACTION_KW):
            btns.append(b)
        if len(btns) >= limit:
            break
    if not btns:
        return [('', 0, status_of(w), '')]
    out = []
    for btn in btns:
        t0 = time.time()
        try:
            QTest.mouseClick(btn, Qt.LeftButton)
        except Exception as e:
            out.append((btn.text(), 0, status_of(w), '%s: %s' % (type(e).__name__, str(e)[:80])))
            continue
        pump(wait_ms)
        out.append((btn.text(), int((time.time() - t0) * 1000), status_of(w), ''))
    return out



def main():
    t_app = time.time()
    app = QApplication([])
    from ui.gui.app import MainWindow        # noqa: E402
    t0 = time.time()
    win = MainWindow()
    win.resize(1600, 1000)
    win.show()
    init_s = time.time() - t0
    pump(1200)
    pump(1500)

    rows, objs = walk(win.right_panel, '')
    # 去重（同一页面可能被多层 Tab 包住）
    seen, uniq = set(), []
    for r in rows:
        if r['path'] in seen:
            continue
        seen.add(r['path'])
        uniq.append(r)

    clicked = []
    if CLICK:
        leaf_paths = {r['path'] for r in uniq if r.get('leaf') and not r['error']}
        for path, w in objs:
            if path not in leaf_paths or not isinstance(w, QWidget):
                continue
            _lim = 2 if DANGER_MODE else LIMIT
            for txt, ms, st, err in click_primary(w, WAIT, _lim):
                if not txt and not err:
                    continue
                clicked.append({'path': path, 'button': txt, 'ms': ms,
                                'status': st, 'error': err})

    res = {'generated': time.strftime('%Y-%m-%d %H:%M:%S'),
           'qt_platform': os.environ.get('QT_QPA_PLATFORM'),
           'total_s': round(time.time() - t_app, 1),
           'mainwindow_init_s': round(init_s, 2),
           'pages': uniq, 'actions': clicked}
    out = os.path.join(ROOT, 'data', 'stats', 'gui_verify.json')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(res, f, ensure_ascii=False, indent=1)

    print('=== 全 Tab 冒烟（离屏）===')
    print('MainWindow 构造 %.2fs；页面 %d 个；总耗时 %.1fs' % (init_s, len(uniq), res['total_s']))
    bad = [r for r in uniq if r['error']]
    slow = sorted([r for r in uniq if r['init_ms']], key=lambda x: -x['init_ms'])[:8]
    print('失败 %d；最慢初始化：' % len(bad))
    for r in slow:
        print('  %5dms  %s [%s]' % (r['init_ms'], r['path'], r['type']))
    for r in bad:
        print('  FAIL %s :: %s' % (r['path'], r['error']))
    if clicked:
        print('--- 主动作点击 ---')
        for c in clicked:
            flag = 'FAIL' if c['error'] else 'ok'
            print('  %-4s %-34s %-10s %5dms %s' % (flag, c['path'][:34], (c['button'] or '-')[:10],
                                                  c['ms'], (c['status'] or '')[:50]))
    print('结果 ->', out)
    win.close()


if __name__ == '__main__':
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
