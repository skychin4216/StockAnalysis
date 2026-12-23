# -*- coding: utf-8 -*-
"""exe 全 UI 冒烟（2026-12-17 APK UI 同步后）。

验证两件事：
  1) 导航结构与 APK 对齐（工作台5 / 股池5 / 雷达5 / 持仓4 / 我的）；
  2) 核心页面真实构造 + 加载 + 关键只读动作不抛异常：
     策略信号统计（统计与信号 6 子页 + 信号效率重算）、行情、工作台、股池、
     雷达五路、扫描（含指标）、持仓四页、自动交易（交易与运维 / QMT监控 / 实盘监控）、
     远程、命令表、我的。

用法：python smalltools/tools/exe_smoke_full.py
输出：output/exe_smoke_report.json
"""
import json
import os
import sys
import time
import traceback

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("AQ_NO_AUTO_REFRESH", "1")
os.environ.setdefault("AQ_DRY", "1")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _p in (os.path.join(ROOT, "smalltools"), ROOT,
           os.path.join(ROOT, "AutoQuant"),
           os.path.join(ROOT, "app", "src", "main", "assets", "usecases")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from PyQt5.QtCore import QEventLoop, QProcess, QThread, QTimer, Qt   # noqa: E402
from PyQt5.QtWidgets import (                                        # noqa: E402
    QApplication, QCheckBox, QLabel, QMessageBox, QPushButton, QTabWidget,
    QTableWidget, QWidget,
)

QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.Ok)
QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.Ok)
QMessageBox.critical = staticmethod(lambda *a, **k: QMessageBox.Ok)

APP = QApplication([])
RESULTS = []


def pump(ms=50):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec_()


def wait_until(pred, timeout_ms, step_ms=100):
    t0 = time.time()
    while (time.time() - t0) * 1000 < timeout_ms:
        try:
            if pred():
                return True
        except Exception:  # noqa: BLE001
            pass
        pump(step_ms)
    return False


def resolve(w, pump_ms=20):
    """强制实体化 LazyTab；返回真实 widget。"""
    if w is None:
        raise AssertionError("widget is None")
    if hasattr(w, "_ensure_real"):
        real = w._ensure_real()
        pump(pump_ms)
        if isinstance(real, QLabel) and str(real.text()).startswith("加载失败"):
            raise AssertionError(str(real.text()))
        return real
    return w


def tabs_of(tw):
    return [tw.tabText(i) for i in range(tw.count())]


def tab_idx(tw, title):
    for i in range(tw.count()):
        if tw.tabText(i) == title:
            return i
    return -1


def find_qtabs(w):
    """在 widget 内找第一个 QTabWidget（含自身）。"""
    if isinstance(w, QTabWidget):
        return w
    if isinstance(w, QWidget):
        tw = w.findChild(QTabWidget)
        return tw
    return None


class Smoke:
    def __init__(self, win):
        self.win = win
        self.root = win.right_panel

    def goto(self, path, pump_ms=80):
        cur = self.root
        for depth, title in enumerate(path):
            idx = tab_idx(cur, title)
            if idx < 0:
                raise AssertionError("找不到 Tab「%s」；当前=%s" % (title, tabs_of(cur)))
            cur.setCurrentIndex(idx)
            pump(pump_ms)
            child = cur.widget(idx)
            if depth < len(path) - 1:
                child = resolve(child) if hasattr(child, "_ensure_real") else child
                if not isinstance(child, QTabWidget):
                    child = find_qtabs(child)
                if child is None:
                    raise AssertionError("「%s」不是可下钻的 Tab 容器: %s" % (title, type(child)))
                cur = child
        return cur.widget(idx)

    def leaf(self, path, pump_ms=120):
        w = self.goto(path, pump_ms=pump_ms)
        return resolve(w)


def check(name, fn):
    t0 = time.time()
    ok, detail = True, ""
    try:
        detail = fn() or ""
    except Exception as e:  # noqa: BLE001
        ok = False
        detail = "%s: %s\n%s" % (type(e).__name__, str(e)[:260],
                                 traceback.format_exc(limit=3))
    ms = int((time.time() - t0) * 1000)
    RESULTS.append({"name": name, "ok": bool(ok), "ms": ms,
                    "detail": str(detail)[:800]})
    print("  %s %-34s %6dms  %s" % ("✓" if ok else "✗", name, ms,
                                     str(detail).replace("\n", " / ")[:120]))


