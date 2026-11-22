# -*- coding: utf-8 -*-
"""共振交易控制台（2026-11-18）——PC exe 专属（APK 不真实下单）。

用户口径：
  - 总仓位上限 50000（账户有余钱也只用这些），尽量半仓（2~30000）操作；
  - 股价 >50 不买；只做一只票，选趋势+基本面最优；
  - 这些参数 UI 可改；UI 要显示当前仓位与持有哪些股票。

单一事实源：smalltools/_resonance_config.py（配置）+ _resonance_executor.py（候选/下单）。
三模式：WEB_SIM / API_SIM / API_LIVE，log 带 [MODE=] 标识。
"""
from __future__ import annotations
import json
import os
import sys

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QCheckBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
    QHeaderView, QAbstractItemView, QMessageBox,
)

_SMALLTOOLS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "smalltools"))
if _SMALLTOOLS not in sys.path:
    sys.path.insert(0, _SMALLTOOLS)

import _resonance_config as CFG            # noqa: E402
import _resonance_executor as EX           # noqa: E402
import _qmt_inner_config as QMT            # noqa: E402  内置QMT桥接配置
import _live_trade_switch as LTS           # noqa: E402  实盘开关（2026-11-19）
from _proc_lock import try_lock as _try_lock  # noqa: E402  跨进程下单锁（2026-11-19）


def _data_dir():
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(sys.executable), "data")
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "data"))


