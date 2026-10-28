# -*- coding: utf-8 -*-
"""AutoQuant GUI 冒烟测试（offscreen 无头，不弹窗、不联网动作）

作用：不打包 exe 的前提下，验证「每个 Tab 能不能正常构造 + 里面有多少控件」，
      快速发现改完代码后某页面点开就崩的问题。

不做：默认不点任何按钮（避免触发真实选股/下单/推送）。
      exe 整体启动存活验证见 verify_exe.py。

用法：
  python ui_smoke.py                    # 逐 Tab 构造（默认，秒级）
  python ui_smoke.py --buttons          # 顺便列出每个 Tab 的按钮文本
  python ui_smoke.py --only ETF,复盘     # 只测名字含关键字的 Tab
  python ui_smoke.py --main             # 额外构造 MainWindow 并逐页切换（重，含全部 Tab）
  python ui_smoke.py --json out.json    # 结果落 JSON
  python ui_smoke.py --click "刷新"      # 只点击按钮文本匹配的按钮（显式指定才执行）

退出码：全部通过=0，有失败=1。
"""
import argparse
import json
import os
import sys
import traceback

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# (显示名, 模块, 类名, 构造参数)
TABS = [
    ("🤖 Agent", "autoquant.gui.agent_tab", "AgentTab", {}),
    ("🤖 自动交易", "autoquant.gui.auto_trade_tab", "AutoTradeTab", {}),
    ("🛡 守护中心", "autoquant.gui.daemon_center_tab", "DaemonCenterTab", {}),
    ("🛡 守护(发布)", "autoquant.gui.daemon_tab", "DaemonTab", {}),
    ("🎯 抄底", "autoquant.gui.dip_tab", "DipTab", {}),
    ("💰 高股息", "autoquant.gui.dividend_tab", "DividendTab", {}),
    ("🧲 ETF", "autoquant.gui.etf_tab", "EtfTab", {}),
    ("💼 合并持仓", "autoquant.gui.holdings_merged_tab", "HoldingsMergedTab", {}),
    ("🔥 板块热度", "autoquant.gui.market_hot_tab", "MarketHotTab", {}),
    ("💬 消息消费", "autoquant.gui.msg_consumer_tab", "MsgConsumerTab", {}),
    ("📰 热点新闻", "autoquant.gui.news_tab", "NewsTab", {}),
    ("📒 经验笔记", "autoquant.gui.notes_tab", "NotesTab", {}),
    ("⚡ 四周期刷新", "autoquant.gui.refresh_tab", "RefreshTab", {}),
    ("📝 复盘", "autoquant.gui.review_tab", "ReviewTab", {}),
    ("⚙️ 设置", "autoquant.gui.settings_tab", "SettingsTab", {}),
    ("📊 统计与信号", "autoquant.gui.stats_tab", "StatsTab", {}),
    ("📊 股票", "autoquant.gui.stock_tab", "StockTab", {}),
    ("🔧 做T/解套工作台", "autoquant.gui.trade_tab", "TradeWorkbenchTab", {}),
    ("⭐ 自选/AI精选", "autoquant.gui.watchlist_tab", "WatchlistTab", {}),
    ("🏠 我的工作台", "autoquant.gui.workbench_home_tab", "WorkbenchHomeTab", {}),
    ("🧰 工作台回测", "autoquant.gui.workbench_tab", "WorkbenchBacktestTab", {}),
]


def _counts(widget):
    """统计 widget 内按钮 / 输入框 / 表格数量。"""
    from PyQt5.QtWidgets import (
        QAbstractButton, QComboBox, QLineEdit, QTableWidget, QTabWidget,
    )
    btns = [b for b in widget.findChildren(QAbstractButton) if b.text().strip()]
    return {
        "buttons": len(btns),
        "button_texts": [b.text().strip() for b in btns],
        "inputs": len(widget.findChildren(QLineEdit)) + len(widget.findChildren(QComboBox)),
        "tables": len(widget.findChildren(QTableWidget)),
        "sub_tabs": len(widget.findChildren(QTabWidget)),
    }


def _click(app, widget, keyword):
    """点击按钮文本含 keyword 的按钮，返回点击明细。"""
    from PyQt5.QtWidgets import QAbstractButton
    hits = []
    for b in widget.findChildren(QAbstractButton):
        txt = b.text().strip()
        if not txt or keyword not in txt:
            continue
        try:
            b.click()
            app.processEvents()
            hits.append({"button": txt, "ok": True})
        except Exception as e:
            hits.append({"button": txt, "ok": False, "error": "%s: %s" % (type(e).__name__, e)})
    return hits