def main():
    from ui.gui.app import MainWindow
    t0 = time.time()
    win = MainWindow()
    win.resize(1600, 1000)
    win.show()
    pump(2200)
    init_ms = int((time.time() - t0) * 1000)
    print("MainWindow 就绪 %dms | 一级页=%s" % (init_ms, tabs_of(win.right_panel)))
    sm = Smoke(win)
    pages = {}

    # ── 1. 导航结构 ────────────────────────────────────────────────
    def t_structure():
        rp = win.right_panel
        assert tabs_of(rp) == ["工作台", "股池", "持仓", "远程", "自动交易", "命令表", "我的"], tabs_of(rp)
        def child(title):
            w = resolve(rp.widget(tab_idx(rp, title))) if hasattr(rp.widget(tab_idx(rp, title)), "_ensure_real") else rp.widget(tab_idx(rp, title))
            return w
        wb = child("工作台")
        assert tabs_of(wb) == ["选股", "统计", "行情", "AI", "策略库"], tabs_of(wb)
        gp = child("股池")
        assert tabs_of(gp) == ["备选池", "雷达", "扫描", "龙头", "板块"], tabs_of(gp)
        radar = gp.widget(tab_idx(gp, "雷达"))
        assert isinstance(radar, QTabWidget), type(radar)
        assert tabs_of(radar) == ["雷达top10", "抄底", "ETF", "高息", "因子"], tabs_of(radar)
        hd = child("持仓")
        assert tabs_of(hd) == ["账户", "做T", "波段", "解套", "通知", "做T巡诊"], tabs_of(hd)
        my = child("我的")
        assert tabs_of(my) == ["设置", "竞价龙头巡诊", "股池埋伏巡诊", "Pipeline", "热点新闻"], tabs_of(my)
        rm = child("远程")
        assert tabs_of(rm) == ["消息消费", "守护"], tabs_of(rm)
        at = child("自动交易")
        assert tabs_of(at) == ["交易与运维", "实盘监控", "QMT"], tabs_of(at)
        return "一级7 / 工作台5 / 股池5 / 雷达5 / 持仓6 / 我的5"
    check("01 导航结构对齐APK", t_structure)

    # ── 2. 工作台：选股（2026-12-18 单页：刷新/停止/清空日志 + 结果保留 + 巡诊）──
    def t_select():
        w = sm.leaf(["工作台", "选股"], pump_ms=150)
        assert isinstance(w, QWidget) and hasattr(w, "run_btn"), type(w)
        assert hasattr(w, "stop_btn") and hasattr(w, "clear_btn")
        assert w.stop_btn.text() and w.clear_btn.text()
        # 巡诊记录（后台线程算） + 历史结果/持久化日志
        okp = wait_until(lambda: w.patrol_table.rowCount() > 0 or "笔" in w.patrol_status.text(),
                         10000, 150)
        pump(150)
        assert okp, "巡诊记录未出: " + w.patrol_status.text()
        w.clear_btn.click(); pump(80)
        assert w.log.toPlainText() == "", "清空日志无效"
        return "单页就绪(刷新/停止/清空日志) | 巡诊%d笔[%s] | 选股结果%d行" % (
            w.patrol_table.rowCount(), w.patrol_status.text()[:28], w.table.rowCount())
    check("02 工作台·选股(单页+巡诊)", t_select)

    # ── 3. 策略信号统计（统计与信号 6 子页）──────────────────────────
    def t_stats():
        stats = sm.leaf(["工作台", "统计", "统计与信号"], pump_ms=150)
        pages["stats"] = stats
        inner = stats.inner
        names = tabs_of(inner)
        assert names == ["正确率基线", "低位大阳线", "中线选股回测", "策略信号效率", "QMT持仓统计", "统计档案"], names
        out = []
        for i, nm in enumerate(names):
            inner.setCurrentIndex(i)
            pump(120)
        # 正确率基线（2026-12-18 重做：KPI 卡 + 5 页签）
        inner.setCurrentIndex(0); pump(120)
        stats.bt_reload.click(); pump(150)
        assert stats.bt_status.text() and "共" in stats.bt_status.text() or "未找到" in stats.bt_status.text(), stats.bt_status.text()
        assert stats.bt_tabs.count() == 5, stats.bt_tabs.count()
        assert stats.bt_summary.rowCount() >= 1 or "未找到" in stats.bt_status.text(), "按周期表为空"
        out.append("基线:%d列%d行/日快照%d" % (
            stats.bt_summary.columnCount(), stats.bt_summary.rowCount(), stats.bt_day.count()))
        # 低位大阳线
        stats.scan_reload.click(); pump(100)
        out.append("低位:" + stats.scan_table.rowCount().__str__())
        # 中线回测
        stats.mid_reload.click(); pump(100)
        out.append("中线:" + stats.mid_table.rowCount().__str__())
        # 策略信号效率：重载 + 重算（真实推送票）
        inner.setCurrentIndex(3); pump(100)
        stats.se_reload.click(); pump(120)
        assert stats.se_table.rowCount() > 0, "策略信号效率表为空: " + stats.se_status.text()
        before = stats.se_status.text()
        stats.se_run.click()
        ok = wait_until(
            lambda: stats.se_proc is not None
            and stats.se_proc.state() == QProcess.NotRunning,
            60000, 200)
        pump(400)
        assert ok, "策略信号效率重算超时: " + stats.se_status.text()
        stats.se_reload.click(); pump(100)
        after = stats.se_status.text()
        assert stats.se_table.rowCount() > 0, "重算后表为空: " + after
        out.append("信号效率:" + after[:46])
        # QMT持仓统计
        inner.setCurrentIndex(4); pump(100)
        stats.qm_reload.click(); pump(100)
        out.append("QMT持仓:" + stats.qm_table.rowCount().__str__())
        # 统计档案：逐个切换落盘 json
        inner.setCurrentIndex(5); pump(100)
        n_ar = stats.ar_file.count()
        hit = 0
        for k in range(n_ar):
            stats.ar_file.setCurrentIndex(k); pump(60)
            if stats.ar_table.rowCount() > 0:
                hit += 1
        stats.ar_file.setCurrentIndex(0); pump(60)
        out.append("档案:%d/%d有数据" % (hit, n_ar))
        return " | ".join(out)
    check("03 策略信号统计(统计与信号6子页)", t_stats)

    def t_review_bt():
        rv = sm.leaf(["工作台", "统计", "复盘"])
        assert isinstance(rv, QWidget)
        wb = sm.leaf(["工作台", "统计", "工作台回测"])
        assert isinstance(wb, QWidget)
        bt = sm.leaf(["工作台", "策略库", "回测"])
        tw = find_qtabs(bt)
        assert tw is not None and tw.count() == 2, tabs_of(tw) if tw else "none"
        return "复盘/策略库回测(2子页)/工作台回测 就绪"
    check("04 复盘+策略库回测+工作台回测", t_review_bt)

    # ── 5. 工作台：行情 / AI / 策略库 / 经验笔记 ────────────────────
    def t_market():
        m = sm.leaf(["工作台", "行情"])
        pages["market"] = m
        ok = wait_until(lambda: len(m._indices) > 0, 14000, 150)
        pump(200)
        assert ok and len(m._indices) > 0, "指数为空: %s" % m.status.text()
        assert "成交" in m.turnover.text(), m.turnover.text()
        news_n = m.news_box.count()
        assert news_n >= 1, "要闻为空"
        return "%s | %s | 指数%d | 要闻%d" % (
            m.status.text(), m.turnover.text(), len(m._indices), news_n)
    check("05 工作台·行情", t_market)

    def t_ai_strategy():
        ai = sm.leaf(["工作台", "AI"])
        assert isinstance(ai, QWidget)
        se = sm.leaf(["工作台", "策略库"])
        assert tabs_of(se) == ["策略", "回测", "经验笔记"], tabs_of(se)
        st = sm.leaf(["工作台", "策略库", "策略"])
        n_it = len(getattr(st, "_items", []) or [])
        tree = getattr(st, "tree", None)
        n_tree = tree.topLevelItemCount() if tree is not None else 0
        assert n_it > 0 or n_tree > 0, "策略列表为空"
        bt = sm.leaf(["工作台", "策略库", "回测"])
        tw = find_qtabs(bt)
        assert tw is not None and tw.count() == 2, tabs_of(tw) if tw else "none"
        nt = sm.leaf(["工作台", "策略库", "经验笔记"])
        assert nt.combo.count() > 0, "经验笔记为空"
        assert nt.view.toPlainText().strip(), "经验笔记正文为空"
        return "AI=%s | 策略=%d条 | 回测=%d页 | 笔记=%d条" % (
            type(ai).__name__, max(n_it, n_tree), tw.count(), nt.combo.count())
    check("06 工作台·AI+策略库(策略/回测/经验笔记)", t_ai_strategy)

    # ── 7. 股池：备选池 / 雷达五路 / 扫描(指标) / 龙头 / 板块 ──────
    def t_watch_radar():
        wl = sm.leaf(["股池", "备选池"])
        pump(1900)   # 延迟刷新（可见页 1.5s 后）
        assert wl.table.rowCount() > 0, "备选池为空: " + wl.status.text()
        assert isinstance(wl, QWidget)
        tables = wl.findChildren(QTableWidget)
        rows = sum(t.rowCount() for t in tables)
        # 雷达 TOP10
        a = sm.leaf(["股池", "雷达", "雷达top10"])
        pump(1200)
        status = a.status.text()
        assert isinstance(a, QWidget) and "生成时间" in status or "暂无" in status, status
        # 五路子页构造（不等待慢刷新定时器）
        seq = ["抄底", "ETF", "高息", "因子"]
        built = []
        for nm in seq:
            w = sm.leaf(["股池", "雷达", nm], pump_ms=120)
            built.append("%s=%s" % (nm, type(w).__name__))
            pump(150)
        return "备选池表%d行 | 雷达:%s | %s" % (rows, status[:28], " ".join(built))
    check("07 股池·备选池+雷达五路", t_watch_radar)

    def t_scan():
        st = sm.leaf(["股池", "扫描"])
        tw = find_qtabs(st)
        assert tw is not None, "StockTab 无子 Tab"
        names = tabs_of(tw)
        assert "指标" in names, names
        idx = names.index("指标")
        tw.setCurrentIndex(idx)
        pump(150)
        ind = resolve(tw.widget(idx))
        ok = wait_until(
            lambda: ("综合" in ind.header.text() or "未找到" in ind.header.text()
                     or "不足" in ind.header.text() or "失败" in ind.header.text()),
            14000, 150)
        pump(200)
        hd = ind.header.text()
        assert ok and "综合" in hd, hd
        return "扫描子页=%s | 指标=%s" % (len(names), hd)
    check("08 股池·扫描(含指标)", t_scan)

    def t_leader_board():
        out = []
        for nm in ("龙头", "板块"):
            w = sm.leaf(["股池", nm], pump_ms=150)
            pump(1000)
            st = getattr(w, "status", None)
            out.append("%s:%s" % (nm, (st.text() if st is not None else "?")[:30]))
        return " | ".join(out)
    check("09 股池·龙头+板块", t_leader_board)

    # ── 10. 持仓四页 ──────────────────────────────────────────────
    def t_holdings():
        w = sm.leaf(["持仓"], pump_ms=200)
        assert isinstance(w, QTabWidget) and tabs_of(w) == ["账户", "做T", "波段", "解套", "通知", "做T巡诊"], tabs_of(w)
        pages["holdings"] = w
        # 账户
        w.setCurrentIndex(0); pump(900)
        ov = w.overview
        ok = wait_until(lambda: not getattr(ov, "_loading", False), 14000, 150)
        pump(200)
        btns = [b.text() for b in ov.findChildren(QPushButton)]
        assert any("买卖评估" in t for t in btns) and any("账户管理" in t for t in btns), btns
        # 2026-12-19：持仓管理逐票选择 做T/解套（操作方式），解套页不再有「不割肉方案」按钮
        assert any("操作方式" in t for t in btns) and not any("不割肉" in t for t in btns), btns
        assert not any(any(e in t for e in ("🔒", "✏", "📄", "💰")) for t in btns), btns
        acc_detail = "%s | 行%d" % (ov.lbl.text()[:38], ov.table.rowCount())
        # 做T / 波段 / 解套（懒加载）
        # 2026-12-20：_loaded 在 refresh() 入口就置 True，不能当"数据就绪"；
        # 必须等后台 _TradeRefreshThread 返回（_loading=False），否则首开会误报 0 行。
        w.setCurrentIndex(1); pump(150)
        wait_until(lambda: w.tt_tab._loaded and not getattr(w.tt_tab, "_loading", False), 15000, 150)
        pump(200)
        tt_rows = max(len(w.tt_tab.rows_tt), w.tt_tab.table_tt.rowCount())
        w.setCurrentIndex(2); pump(150)
        wait_until(lambda: w.swing_tab._loaded and not getattr(w.swing_tab, "_loading", False), 15000, 150)
        pump(200)
        sw_rows = max(len(w.swing_tab.rows_swing), w.swing_tab.table_swing.rowCount())
        w.setCurrentIndex(3); pump(150)
        wait_until(lambda: w.un_tab._loaded and not getattr(w.un_tab, "_loading", False), 15000, 150)
        pump(200)
        un_rows = max(len(w.un_tab.rows_un), w.un_tab.table_un.rowCount())
        # 做T巡诊（四大指数 + 逐票T盈亏 + 走势）
        w.setCurrentIndex(5); pump(500)
        tp = resolve(w.widget(5))
        assert hasattr(tp, "summary") and hasattr(tp, "trend"), type(tp)
        patrol_ok = wait_until(lambda: tp.summary.rowCount() > 0, 12000, 150)
        assert patrol_ok, "做T巡诊无票: " + tp.status.text()
        t_rows = tp.summary.rowCount()
        # 通知
        w.setCurrentIndex(4); pump(350)
        nt = w.notify_tab
        assert "共" in nt.status.text(), nt.status.text()
        # 账户工具条弹窗：账户管理 / 买卖评估（APK 已删独立 Tab → 对话框）
        w._show_manage_dialog(); pump(120)
        assert w._manage_dlg is not None, "账户管理对话框未创建"
        w._manage_dlg.close(); pump(60)
        w._show_eval_dialog(); pump(160)
        assert w._eval_dlg is not None, "买卖评估对话框未创建"
        w._eval_dlg.close(); pump(60)
        return "账户[%s] | 做T行%d | 波段行%d | 解套行%d | 巡诊%d只 | 通知[%s] | 管理/评估弹窗OK" % (
            acc_detail, tt_rows, sw_rows, un_rows, t_rows, nt.status.text())
    check("10 持仓·账户/做T/波段/解套/通知", t_holdings)

    # ── 11. 自动交易：交易与运维 ──────────────────────────────────
    def t_trade_ops():
        t = sm.leaf(["自动交易", "交易与运维"], pump_ms=150)
        pages["trade_ops"] = t
        mt = t.main_tabs
        names = tabs_of(mt)
        assert names == ["操作台", "📖 README", "模拟盘任务管理"], names
        # 多步骤结果：jobs 场景只勾本地步骤（0/1/3）→ 应分别出 3 张结果卡
        t.select_scene("jobs"); pump(150)
        st_jobs = t.cur_scene["steps"]
        for i, s in enumerate(st_jobs):
            s["_chk"].setChecked(i in (0, 1, 3))
        t._run_checked()
        ok_cards = wait_until(lambda: t.runner.batch_done >= 3 and t.runner.proc is None,
                              8000, 120)
        pump(200)
        assert ok_cards and len(t.runner.cards) == 3, (len(t.runner.cards), t.runner.status.text())
        card_sts = [c["status"].text() for c in t.runner.cards]
        card_txts = [c["conclusion"].toPlainText() for c in t.runner.cards]
        assert all(st for st in card_sts) and all(x.strip() for x in card_txts), card_sts
        assert "任务" in card_txts[0], card_txts[0][:80]
        assert "auto_jobs_log" in card_txts[1], card_txts[1][:80]
        assert "模拟盘任务管理" in card_txts[2], card_txts[2][:80]
        # 回到日常巡检：复选框 / 复制
        t.select_scene("daily"); pump(150)
        chks = [c for c in t.findChildren(QCheckBox) if c.isVisible()]
        assert len(chks) >= 4, "步骤复选框 %d" % len(chks)
        t._toggle_all(False); pump(60)
        n0 = len(t._checked_steps())
        t._toggle_all(True); pump(60)
        n1 = len(t._checked_steps())
        assert n0 == 0 and n1 > 0, (n0, n1)
        t._copy_checked(); pump(80)
        cp = t.runner.status.text()
        # 完整任务管理
        mt.setCurrentIndex(2); pump(200)
        jobs = resolve(mt.widget(2))
        assert isinstance(jobs, QWidget)
        mt.setCurrentIndex(0); pump(100)
        return "Tab=%s | 多卡%d[%s] | 复选框%d(%d/%d) | 复制[%s] | 任务页=%s" % (
            len(names), len(card_sts), "/".join(card_sts), len(chks), n0, n1,
            cp[:20], type(jobs).__name__)
    check("11 自动交易·交易与运维(多卡结果)", t_trade_ops)

    def t_qmt():
        q = sm.leaf(["自动交易", "QMT"], pump_ms=150)
        pages["qmt"] = q
        # 2026-12-18：切页先渲染磁盘缓存（立刻有内容），后台 15s 自动刷新
        assert q.auto_chk.isChecked(), "自动刷新默认未开"
        assert q._timer.isActive(), "后台刷新定时器未启动"
        # 等真正后台刷新完成（缓存展示不算）；逐票表由本轮统计生成
        okc = wait_until(lambda: getattr(q, "_last_refresh_ts", 0) > 0
                         and q.ev_code_tbl.rowCount() > 0, 25000, 200)
        pump(300)
        segs = getattr(q, "seg_btns", [])
        assert len(segs) == 8, "segments=%d" % len(segs)  # 2026-12-19 +可转债T+0
        for b in segs:
            b.click(); pump(70)
        assert q.stack.count() == 8, q.stack.count()
        counts = [q.pos_tbl.rowCount(), q.ord_tbl.rowCount(), q.fill_tbl.rowCount(),
                  q.receipt_tbl.rowCount(), q.patrol_tbl.rowCount()]
        assert okc and getattr(q, "_refreshed_at", "—") != "—", "QMT 刷新未完成（状态=%s）" % q.status.text()
        assert q.ev_tbl.rowCount() >= 1, "策略效果表为空"
        assert q.ev_code_tbl.rowCount() >= 1, "逐票策略效果表为空"
        assert q.patrol_tbl.columnCount() == 19, q.patrol_tbl.columnCount()
        _phdr = [q.patrol_tbl.horizontalHeaderItem(i).text() for i in range(q.patrol_tbl.columnCount())]
        assert "D+0最高%" in _phdr and "D+0收盘%" in _phdr and "D+5最高%" in _phdr, _phdr
        assert "策略信号" in q.ev_summary.text(), q.ev_summary.text()
        return "刷新=%s | 8分段(含策略效果%d行[%s]) | CB:%s | 行数=%s" % (
            q._refreshed_at, q.ev_tbl.rowCount(), q.seg_btns[6].text(),
            q.seg_btns[7].text(), counts)
    check("12 自动交易·QMT(8分段+策略效果+可转债T+0)", t_qmt)

    def t_live():
        w = sm.leaf(["自动交易", "实盘监控"], pump_ms=150)
        st = getattr(w, "status", None)
        txt = st.text() if st is not None else ""
        assert "未安装 vnpy" in txt or txt, "实盘监控状态为空"
        return "LiveTab: " + txt[:50]
    check("13 自动交易·实盘监控", t_live)

    # ── 14. 远程 / 命令表 / 我的 ──────────────────────────────────
    def t_remote_cmd():
        mc = sm.leaf(["远程", "消息消费"], pump_ms=120)
        assert hasattr(mc, "status_label"), "消息消费无状态"
        dc = sm.leaf(["远程", "守护"], pump_ms=120)
        ok = wait_until(lambda: dc.table.rowCount() > 0, 5000, 150)
        pump(150)
        tl = sm.leaf(["命令表"], pump_ms=150)
        ok2 = wait_until(lambda: len(tl.entries) > 0 and tl.tree.topLevelItemCount() > 0,
                         6000, 150)
        pump(150)
        assert ok2 and len(tl.entries) >= 40, "命令中心为空: %d" % len(tl.entries)

        def pick(name):
            for i in range(tl.tree.topLevelItemCount()):
                g = tl.tree.topLevelItem(i)
                for j in range(g.childCount()):
                    c = g.child(j)
                    e = c.data(0, Qt.UserRole)
                    if e and e.get("name") == name:
                        tl.tree.setCurrentItem(c)
                        pump(90)
                        return e
            return None
        e1 = pick("守护总控 daemon_ctl")
        assert e1 and "daemon_ctl.py" in tl.preview_label.text(), tl.preview_label.text()
        assert tl.func_combo.count() == 12, tl.func_combo.count()
        tl.copy_cur(); pump(50)
        assert "已复制" in tl.status.text(), tl.status.text()
        assert pick("守护状态") is None, "通用「守护状态」未去重"
        e2 = pick("查设备")
        assert e2 and "adb" in tl.preview_label.text().lower(), tl.preview_label.text()
        tl.filter_edit.setText("qmt"); pump(100)
        assert tl.tree.topLevelItemCount() > 0
        tl.filter_edit.setText(""); pump(100)
        tl.selfcheck(); pump(80)
        assert "环境自检" in tl.log.toPlainText()
        tl.free_edit.setText("python smalltools/daemon/daemon_ctl.py list")
        tl._exec_free()
        okc = wait_until(lambda: not tl._busy, 12000, 150)
        pump(180)
        assert okc and "完成" in tl.status.text(), tl.status.text()
        assert "bridge" in tl.log.toPlainText(), tl.log.toPlainText()[-120:]
        return "消息[%s] | 守护%d行[%s] | 命令中心%d条(功能+通用去重) | 自定义执行OK" % (
            mc.status_label.text()[:20], dc.table.rowCount(),
            dc.status_label.text()[:24], len(tl.entries))
    check("14 远程(消息/守护)+命令中心", t_remote_cmd)

    def t_mine():
        out = []
        st = sm.leaf(["我的", "设置"], pump_ms=120)
        assert hasattr(st, "lbl_provider")
        out.append("设置=" + st.lbl_provider.text()[:24])
        au = sm.leaf(["我的", "竞价龙头巡诊"], pump_ms=120)
        ok1 = wait_until(lambda: au.meta.text() or au.sum.text() != "读取中…", 5000, 150)
        pump(150)
        out.append("竞价[%s]" % (au.meta.text() or au.sum.text())[:24])
        ap = sm.leaf(["我的", "股池埋伏巡诊"], pump_ms=120)
        ok2 = wait_until(lambda: ap.meta.text() or ap.sum.text() != "读取中…", 5000, 150)
        pump(150)
        out.append("埋伏[%s]" % (ap.meta.text() or ap.sum.text())[:24])
        pl = sm.leaf(["我的", "Pipeline"], pump_ms=120)
        lst = getattr(pl, "lst", None)
        n_pl = lst.count() if lst is not None else len(getattr(pl, "_files", []) or [])
        out.append("Pipeline=%d" % n_pl)
        nw = sm.leaf(["我的", "热点新闻"], pump_ms=120)
        n_news = nw.tabs.count()
        out.append("新闻子页=%d" % n_news)
        return " | ".join(out)
    check("15 我的(设置/巡诊/Pipeline/新闻)", t_mine)

    # ── 收尾：等后台线程结束，避免退出时 QThread 告警 ──────────────
    for obj in APP.allWidgets() + [win]:
        try:
            names = list(vars(obj).keys())
        except Exception:  # noqa: BLE001
            continue
        for nm in names:
            try:
                v = getattr(obj, nm)
            except Exception:  # noqa: BLE001
                continue
            if isinstance(v, QThread) and v.isRunning():
                try:
                    v.wait(20000)
                except Exception:  # noqa: BLE001
                    pass
    pump(200)

    bad = [r for r in RESULTS if not r["ok"]]
    summary = {
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "mainwindow_init_ms": init_ms,
        "total_s": round(time.time() - t0, 1),
        "passed": len(RESULTS) - len(bad),
        "failed": len(bad),
        "results": RESULTS,
    }
    out_dir = os.path.join(ROOT, "output")
    os.makedirs(out_dir, exist_ok=True)
    out_file = os.path.join(out_dir, "exe_smoke_report.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    print("\n=== 汇总：%d 通过 / %d 失败 / 总耗时 %.1fs ===" % (
        summary["passed"], summary["failed"], summary["total_s"]))
    if bad:
        for r in bad:
            print("  FAIL", r["name"], "::", r["detail"][:300])
    print("报告 ->", out_file)
    try:
        win.close()
    except Exception:  # noqa: BLE001
        pass
    return 0 if not bad else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(2)