class ResonanceTradeTab(QWidget):
    """共振交易：仓位/持仓 + 可改配置 + 候选(趋势+基本面最优) + 三模式。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._build_ui()
        self.reload()

    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)

        # ── 配置区（GUI 可改，保存即生效，不需重启）──
        gb = QGroupBox("⚙️ 交易参数（可修改，保存后守护下轮生效）")
        form = QFormLayout(gb)
        self.sp_capital = QDoubleSpinBox(); self.sp_capital.setRange(1000, 1000000); self.sp_capital.setSingleStep(1000)
        self.sp_ratio = QDoubleSpinBox(); self.sp_ratio.setRange(0.1, 1.0); self.sp_ratio.setSingleStep(0.1); self.sp_ratio.setDecimals(2)
        self.sp_price = QDoubleSpinBox(); self.sp_price.setRange(1, 1000); self.sp_price.setSingleStep(5)
        self.sp_stocks = QSpinBox(); self.sp_stocks.setRange(1, 5)
        self.sp_ladder = QSpinBox(); self.sp_ladder.setRange(1, 10)
        self.sp_minres = QSpinBox(); self.sp_minres.setRange(2, 7)
        self.cb_wave = QCheckBox("允许下跌趋势票波段低吸（深折价）")
        self.cb_main = QCheckBox("只买主板标的（sh60*/sz00*，排除科创/创业/北交）")
        form.addRow("仓位上限(元)", self.sp_capital)
        form.addRow("实际使用比例(半仓=0.5)", self.sp_ratio)
        form.addRow("股价上限(元)", self.sp_price)
        form.addRow("最多持股数", self.sp_stocks)
        form.addRow("单票最多挂单档数", self.sp_ladder)
        form.addRow("买共振门槛", self.sp_minres)
        form.addRow("", self.cb_wave)
        form.addRow("", self.cb_main)
        btn_row = QHBoxLayout()
        self.btn_save = QPushButton("💾 保存参数")
        self.btn_save.clicked.connect(self._save_cfg)
        btn_row.addWidget(self.btn_save)
        self.cap_lbl = QLabel("")
        self.cap_lbl.setStyleSheet("color:#4DD0E1; font-weight:bold;")
        btn_row.addWidget(self.cap_lbl)
        btn_row.addStretch(1)
        form.addRow(btn_row)
        lay.addWidget(gb)

        # ── 仓位/持仓区 ──
        pos_title = QHBoxLayout()
        self.pos_lbl = QLabel("📊 当前仓位：加载中…")
        self.pos_lbl.setStyleSheet("font-weight:bold; color:#FFD54F;")
        pos_title.addWidget(self.pos_lbl)
        pos_title.addStretch(1)
        btn_reload = QPushButton("🔄 刷新")
        btn_reload.clicked.connect(self.reload)
        pos_title.addWidget(btn_reload)
        lay.addLayout(pos_title)

        self.pos_table = QTableWidget(0, 6)
        self.pos_table.setHorizontalHeaderLabels(["代码", "名称", "数量", "成本", "现值", "盈亏%"])
        self.pos_table.verticalHeader().setVisible(False)
        self.pos_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.pos_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.pos_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        lay.addWidget(self.pos_table, 2)

        # ── 候选区（最优一只）──
        cand_title = QLabel("🎯 今日候选（趋势+基本面评分最优，默认只做1只）")
        cand_title.setStyleSheet("font-weight:bold; color:#FFB74D;")
        lay.addWidget(cand_title)
        self.cand_table = QTableWidget(0, 11)
        self.cand_table.setHorizontalHeaderLabels([
            "代码", "名称", "股池来源", "质量分", "趋势", "有效性", "基本面", "共振", "策略", "挂单价", "投资额"])
        self.cand_table.verticalHeader().setVisible(False)
        self.cand_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.cand_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        lay.addWidget(self.cand_table, 3)

        # ── 模式与操作 ──
        mode_row = QHBoxLayout()
        self.mode_lbl = QLabel("模式：API_SIM（真实接口+模拟，当前测试）")
        self.mode_lbl.setStyleSheet("color:#90A4AE;")
        mode_row.addWidget(self.mode_lbl)
        mode_row.addStretch(1)
        self.btn_check = QPushButton("👀 只看候选")
        self.btn_check.clicked.connect(lambda: self._run("check"))
        mode_row.addWidget(self.btn_check)
        self.btn_sim = QPushButton("▶️ 模拟下单")
        self.btn_sim.clicked.connect(lambda: self._run("sim"))
        mode_row.addWidget(self.btn_sim)
        self.btn_live = QPushButton("🔴 真实下单（总闸+策略子闸开才生效）")
        self.btn_live.clicked.connect(self._live_confirm)
        mode_row.addWidget(self.btn_live)
        lay.addLayout(mode_row)

        self.log_lbl = QLabel("")
        self.log_lbl.setStyleSheet("color:#78909C; font-size:10px;")
        lay.addWidget(self.log_lbl)

        # ── QMT 内置策略桥接（用户从 UI 输入非敏感信息；密码不落盘）──
        qgb = QGroupBox("🔌 QMT 内置策略桥接（只存账号/策略名，密码由QMT登录态提供）")
        qform = QFormLayout(qgb)
        self.qmt_cb = QCheckBox("启用 QMT 内置桥接（需另外在 QMT 里加载策略）")
        from PyQt5.QtWidgets import QLineEdit
        self.qmt_acc_ed = QLineEdit(); self.qmt_acc_ed.setPlaceholderText("资金账号（QMT客户端可见，如 12345678）")
        self.qmt_strategy_ed = QLineEdit()
        self.qmt_interval = QSpinBox(); self.qmt_interval.setRange(1, 60)
        self.qmt_maxamt = QDoubleSpinBox(); self.qmt_maxamt.setRange(1000, 1000000); self.qmt_maxamt.setSingleStep(1000)
        self.qmt_status = QLabel("")
        qform.addRow("", self.qmt_cb)
        qform.addRow("资金账号", self.qmt_acc_ed)
        qform.addRow("策略名(strategyName)", self.qmt_strategy_ed)
        qform.addRow("轮询间隔(秒)", self.qmt_interval)
        qform.addRow("单笔上限(元)", self.qmt_maxamt)
        btnq = QHBoxLayout()
        b_saveq = QPushButton("💾 保存QMT设置")
        b_saveq.clicked.connect(self._save_qmt)
        btnq.addWidget(b_saveq)
        b_fill = QPushButton("📥 查看QMT成交回写")
        b_fill.clicked.connect(self._show_qmt_fills)
        btnq.addWidget(b_fill)
        qform.addRow(btnq)
        qform.addRow("状态", self.qmt_status)
        lay.addWidget(qgb)
        self._fill_qmt()

        # ── 2026-11-19：实盘开关（1 总闸 + 多策略子闸，可并行）──
        # 两个总闸已合一：唯一总闸 TRADE_LIVE；LIVE_TRADING 已彻底删除（不留别名）。
        # 子闸 = 哪些策略可以真下单（共振/三周期/基金可同时开），不是三选一。
        lgb = QGroupBox("🔴 实盘开关（总闸 TRADE_LIVE + 策略子闸 · 默认全关 fail-closed）")
        lform = QFormLayout(lgb)
        gate_row = QHBoxLayout()
        self.btn_gate_on = QPushButton("🔴 一键开启实盘（总闸+共振）")
        self.btn_gate_on.clicked.connect(self._gate_on)
        self.btn_gate_off = QPushButton("🛑 一键关闭（紧急停手）")
        self.btn_gate_off.clicked.connect(self._gate_off)
        gate_row.addWidget(self.btn_gate_on)
        gate_row.addWidget(self.btn_gate_off)
        lform.addRow(gate_row)
        # 2026-11-20：QMT 模拟模式桥接闸（独立于 TRADE_LIVE，专供验证 passorder 链路）
        sim_row = QHBoxLayout()
        self.btn_sim_bridge_on = QPushButton("🟡 开启QMT模拟桥接（仅模拟模式！）")
        self.btn_sim_bridge_on.clicked.connect(self._sim_bridge_on)
        self.btn_sim_bridge_off = QPushButton("关闭模拟桥接")
        self.btn_sim_bridge_off.clicked.connect(self._sim_bridge_off)
        sim_row.addWidget(self.btn_sim_bridge_on)
        sim_row.addWidget(self.btn_sim_bridge_off)
        lform.addRow("QMT模拟", sim_row)
        self.sim_bridge_status = QLabel("")
        lform.addRow("", self.sim_bridge_status)
        self.gate_cbs = {}
        for key, label in (("TRADE_LIVE", "总闸 TRADE_LIVE（所有网关最后一道，关=全模拟）"),
                           ("LIVE_RESONANCE", "策略：共振信号（股池共振下单）"),
                           ("LIVE_STOCK", "策略：三周期选股（短/中/长线）"),
                           ("LIVE_FUND", "策略：基金量化")):
            cb = QCheckBox(label)
            cb.stateChanged.connect(self._gate_changed)
            self.gate_cbs[key] = cb
            lform.addRow("", cb)
        self.gate_status = QLabel("")
        lform.addRow("当前状态", self.gate_status)
        lay.addWidget(lgb)
        self._fill_gates()

        # ── 用户保险箱（2026-11-18 用户Q7：统一加密库，exe/smalltools/QMT 同一份）──
        vgb = QGroupBox("🔐 用户保险箱（AES-256-GCM 加密 · 三端共用 data/.user_vault.enc）")
        vform = QFormLayout(vgb)
        self.vault_broker = QLineEdit(); self.vault_broker.setPlaceholderText("券商名称")
        self.vault_acc = QLineEdit(); self.vault_acc.setPlaceholderText("资金账号（加密保存）")
        self.vault_env = QLabel("")
        self.vault_order_code = QLineEdit(); self.vault_order_code.setPlaceholderText("代码 如 sh600519")
        self.vault_order_json = QLineEdit()
        self.vault_order_json.setPlaceholderText('条件单JSON 如 {"mode":"limit","buy_tiers":[40,39.5],"stop_loss":-8,"take_profit":15}')
        self.vault_status = QLabel("")
        vform.addRow("券商", self.vault_broker)
        vform.addRow("资金账号", self.vault_acc)
        vform.addRow("环境", self.vault_env)
        bv = QHBoxLayout()
        b_savev = QPushButton("💾 保存账户/条件单")
        b_savev.clicked.connect(self._save_vault)
        bv.addWidget(b_savev)
        b_showv = QPushButton("🔍 刷新")
        b_showv.clicked.connect(self._fill_vault)
        bv.addWidget(b_showv)
        vform.addRow(bv)
        vform.addRow("条件单", self.vault_order_code)
        vform.addRow("", self.vault_order_json)
        vform.addRow("状态", self.vault_status)
        lay.addWidget(vgb)
        self._fill_vault()

    def _fill_vault(self):
        try:
            import _user_vault as V
            a = V.get("account") or {}
            self.vault_broker.setText(a.get("broker", ""))
            self.vault_acc.setText(a.get("account_id", ""))
            self.vault_env.setText("当前环境：%s（密码不落盘，QMT客户端登录态提供）" % a.get("env", "SIM"))
            self.vault_status.setText("加密库：%s（存在=%s）" % (V.VAULT, os.path.exists(V.VAULT)))
        except Exception as e:
            self.vault_status.setText("保险箱读取失败：%s" % e)

    def _save_vault(self):
        try:
            import _user_vault as V
            V.update("account", {"broker": self.vault_broker.text().strip(),
                                 "account_id": self.vault_acc.text().strip()})
            code = self.vault_order_code.text().strip()
            raw = self.vault_order_json.text().strip()
            if code and raw:
                import json as _J
                ords = V.get("orders") or {}
                ords[code] = _J.loads(raw)
                V.update("orders", ords)
            # 同步 QMT 分区账号（QMT 内置策略通过桥接读同一份）
            if self.vault_acc.text().strip():
                V.update("account", {"account_id": self.vault_acc.text().strip()})
            self._fill_vault()
            self.log_lbl.setText("✅ 账户/条件单已加密写入 UserVault（exe/smalltools/QMT 三端共用）")
        except Exception as e:
            self.vault_status.setText("保存失败：%s" % e)

    def _fill_qmt(self):
        q = QMT.load()
        self.qmt_cb.setChecked(bool(q["enabled"]))
        self.qmt_acc_ed.setText(q.get("account_id", ""))
        self.qmt_strategy_ed.setText(q.get("strategy_name", ""))
        self.qmt_interval.setValue(int(q["check_interval_sec"]))
        self.qmt_maxamt.setValue(float(q["max_order_amount"]))
        self.qmt_status.setText("桥接目录 %s（策略模板 AutoQuant/qmt_inner/...）" % QMT.BRIDGE_DIR)

    def _save_qmt(self):
        QMT.save({
            "enabled": self.qmt_cb.isChecked(),
            "account_id": self.qmt_acc_ed.text().strip(),
            "strategy_name": self.qmt_strategy_ed.text().strip() or "StockAnalysisResonance",
            "check_interval_sec": self.qmt_interval.value(),
            "max_order_amount": self.qmt_maxamt.value(),
        })
        self._fill_qmt()
        self.log_lbl.setText("✅ QMT 设置已保存 → data/_qmt_inner_config.json（密码不落盘）")

    def _show_qmt_fills(self):
        fills = QMT.read_fills()
        if not fills:
            self.qmt_status.setText("暂无 QMT 成交/状态回写")
            return
        last = fills[-1]
        self.qmt_status.setText("最近回写：%s %s %s @%s ×%s" % (
            last.get("ts", ""), last.get("status", ""), last.get("code", ""),
            last.get("price", ""), last.get("qty", "")))

    def _fill_gates(self):
        """从 _live_trade_switch 读取总闸+子闸状态回填 UI（环境变量优先于配置文件）。"""
        st = LTS.status()
        src = st.get("env_overrides") or {}
        for key, cb in (self.gate_cbs or {}).items():
            cb.blockSignals(True)
            cb.setChecked(bool(st.get(key) or (src.get(key) or "").lower() in ("1", "true", "yes", "on")))
            cb.blockSignals(False)
        eff = st.get("effective", {}).get("resonance", False)
        self.gate_status.setText(
            ("🟢 共振允许实盘（总闸+共振子闸开）" if eff else "🔒 当前模拟（总闸或子闸未开，不会真买）")
            + "  · 配置 %s" % os.path.basename(LTS.FLAGS_PATH))

    def _gate_on(self):
        """一键开：总闸 TRADE_LIVE + 共振子闸（其它策略子闸按需手动勾）。"""
        q = QMT.load()
        if not q.get("enabled") or not q.get("account_id"):
            QMessageBox.warning(self, "先配 QMT", "请先在上方「QMT 内置策略桥接」启用并填资金账号，再开实盘闸。")
            return
        if QMessageBox.question(
                self, "⚠ 一键开启实盘",
                "即将打开总闸 TRADE_LIVE + 共振子闸 LIVE_RESONANCE，\n"
                "共振策略将可真实下单（资金账号 %s）。三周期/基金如需实盘请另勾子闸。\n"
                "确认已核对仓位参数、是本人操作？" % q["account_id"],
                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        LTS.set_flags({"TRADE_LIVE": True, "LIVE_RESONANCE": True})
        self._fill_gates()
        self.log_lbl.setText("🔴 总闸+共振已开（写 data/_live_trade_flags.json）——真实下单按钮现在生效")

    def _sim_bridge_on(self):
        """开 QMT 模拟桥接闸（2026-11-20）：让 exe 签发 live 指令走 QMT 模拟模式 passorder。"""
        if QMessageBox.warning(
                self, "⚠️ 确认 QMT 处于模拟模式",
                "此开关会让策略向 QMT 签发可报单指令（passorder）。\n"
                "你确认 QMT 客户端当前运行在【模拟模式】（编辑器模拟按钮），\n"
                "且绝不在实盘模式使用？实盘账号误用将真金白银下单！\n\n"
                "开启后可通过「真实下单」按钮发送测试单，成交看 fills.json（标记 sim）。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        LTS.set_flags({"QMT_SIM_BRIDGE": True})
        self._fill_gates()
        self.sim_bridge_status.setText("🟡 模拟桥接已开（QMT_SIM_BRIDGE=1）· 请确认 QMT 停在模拟模式")

    def _sim_bridge_off(self):
        """关 QMT 模拟桥接闸，并撤回心跳。"""
        LTS.set_flags({"QMT_SIM_BRIDGE": False})
        try:
            QMT.live_token()  # 闸全关时会自动写 live=false 撤回心跳
        except Exception:  # noqa: BLE001
            pass
        self._fill_gates()
        self.sim_bridge_status.setText("已关闭模拟桥接")

    def _gate_off(self):
        LTS.set_flags({n: False for n in ("TRADE_LIVE",) + tuple(LTS.ENV_SUB.values())})
        self._fill_gates()
        self.log_lbl.setText("🛑 总闸+所有策略子闸已关（紧急停手）——真实下单立即失效")

    def _gate_changed(self):
        """单个勾变更：写入对应闸（精细化多策略控制用）。"""
        patch = {k: cb.isChecked() for k, cb in (self.gate_cbs or {}).items()}
        LTS.set_flags(patch)
        self._fill_gates()

    def _fill_cfg(self):
        c = CFG.load()
        self.sp_capital.setValue(float(c["capital_limit"]))
        self.sp_ratio.setValue(float(c["position_ratio"]))
        self.sp_price.setValue(float(c["max_price"]))
        self.sp_stocks.setValue(int(c["max_stocks"]))
        self.sp_ladder.setValue(int(c["ladder_max"]))
        self.sp_minres.setValue(int(c["min_resonance"]))
        self.cb_wave.setChecked(bool(c["wave_allow"]))
        self.cb_main.setChecked(bool(c["main_board_only"]))
        self.cap_lbl.setText("可用资金 ≈ %.0f 元" % CFG.available_capital(c))

    def _save_cfg(self):
        CFG.save({
            "capital_limit": self.sp_capital.value(), "position_ratio": self.sp_ratio.value(),
            "max_price": self.sp_price.value(), "max_stocks": self.sp_stocks.value(),
            "ladder_max": self.sp_ladder.value(), "min_resonance": self.sp_minres.value(),
            "wave_allow": self.cb_wave.isChecked(),
            "main_board_only": self.cb_main.isChecked(),
        })
        self._fill_cfg()
        self.log_lbl.setText("✅ 参数已保存 → data/_resonance_config.json（守护下轮生效）")

    def reload(self):
        self._fill_cfg()
        self._load_positions()
        self._load_candidates()

    def _load_positions(self):
        path = os.path.join(_data_dir(), "_quant_holdings.json")
        try:
            with open(path, "r", encoding="utf-8") as f:
                positions = (json.load(f).get("positions") or [])
        except Exception:  # noqa: BLE001
            positions = []
        store = EX.load_store()
        total_cost = total_val = 0.0
        self.pos_table.setRowCount(0)
        for p in positions:
            code = p.get("stockCode") or p.get("code") or ""
            qty = int(p.get("quantity") or p.get("qty") or 0)
            cost = float(p.get("avgBuyPrice") or p.get("avg") or 0)
            snaps = (store.get(code, {}).get("snaps") or [])
            cur = float(snaps[-1].get("close") or 0) if snaps else 0.0
            pnl = ((cur - cost) / cost * 100) if cost > 0 and cur > 0 else 0.0
            total_cost += cost * qty; total_val += cur * qty
            r = self.pos_table.rowCount(); self.pos_table.insertRow(r)
            for col, v in enumerate([code, p.get("stockName", ""), str(qty),
                                     "%.2f" % cost, "%.2f" % cur, "%+.2f%%" % pnl]):
                self.pos_table.setItem(r, col, QTableWidgetItem(v))
        c = CFG.load()
        self.pos_lbl.setText(
            "📊 当前持仓 %d 只 ｜ 市值≈%.0f ｜ 成本≈%.0f ｜ 本策略仓位上限 %.0f（可用 %.0f）"
            % (len(positions), total_val, total_cost, float(c["capital_limit"]), CFG.available_capital(c)))

    def _load_candidates(self):
        try:
            cands = EX.candidates(EX.load_store())
        except Exception as e:  # noqa: BLE001
            cands = []
            self.log_lbl.setText("候选读取失败：%s" % e)
        self.cand_table.setRowCount(0)
        for c in cands:
            q = c.get("quality") or {}
            r = self.cand_table.rowCount(); self.cand_table.insertRow(r)
            vals = [c["code"], c["name"], c.get("pool_source", ""), "%.1f" % c.get("score", 0),
                    "%.0f" % q.get("trend_score", 0), "%.0f" % q.get("eff_score", 0),
                    "%.0f" % q.get("fundamental_proxy", 0), str(c["resonance"]),
                    c.get("action", ""), "%.2f" % c["price"], "%.0f" % c.get("total_amount", 0)]
            for col, v in enumerate(vals):
                self.cand_table.setItem(r, col, QTableWidgetItem(v))

    def _run(self, kind):
        try:
            if kind == "check":
                self.log_lbl.setText("👀 只检查候选（不下单）；详细挂单档见日志/命令行 --check")
                self._load_candidates()
            else:
                cands = EX.candidates(EX.load_store())
                res = EX.place_buys(cands, mode=EX.MODE_API_SIM)
                # 2026-11-18 安全：模拟模式绝不写 QMT 桥接（否则 QMT 连实盘账号会真买）；
                # 同时清空 orders.json 防止历史真单指令残留被轮询。
                QMT.write_orders([], meta={"from": "resonance_trade_tab", "tag": "API_SIM"}, live=False)
                self.log_lbl.setText("✅ 模拟下单：网关=%s ok=%d rejected=%d（paper记账，QMT桥接已清空，绝不真买）" % (
                    res.get("gateway"), len(res.get("ok") or []), len(res.get("rejected") or [])))
                self._load_positions()
        except Exception as e:  # noqa: BLE001
            self.log_lbl.setText("执行异常：%s" % e)

    def _live_confirm(self):
        c = CFG.load()
        reply = QMessageBox.warning(
            self, "真实下单确认",
            "即将按 API_LIVE 模式报单。\n"
            "① 总闸TRADE_LIVE + 对应策略子闸需开（如 LIVE_RESONANCE）\n"
            "② 仓位上限 %.0f、实际可用 %.0f、股价≤%.0f、最多%d只\n"
            "③ 确认券商接口已就绪？" % (
                float(c["capital_limit"]), CFG.available_capital(c),
                float(c["max_price"]), int(c["max_stocks"])),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply != QMessageBox.Yes:
            return
        cands = EX.candidates(EX.load_store())
        # 2026-11-18 安全：真单只走 QMT 内置策略桥接一条路，避免外部 xtquant 网关 + 桥接双路重复报单。
        # 这里用 paper 走流程/风控/审计（不计真单），真实成交由 QMT passorder 完成。
        res = EX.place_buys(cands, mode=EX.MODE_API_SIM)
        ok_live, why = EX.live_allowed()
        self._bridge_orders(cands, tag="API_LIVE", live=True)
        self.log_lbl.setText("🔴 实盘指令：闸%s；QMT桥接=%s；paper审计 ok=%d（真实成交看QMT fills）" % (
            "全开" if ok_live else "未开(" + why + ")",
            "已签发" if QMT.live_token() else "未签发(闸未开/账号未填)",
            len(res.get("ok") or [])))
        self._load_positions()

    def _bridge_orders(self, cands, tag, live=False):
        """真单指令写桥接（必须 live=True 且总闸+子闸开+桥接启用，否则写空单）。

        2026-11-19 P1：真单签发与守护/CLI 的 place_buys 共用同一把跨进程锁，
        抢不到就不签发；预算扣除当日已成交金额（EX.today_spent），防重复真单/超预算。
        """
        q = QMT.load()
        if not live:
            QMT.write_orders([], meta={"from": "resonance_trade_tab", "tag": tag}, live=False)
            return
        if not q.get("enabled") or not q.get("account_id"):
            QMT.write_orders([], meta={"from": "resonance_trade_tab", "tag": tag}, live=False)
            self.qmt_status.setText("⚠️ QMT桥接未启用/未填账号，未签发真单指令")
            return
        with _try_lock("resonance_order") as got:
            if not got:
                QMT.write_orders([], meta={"from": "resonance_trade_tab", "tag": tag}, live=False)
                self.qmt_status.setText("⚠️ 其他进程正在下单，本轮未签发真单（防重复）")
                return
            self._bridge_orders_locked(cands, tag, q)

    def _bridge_orders_locked(self, cands, tag, q):
        """已持有跨进程锁时的桥接签发（预算池 = 配置上限 − 当日已花）。"""
        # 2026-11-19 审查修 P0：桥接不得直接下发原始 ladder（会绕过预算池与风控，
        # max_stocks=5 时可下5×25000=125000）。与 place_buys 同一套全局预算池裁剪。
        orders = []
        budget = EX.available_capital()
        remaining = budget - EX.today_spent()   # 跨进程共享：扣掉当日已成交
        if remaining <= 0:
            QMT.write_orders([], meta={"from": "resonance_trade_tab", "tag": tag}, live=False)
            self.qmt_status.setText("⚠️ 当日预算已用尽，未签发真单")
            return
        for c in cands[:int(CFG.load()["max_stocks"])]:
            for rung in (c.get("ladder") or []):
                px, qty = float(rung["price"]), int(rung["qty"])
                while qty > 0 and qty * px > remaining:
                    qty -= 100
                if qty <= 0:
                    continue
                remaining -= qty * px
                orders.append({
                    "id": "%s_%s_%s" % (c["code"], tag, rung["tier"]),
                    "code": c["code"], "side": "buy",
                    "qty": qty, "price": px,
                    "tag": "%s_%s_t%d" % (tag, c["code"], rung["tier"]),
                    "name": c.get("name", ""),
                    "tradeable": True,
                })
        payload = QMT.write_orders(orders, meta={"from": "resonance_trade_tab", "tag": tag,
                                                 "account": q["account_id"],
                                                 "budget": budget,
                                                 "max_order_amount": q["max_order_amount"]}, live=True)
        n = len(payload["orders"])
        self.qmt_status.setText("🔴 已签发 %d 档真单到 QMT 桥接（总闸+子闸+token，策略轮询后 passorder）" % n)