def run_tabs(app, only=None, with_buttons=False, click_kw=None):
    results = []
    for name, mod, cls, kwargs in TABS:
        if only and not any(k.lower() in name.lower() for k in only):
            continue
        item = {"tab": name, "module": mod, "class": cls, "ok": False}
        try:
            m = __import__(mod, fromlist=[cls])
            Klass = getattr(m, cls)
            w = Klass(**kwargs)
            app.processEvents()
            info = _counts(w)
            item.update({"ok": True, "widgets": info["buttons"] + info["inputs"]})
            item.update({k: info[k] for k in ("buttons", "inputs", "tables", "sub_tabs")})
            if with_buttons:
                item["button_texts"] = info["button_texts"]
            if click_kw:
                item["clicks"] = _click(app, w, click_kw)
            w.deleteLater()
        except Exception as e:
            item["error"] = "%s: %s" % (type(e).__name__, e)
            item["traceback"] = traceback.format_exc(limit=6)
        results.append(item)
        flag = "✓" if item["ok"] else "✗"
        if item["ok"]:
            print("  %s %-18s 按钮%2d 输入%2d 表格%2d 子页%d" % (
                flag, name, item["buttons"], item["inputs"], item["tables"], item["sub_tabs"]))
            if with_buttons and item.get("button_texts"):
                print("        " + " / ".join(item["button_texts"]))
            if click_kw:
                for c in item.get("clicks", []):
                    print("        · 点「%s」→ %s" % (
                        c["button"], "OK" if c["ok"] else c.get("error")))
        else:
            print("  %s %-18s %s" % (flag, name, item["error"]))
            for line in (item.get("traceback") or "").strip().splitlines()[-4:]:
                print("        " + line.strip())
    return results


def _main_tab_widget(win):
    """取「最外层」的 QTabWidget（主容器）。

    注意不能简单取页数最多的：工作台页内部的子 TabWidget 页数更多，会被误判。
    口径 = 祖先链里没有别的 QTabWidget，再在其中取页数最多的。
    """
    from PyQt5.QtWidgets import QTabWidget
    best, best_n = None, -1
    for t in win.findChildren(QTabWidget):
        p, nested = t.parent(), False
        while p is not None:
            if isinstance(p, QTabWidget):
                nested = True
                break
            p = p.parent()
        if nested or t.count() < 2:
            continue
        if t.count() > best_n:
            best, best_n = t, t.count()
    return best


def run_main(app, wait_s=90.0):
    """构造 MainWindow 并逐页切换（最接近真实 exe 的路径）。

    MainWindow 的界面是 QTimer.singleShot(50) 延迟建的（_build_ui_phase2），
    所以必须跑事件循环等它建完，不能只 processEvents 一次。
    """
    import time
    item = {"tab": "MainWindow", "module": "autoquant.gui.app", "class": "MainWindow", "ok": False}
    try:
        from autoquant.gui.app import MainWindow
        win = MainWindow()
        t0 = time.time()
        tabs = None
        while time.time() - t0 < wait_s:
            app.processEvents()
            tabs = _main_tab_widget(win)
            if tabs is not None and tabs.count() >= 3:
                break
            time.sleep(0.05)
        build_s = time.time() - t0
        names = []
        if tabs is not None:
            for i in range(tabs.count()):
                names.append(tabs.tabText(i))
                tabs.setCurrentIndex(i)
                app.processEvents()
        item.update({"ok": True, "sub_tabs": len(names), "tabs": names,
                     "build_seconds": round(build_s, 2)})
        print("  ✓ MainWindow 构造成功（%.1fs），切换 %d 个页面" % (build_s, len(names)))
        print("      " + " | ".join(names))
        win.close()
        win.deleteLater()
        app.processEvents()
    except Exception as e:
        item["error"] = "%s: %s" % (type(e).__name__, e)
        item["traceback"] = traceback.format_exc(limit=8)
        print("  ✗ MainWindow 失败: %s" % item["error"])
        for line in item["traceback"].strip().splitlines()[-6:]:
            print("      " + line.strip())
    return item


def main():
    ap = argparse.ArgumentParser(description="AutoQuant GUI 冒烟测试（offscreen）")
    ap.add_argument("--only", help="只测名字含关键字的 Tab，逗号分隔")
    ap.add_argument("--buttons", action="store_true", help="列出每个 Tab 的按钮文本")
    ap.add_argument("--main", action="store_true", help="额外构造 MainWindow 并逐页切换")
    ap.add_argument("--json", help="结果写入 JSON 文件")
    ap.add_argument("--click", help="点击按钮文本含该关键字的按钮（默认不点）")
    args = ap.parse_args()

    from PyQt5.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv[:1])

    only = [s.strip() for s in args.only.split(",") if s.strip()] if args.only else None
    print("=" * 70)
    print("AutoQuant GUI 冒烟（offscreen，不弹窗）")
    print("=" * 70)

    results = run_tabs(app, only=only, with_buttons=args.buttons, click_kw=args.click)

    main_item = None
    if args.main:
        print("\n── MainWindow 全页切换（重） ──")
        main_item = run_main(app)

    ok_n = sum(1 for r in results if r["ok"])
    bad = [r for r in results if not r["ok"]]
    if main_item is not None and not main_item["ok"]:
        bad.append(main_item)
    print("\n" + "=" * 70)
    print("结果: %d/%d 个 Tab 通过%s" % (
        ok_n, len(results), "" if main_item is None else
        ("，MainWindow %s" % ("OK" if main_item["ok"] else "失败"))))
    for r in bad:
        print("  ✗ %s — %s" % (r["tab"], r.get("error", "")))
    print("=" * 70)

    if args.json:
        payload = {"tabs": results, "main_window": main_item}
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        print("已写 %s" % args.json)

    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
