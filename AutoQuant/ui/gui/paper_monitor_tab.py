# -*- coding: utf-8 -*-
"""模拟盘交易监控（2026-12-22 新增，与 QMT 页同级，放在 QMT 右侧）。

对应关系：
  · QMT 页   = 实盘账户持仓 / 委托 / 成交 / 回执 / 巡诊（数据来自 QMT 桥接）
  · 模拟盘页 = paper 模拟账户总资产 / 可用资金 / 持仓 / 最近执行流水
               （数据来自 ui/auto_jobs.JobEngine("paper")，落 data/_paper_account.json）

纪律（2026-12-22 用户口径）：exe 页面不自动刷新；构造时只搭 UI，
必须点右上角「刷新」才读取模拟盘数据 / 计算。
"""
from __future__ import print_function
import os
import sys
import time

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from ui import auto_jobs as AJ
from util.code_name import resolve_name


def _fmt(v, nd=2):
    try:
        return ("%." + str(nd) + "f") % float(v)
    except (TypeError, ValueError):
        return "—"


class PaperMonitorTab(QWidget):
    """模拟盘账户监控（只读；手动刷新）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._engine = None
        self._last_auto_ts = 0.0
        self._init_ui()
        # 本地 paper 账户读取（非算法），进入即显示；右上角「🔄 刷新」可强制刷新。
        self.refresh()

    def showEvent(self, ev):
        super().showEvent(ev)
        if time.time() - self._last_auto_ts > 3:
            self._last_auto_ts = time.time()
            self.refresh()

    # ── UI ───────────────────────────────────────────────────────────
    def _init_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel("模拟盘交易监控")
        title.setStyleSheet("font-weight:bold; font-size:15px; color:#FFB74D;")
        head.addWidget(title)
        self.chip_mode = self._chip("通道 paper 模拟盘")
        self.chip_acct = self._chip("账户 —")
        self.chip_time = self._chip("最近刷新 —")
        for c in (self.chip_mode, self.chip_acct, self.chip_time):
            head.addWidget(c)
        head.addStretch(1)
        self.btn_refresh = QPushButton("🔄 刷新")
        self.btn_refresh.setStyleSheet(
            "QPushButton{background:#1565C0;color:#E6EDF3;border:1px solid #2E3B46;"
            "border-radius:6px;padding:4px 12px;font-size:15px;}"
            "QPushButton:hover{background:#1976D2;}")
        self.btn_refresh.clicked.connect(self.refresh)
        head.addWidget(self.btn_refresh)
        # 2026-12-24：模拟盘巡诊统一走 QMT 页「模拟账户」视角（三账户互斥切换）
        self.btn_patrol = QPushButton("📈 信号巡诊")
        self.btn_patrol.setToolTip("切到 QMT 页 → 模拟账户 → 巡诊（D+1~D+5 后续价格）")
        self.btn_patrol.setStyleSheet(
            "QPushButton{background:#123a4d;color:#4FC3F7;border:1px solid #4FC3F7;"
            "border-radius:6px;padding:4px 12px;font-size:15px;}"
            "QPushButton:hover{background:#1b526d;}")
        self.btn_patrol.clicked.connect(self._goto_sim_patrol)
        head.addWidget(self.btn_patrol)
        root.addLayout(head)

        kpis = QHBoxLayout()
        kpis.setSpacing(8)
        self.kpi_total, self.kpi_total_v, self.kpi_total_s = self._kpi("总资产")
        self.kpi_cash, self.kpi_cash_v, self.kpi_cash_s = self._kpi("可用现金")
        self.kpi_mv, self.kpi_mv_v, self.kpi_mv_s = self._kpi("持仓市值")
        self.kpi_pos, self.kpi_pos_v, self.kpi_pos_s = self._kpi("持仓只数")
        for w in (self.kpi_total, self.kpi_cash, self.kpi_mv, self.kpi_pos):
            kpis.addWidget(w, 1)
        root.addLayout(kpis)

        hint = QLabel("只记录策略发出的信号（不含手动买入、QMT实盘持仓与做T）；右上角「刷新」重新读取")
        hint.setStyleSheet("color:#78909C;font-size:15px;")
        root.addWidget(hint)

        cap1 = QLabel("模拟盘持仓（策略信号重建）")
        cap1.setStyleSheet("font-weight:bold;color:#FFB74D;font-size:15px;")
        root.addWidget(cap1)
        self.pos_table = self._make_table(
            ["代码", "名称", "持仓股数", "成本价", "成本市值", "备注"])
        root.addWidget(self.pos_table, 1)

        cap2 = QLabel("最近执行流水（策略信号）")
        cap2.setStyleSheet("font-weight:bold;color:#FFB74D;font-size:15px;")
        root.addWidget(cap2)
        self.log_table = self._make_table(
            ["时间", "任务", "代码", "名称", "动作", "价格", "数量", "结果", "说明"])
        root.addWidget(self.log_table, 1)

        self.status = QLabel("就绪 · 点击「刷新」加载")
        self.status.setStyleSheet("color:#8A8F98; font-size:15px;")
        root.addWidget(self.status)

    def _chip(self, text):
        w = QLabel(text)
        w.setStyleSheet(
            "color:#BFD8EA;background:#111923;border:1px solid #223040;"
            "border-radius:10px;padding:2px 9px;font-size:15px;font-family:Consolas;")
        return w

    def _kpi(self, title):
        f = QFrame()
        f.setObjectName("simKpiCard")
        f.setStyleSheet("QFrame#simKpiCard{background:#141A24;border:1px solid #232B36;"
                        "border-radius:8px;}")
        v = QVBoxLayout(f)
        v.setContentsMargins(10, 7, 10, 7)
        v.setSpacing(1)
        t = QLabel(title)
        t.setStyleSheet("color:#8A8F98;font-size:15px;")
        val = QLabel("—")
        val.setStyleSheet("color:#E6EDF3;font-size:18px;font-weight:bold;")
        sub = QLabel("")
        sub.setStyleSheet("color:#6E7683;font-size:15px;")
        v.addWidget(t)
        v.addWidget(val)
        v.addWidget(sub)
        return f, val, sub

    def _make_table(self, head):
        t = QTableWidget(0, len(head))
        t.setHorizontalHeaderLabels(head)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QTableWidget.NoEditTriggers)
        t.setSelectionBehavior(QTableWidget.SelectRows)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        t.horizontalHeader().setStretchLastSection(True)
        return t

    # ── 数据（仅用户点击刷新时执行）────────────────────────────────
    def _get_engine(self):
        if self._engine is None:
            self._engine = AJ.JobEngine("paper", dry_run=True)
        return self._engine

    def _shadow_data(self):
        """2026-12-23 修订：模拟盘**只记录策略发出的信号**（选股/条件单），
        不含手动买入、QMT 实盘持仓同步与做T/反T/止损等操作。

        数据源：
          · data/records/auto_orders_exec.jsonl：id=AUTO| / tag=WBO_AUTO 的选股信号；
          · data/qmt_bridge/fills.json：仅 BS|/SS| 模拟策略成交或 AUTO| 策略触发成交；
          · 持仓由上述策略买入/卖出信号重建，绝不并入 holdings.json 的 qmt_live 实盘持仓。
        """
        import json as _json
        root = ""
        try:
            from ui.gui import py_runner as _pr
            root = _pr.repo_root() or ""
        except Exception:  # noqa: BLE001
            pass
        base = root or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        fills, pos, logs = [], {}, []

        def _canon(raw):
            """'002475.SZ'/'sz002475'/'02475.SZ' → 'sz002475'（修掉 [-8:] 截断首字符的 bug）"""
            s = str(raw or "").strip().lower()
            d = "".join(ch for ch in s if ch.isdigit())[-6:]
            if len(d) != 6:
                return ""
            if s.startswith("sh") or s.endswith(".sh"):
                return "sh" + d
            if s.startswith("sz") or s.endswith(".sz"):
                return "sz" + d
            if s.startswith("bj") or s.endswith(".bj"):
                return "bj" + d
            return ("sh" if d[0] in "569" else ("bj" if d[0] in "48" else "sz")) + d

        def _is_strategy_signal(o):
            txt = " ".join(str(o.get(k) or "") for k in ("id", "tag", "source", "remark", "order_id"))
            if any(x in txt for x in ("STEXIT", "REVT", "ETF反T", "做T", "T_", "T|", "CB|", "FORCE|")):
                return False
            return ("AUTO|" in txt or "WBO_AUTO" in txt or "BS|" in txt or "SS|" in txt
                    or "策略信号" in txt or str(o.get("source") or "") == "auto_orders")

        def _apply(code, side, qty, px, name=""):
            qty = int(qty or 0)
            px = float(px or 0)
            if not code or qty <= 0:
                return
            p = pos.setdefault(code, {"qty": 0, "cost": 0.0, "name": name})
            if p.get("name") in ("", None):
                p["name"] = name
            if side == "buy":
                old = int(p.get("qty") or 0)
                new = old + qty
                p["cost"] = ((old * float(p.get("cost") or 0)) + qty * px) / new if (new and px > 0) else float(p.get("cost") or 0)
                p["qty"] = new
            elif side == "sell":
                p["qty"] = max(0, int(p.get("qty") or 0) - qty)
                if p["qty"] == 0:
                    p["cost"] = 0.0

        # 1) 策略选股信号台账（保留 name，不截断代码）
        try:
            ep = os.path.join(base, "data", "records", "auto_orders_exec.jsonl")
            if os.path.isfile(ep):
                for ln in open(ep, encoding="utf-8").read().splitlines()[-200:]:
                    d = _json.loads(ln)
                    for o in (d.get("orders") or []):
                        if not _is_strategy_signal(o):
                            continue
                        code = _canon(o.get("code"))
                        side = "sell" if str(o.get("side") or "").lower().startswith("s") else "buy"
                        name = o.get("name") or ""
                        _apply(code, side, o.get("qty"), o.get("price"), name)
                        logs.append({"ts": d.get("ts") or "", "job": "策略信号",
                                     "symbol": code, "name": name, "side": side,
                                     "price": o.get("price") or 0, "qty": o.get("qty") or 0,
                                     "result": "SIGNAL", "note": "选股信号（模拟盘跟随）"})
        except Exception:  # noqa: BLE001
            pass
        # 2) QMT 策略模拟成交（BS|/SS| 或 AUTO|，排除做T/手动/实盘同步）
        try:
            d = _json.load(open(os.path.join(base, "data", "qmt_bridge", "fills.json"),
                               encoding="utf-8")) or {}
            fills = d.get("fills") or []
        except Exception:  # noqa: BLE001
            pass
        for r in reversed(fills):
            remark = str(r.get("remark") or "")
            if r.get("status") not in ("DEAL", "SENT") or not _is_strategy_signal(r):
                continue
            code = _canon(r.get("code") or remark)
            side = "sell" if ("SELL" in remark.upper() or remark.startswith("SS|") or "S|" in remark) else "buy"
            _apply(code, side, r.get("qty"), r.get("price"))
            logs.append({"ts": r.get("ts") or "", "job": "策略成交",
                         "symbol": code, "name": "", "side": side,
                         "price": r.get("price") or 0, "qty": r.get("qty") or 0,
                         "result": r.get("status"), "note": "模拟策略成交"})
        pos = {k: v for k, v in pos.items() if int(v.get("qty") or 0) > 0}
        return pos, logs

    def refresh(self):
        self.status.setText("正在读取模拟盘账户…")
        try:
            eng = self._get_engine()
            acc = eng.account() or {}
            positions = eng.positions() or {}
            logs = AJ.read_log(100) or []
        except Exception as e:  # noqa: BLE001
            self.status.setText("读取失败：%s" % e)
            return
        # 2026-12-23：无论 QMT 实盘是否开启，模拟盘都必须有记录且 >= QMT 实盘
        shadow_pos, shadow_logs = self._shadow_data()
        for k, v in shadow_pos.items():
            if k not in positions:
                positions[k] = v
        logs = (logs or []) + shadow_logs
        total = float(acc.get("total_value") or 0)
        cash = float(acc.get("cash") or 0)
        mv = sum(float((p or {}).get("qty") or 0) * float((p or {}).get("cost") or 0)
                 for p in positions.values())
        self.kpi_total_v.setText(_fmt(total, 0))
        self.kpi_total_s.setText("paper 账户")
        self.kpi_cash_v.setText(_fmt(cash, 0))
        self.kpi_cash_s.setText("可用 %.1f%%" % ((cash / total * 100.0) if total > 0 else 0.0))
        self.kpi_mv_v.setText(_fmt(mv, 0))
        self.kpi_mv_s.setText("仓位 %.1f%%" % ((mv / total * 100.0) if total > 0 else 0.0))
        self.kpi_pos_v.setText(str(len(positions)))
        self.kpi_pos_s.setText("只")
        self.chip_acct.setText("账户 paper · 总资产 %s" % _fmt(total, 0))
        self.chip_time.setText("最近刷新 %s" % time.strftime("%H:%M:%S"))

        # 持仓表
        self.pos_table.setRowCount(len(positions))
        for i, (sym, p) in enumerate(sorted(positions.items())):
            qty = int((p or {}).get("qty") or 0)
            cost = float((p or {}).get("cost") or 0)
            code = str(sym or "")
            vals = [code, resolve_name(code, fallback=(p or {}).get("name") or code),
                    str(qty), _fmt(cost, 3), _fmt(qty * cost, 0),
                    "模拟盘·影子" if (p or {}).get("shadow") else "模拟盘"]
            for c, tx in enumerate(vals):
                it = QTableWidgetItem(tx)
                it.setTextAlignment(Qt.AlignCenter)
                self.pos_table.setItem(i, c, it)

        # 执行流水（最近在上）
        rows = list(reversed(logs))
        self.log_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            side = {"buy": "买入 ▲", "sell": "卖出 ▼"}.get(r.get("side"), "—")
            sym = str(r.get("symbol") or "")
            nm = r.get("name") or resolve_name(sym, fallback=sym)
            vals = [r.get("ts") or "", r.get("job") or "", sym,
                    nm, side, _fmt(r.get("price")), str(r.get("qty") or ""),
                    r.get("result") or "",
                    r.get("note") or r.get("reason") or r.get("error") or ""]
            for c, tx in enumerate(vals):
                it = QTableWidgetItem(str(tx))
                if c in (0, 2, 4, 5, 6, 7):
                    it.setTextAlignment(Qt.AlignCenter)
                self.log_table.setItem(i, c, it)

        self.status.setText("最近刷新 %s ｜ 持仓 %d 只 ｜ 流水 %d 条（仅策略信号，不含手动/QMT实盘/做T）"
                            % (time.strftime("%H:%M:%S"), len(positions), len(rows)))

    def _goto_sim_patrol(self):
        """跳到 QMT 页并切「模拟账户」→「📈 巡诊」（跨嵌套 TabWidget + LazyTab）。"""
        from PyQt5.QtWidgets import QTabWidget
        top = self
        while top.parent() is not None:
            top = top.parent()
        tabs_all = [top] + top.findChildren(QTabWidget)
        for tw in tabs_all:
            if not isinstance(tw, QTabWidget):
                continue
            for i in range(tw.count()):
                t = tw.widget(i)
                try:
                    real = getattr(t, "_lazy_real", None)
                    if real is None and hasattr(t, "_ensure_real"):
                        real = t._ensure_real()
                    if real is None:
                        real = t
                    if hasattr(real, "scope_btns") and hasattr(real, "seg_btns"):
                        # 逐层把父 TabWidget 切到含目标页的那一项
                        # （QTabWidget 的页面实际挂在内部 QStackedWidget 下，须沿 parent 链找）
                        node = t.parent()
                        while node is not None:
                            if isinstance(node, QTabWidget):
                                j = node.indexOf(t)
                                if j >= 0:
                                    node.setCurrentIndex(j)
                            node = node.parent()
                        real._set_scope("sim")
                        for j, b in enumerate(real.seg_btns):
                            if "巡诊" in b.text():
                                real.stack.setCurrentIndex(j)
                                break
                        return
                except Exception as e:  # noqa: BLE001
                    print('[paper_monitor] 跳转巡诊失败: %s' % e, file=sys.stderr, flush=True)
                    continue
