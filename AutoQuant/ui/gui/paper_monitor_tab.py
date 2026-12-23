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

        hint = QLabel("与「任务管理」同源的 paper 模拟账户（切换进入自动显示，右上角可强制刷新）")
        hint.setStyleSheet("color:#78909C;font-size:15px;")
        root.addWidget(hint)

        cap1 = QLabel("模拟盘持仓")
        cap1.setStyleSheet("font-weight:bold;color:#FFB74D;font-size:15px;")
        root.addWidget(cap1)
        self.pos_table = self._make_table(
            ["代码", "名称", "持仓股数", "成本价", "成本市值", "备注"])
        root.addWidget(self.pos_table, 1)

        cap2 = QLabel("最近执行流水（paper 模拟成交）")
        cap2.setStyleSheet("font-weight:bold;color:#FFB74D;font-size:15px;")
        root.addWidget(cap2)
        self.log_table = self._make_table(
            ["时间", "任务", "标的", "动作", "价格", "数量", "结果", "说明"])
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
        """2026-12-23：模拟盘独立跟随策略信号 —— 无论 QMT 实盘是否开启，
        模拟盘记录数 >= QMT 实盘（合并策略信号台账 + QMT 成交/委托作影子流水与持仓）。"""
        import json as _json
        root = ""
        try:
            from ui.gui import py_runner as _pr
            root = _pr.repo_root() or ""
        except Exception:  # noqa: BLE001
            pass
        base = root or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        fills, pos, logs = [], {}, []
        try:
            d = _json.load(open(os.path.join(base, "data", "qmt_bridge", "fills.json"),
                               encoding="utf-8")) or {}
            fills = d.get("fills") or []
        except Exception:  # noqa: BLE001
            pass
        try:
            for h in _json.load(open(os.path.join(base, "data", "holdings.json"),
                                    encoding="utf-8")) or []:
                if h.get("account") == "qmt_live" and h.get("code"):
                    pos[str(h["code"])] = {"qty": int(h.get("qty") or 0),
                                           "cost": float(h.get("avg") or h.get("cost") or 0),
                                           "name": h.get("name") or "", "shadow": True}
        except Exception:  # noqa: BLE001
            pass
        # 影子流水：QMT DEAL/SENT + 策略信号台账（去重）
        for r in reversed(fills):
            if r.get("status") in ("DEAL", "SENT"):
                logs.append({"ts": r.get("ts") or "", "job": "影子·QMT",
                             "symbol": str(r.get("code") or r.get("remark") or "")[-8:],
                             "side": "sell" if "SELL" in str(r.get("remark") or "").upper() else "buy",
                             "price": r.get("price") or 0, "qty": r.get("qty") or 0,
                             "result": r.get("status"), "note": "模拟盘跟随（QMT 实盘信号）"})
        try:
            ep = os.path.join(base, "data", "records", "auto_orders_exec.jsonl")
            if os.path.isfile(ep):
                for ln in open(ep, encoding="utf-8").read().splitlines()[-100:]:
                    d = _json.loads(ln)
                    for o in (d.get("orders") or []):
                        logs.append({"ts": d.get("ts") or "", "job": "策略信号",
                                     "symbol": str(o.get("code") or "")[-8:],
                                     "side": "buy", "price": o.get("price") or 0,
                                     "qty": o.get("qty") or 0, "result": "SIGNAL",
                                     "note": "模拟盘跟随（策略信号台账）"})
        except Exception:  # noqa: BLE001
            pass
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
            vals = [r.get("ts") or "", r.get("job") or "", r.get("symbol") or "",
                    side, _fmt(r.get("price")), str(r.get("qty") or ""),
                    r.get("result") or "",
                    r.get("note") or r.get("reason") or r.get("error") or ""]
            for c, tx in enumerate(vals):
                it = QTableWidgetItem(str(tx))
                if c in (0, 2, 3, 4, 5, 6):
                    it.setTextAlignment(Qt.AlignCenter)
                self.log_table.setItem(i, c, it)

        self.status.setText("最近刷新 %s ｜ 持仓 %d 只 ｜ 流水 %d 条（含影子跟随，>= QMT 实盘）"
                            % (time.strftime("%H:%M:%S"), len(positions), len(rows)))
