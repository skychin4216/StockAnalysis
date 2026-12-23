# -*- coding: utf-8 -*-
"""合并持仓页（PyQt 镜像 APK HoldingsMergedFragment）。

APK 对应实现：com.chin.stockanalysis.strategy.trade.HoldingsMergedFragment
  （2026-12-19：账户 / 做T / 波段 / 解套 / 通知 / 做T巡诊 六个子 Tab；账户管理页已删除，
   增删改并入「账户」工具条/对话框；买卖评估入口在「账户」工具条）。

本页把 PyQt 既有的 做T/解套工作台 + 账户概览 + 通知面板 收敛为一个 QTabWidget：
  - 账户    ：账户概览（账户名 / 持仓数 / 成功率），双击账户行弹历史做T记录
  - 做T    ：复用 TradeWorkbenchTab(mode="tt")
  - 解套    ：复用 TradeWorkbenchTab(mode="un")
  - 通知    ：NotificationPanelTab（读 data/notify_history.jsonl）
「账户管理」「买卖评估」保留为「账户」工具条弹出的对话框，不再占独立 Tab。

计算口径全部复用 smalltools/trade/trade_params.py（与 APK TradeTechExtras / localTRange 同口径）。
"""
import os
import sys
import time

from PyQt5.QtCore import Qt, QTimer, QTime, QThread, pyqtSignal
from PyQt5.QtGui import QFont, QColor
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTabWidget, QTableWidget,
    QTableWidgetItem, QPushButton, QHeaderView, QMessageBox, QTextEdit, QLabel,
    QDialog, QFormLayout, QLineEdit, QDoubleSpinBox, QSpinBox, QCheckBox,
    QDialogButtonBox, QComboBox, QInputDialog,
)

# 2026-12-15：持仓页自动刷新间隔（毫秒）。只在本页可见时计时器才跑。
AUTO_REFRESH_MS = 30000


class _RefreshThread(QThread):
    """后台取数线程（2026-12-16）。

    取数链路：tp.load_store_slim(tp.needed_codes())（按票分片读）+ tp.build_rows()。
    原来在 GUI 主线程同步跑，实测 1.85s 全花在腾讯实时价外网请求上，
    网络/DNS 异常时可达 10s+ → 整个界面冻结 → 用户看到「账户页很久不显示」。
    """

    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)

    def run(self):
        try:
            # 2026-12-17：exe **主动**同步 QMT 桥持仓（像 QMT 那样实时更新），
            # 读 positions_export.json → qmt_live 事实源 → 合并进 holdings.json。
            # 原来只被动重读 holdings.json，QMT 那边变了要等 holdings_flow 守护每小时同步。
            # 这里随 30s 自动刷新主动拉一次（有 sig 变化才写盘，无变化零开销）。
            try:
                from qmt import qmt_live as _QL
                _QL.sync_from_export()
                _QL.merge_into_view()
            except Exception:  # noqa: BLE001  QMT 未登录/桥文件缺失时静默用现有持仓
                pass
            store = tp.load_store_slim(tp.needed_codes())
            rows = tp.build_rows(False, store)   # 解套侧即可拿到账户分组
            locked = set()
            try:
                hd = tp.load_holdings()
                locked = {str(h.get("code") or "")[-6:] for h in hd
                          if h.get("locked") or h.get("core")}
            except Exception:  # noqa: BLE001
                locked = set()
            self.done.emit((rows, locked))
        except Exception as e:  # noqa: BLE001
            self.failed.emit("%s: %s" % (type(e).__name__, e))


_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.normpath(os.path.join(_HERE, "..", "..", "..", "smalltools")),
           os.path.normpath(os.path.join(_HERE, "..", ".."))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from trade import trade_params as tp # noqa: E402
from ui.paths import app_path  # noqa: E402
from util.code_name import resolve_name  # 2026-12-13 统一补名


class PositionEditDialog(QDialog):
    """编辑持仓（逐字段，镜像 APK 编辑持仓表单）。

    APK 口径（QuantFragmentBase.showEditRealPositionForm）：代码 / 名称（代码↔名称自动补全）/
    数量 / 均价 / 板块 / 备注 / 核心仓。PC 端写 data/holdings.json（账户概览与 smalltools 的真实源），
    不再靠「编辑 holdings.csv」间接改。
    """

    def __init__(self, parent=None, item=None, accounts=None):
        super().__init__(parent)
        self.setWindowTitle("编辑持仓")
        self.setMinimumWidth(380)
        item = dict(item or {})
        form = QFormLayout(self)
        self.ed_code = QLineEdit(str(item.get("code") or ""))
        self.ed_name = QLineEdit(str(item.get("name") or item.get("stock_name") or ""))
        self.sp_qty = QSpinBox()
        self.sp_qty.setRange(0, 100000000)
        self.sp_qty.setValue(int(float(item.get("qty") or item.get("quantity") or 0)))
        self.sp_cost = QDoubleSpinBox()
        self.sp_cost.setDecimals(3)
        self.sp_cost.setRange(0.0, 100000.0)
        self.sp_cost.setValue(float(item.get("avg") or item.get("avg_buy_price")
                                    or item.get("avgBuyPrice") or 0))
        self.cb_acc = QComboBox()
        self.cb_acc.setEditable(True)
        accs = [a for a in (accounts or []) if a] or ["main"]
        self.cb_acc.addItems(accs)
        cur_acc = str(item.get("account") or "main")
        self.cb_acc.setCurrentText(cur_acc if cur_acc in accs else accs[0])
        self.ed_sector = QLineEdit(str(item.get("sector") or ""))
        self.ed_note = QLineEdit(str(item.get("note") or ""))
        self.ck_core = QCheckBox("锁定（不做T / 不自动买卖 / 不参与削仓）")
        self.ck_core.setToolTip("勾选后程序完全不碰这只票；只保留人工操作")
        self.ck_core.setChecked(bool(item.get("locked") or item.get("core")))
        # 2026-12-19 用户口径：持仓管理里逐票选 做T / 解套 / 波段：
        #  做T=维持仓位动态分仓滚动（大盘转弱减底仓可留一手）；解套=滚动T+正金字塔小加→回本清仓；
        #  波段=趋势未走完持有，走缓见顶一次性清仓/分半减。
        self.cb_mode = QComboBox()
        for label, val in _mode_items():
            self.cb_mode.addItem(label, val)
        _cur_mode = _norm_mode(item)
        _mi = self.cb_mode.findData(_cur_mode)
        self.cb_mode.setCurrentIndex(_mi if _mi >= 0 else 0)
        form.addRow("代码", self.ed_code)
        form.addRow("名称", self.ed_name)
        form.addRow("数量", self.sp_qty)
        form.addRow("成本价", self.sp_cost)
        form.addRow("账户", self.cb_acc)
        form.addRow("板块", self.ed_sector)
        form.addRow("备注", self.ed_note)
        form.addRow("操作方式", self.cb_mode)
        form.addRow("", self.ck_core)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)
        # 代码 ↔ 名称自动补全（与 APK 一致：输了代码自动带出名称）
        self.ed_code.editingFinished.connect(self._guess_name)

    def _guess_name(self):
        code = self.ed_code.text().strip()
        if not code or self.ed_name.text().strip():
            return
        # 2026-12-23：不再构造 review_tools._Bars()（会解析大库，GUI 线程卡死）→ 只查轻量名称表
        try:
            nm = resolve_name(code, fallback="")
            if nm and not str(nm).startswith(code):
                self.ed_name.setText(str(nm))
        except Exception:  # noqa: BLE001
            pass

    def value(self):
        return {"code": self.ed_code.text().strip(),
                "name": self.ed_name.text().strip(),
                "qty": self.sp_qty.value(),
                "avg": round(self.sp_cost.value(), 3),
                "account": self.cb_acc.currentText().strip() or "main",
                "sector": self.ed_sector.text().strip(),
                "note": self.ed_note.text().strip(),
                "mode": str(self.cb_mode.currentData() or "manual"),
                "core": self.ck_core.isChecked()}


def _mode_items():
    return [("手动（不自动交易）", "manual"),
            ("做T（动态分仓滚动）", "tt"),
            ("解套（滚动T+小批加仓·回本清理）", "un"),
            ("波段（趋势持有·见顶分批清仓）", "swing")]


def _norm_mode(item):
    m = str((item or {}).get("mode") or "").strip().lower()
    return m if m in ("manual", "tt", "un", "swing") else "manual"


def _mode_label(v):
    return dict(_mode_items()).get(str(v or "manual"), "手动（不自动交易）")


class AccountOverviewTab(QWidget):
    """账户工作台（2026-11-02 按 APK 账户页 9 列改版）。

    对齐 APK `UnwindWorkbenchFragment`：
      · 表头 9 列：账户 | 操作 | 持仓 | 成本 | 盈亏 | 振幅 | 适宜度 | 参数 | 备注；
      · 账户行 = 账户级汇总（持仓N只 / 加权成本 / 账户盈亏% / 振幅均值 / 可T只数 / 成功率）；
      · 双击「账户名」→ 账户编辑；点账户行其它列 → 折叠/展开下面股票行（不加三角）；
      · 双击股票行 → 该票历史做T明细。
    """

    HEAD = ["账户", "操作", "持仓", "成本", "盈亏", "振幅", "适宜度", "参数", "备注", "操作方式"]
    WIDTH = [110, 150, 55, 80, 60, 55, 90, 220, 230, 140]

    def __init__(self, parent=None, auto_refresh=False, show_refresh=True):
        super().__init__(parent)
        self.rows = []          # 股票行（按账户顺序）
        self.groups = []        # [{label, rate, codes, rows, collapsed}]
        self._row_owner = []    # 每行属于哪个 group（-1=账户行）
        self._on_goto_manage = None
        self._on_open_eval = None
        self._loaded = False
        self._last_auto_ts = 0.0
        self._locked = set()    # 裸码集合：锁定仓（locked/core）→ 不做T、不自动买卖
        self._show_refresh = show_refresh
        self._init_ui()
        self.lbl.setText("账户数据 · 加载中…")
        self.setToolTip("点击右上角「刷新」强制刷新")
        if auto_refresh:
            self.refresh()

    def ensure_loaded(self):
        return

    def showEvent(self, ev):
        super().showEvent(ev)
        # 持仓账户是本地数据读取（后台线程，不阻塞），切换进来立即显示/刷新。
        if not getattr(self, "_loading", False) and time.time() - self._last_auto_ts > 3:
            self._last_auto_ts = time.time()
            self.refresh()

    def _init_ui(self):
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.clicked.connect(self.refresh)
        self.btn_edit = QPushButton("编辑")
        self.btn_edit.setToolTip("编辑选中持仓")
        self.btn_edit.clicked.connect(self._edit_selected)
        top.addWidget(self.btn_edit)
        self.btn_manage = QPushButton("＋ 新增持仓")
        self.btn_manage.setToolTip("新增一条持仓（写入 data/holdings.json；原「账户管理」CSV 文本框已废弃）")
        self.btn_manage.clicked.connect(self._add_holding)
        top.addWidget(self.btn_manage)
        self.btn_eval = QPushButton("买卖评估")
        self.btn_eval.clicked.connect(self._open_eval)
        top.addWidget(self.btn_eval)
        self.btn_lock = QPushButton("锁定")
        self.btn_lock.setToolTip("锁定 = 程序不碰这只（不做T、不自动买卖、不参与削仓）")
        self.btn_lock.clicked.connect(self._toggle_lock)
        top.addWidget(self.btn_lock)
        self.btn_mode = QPushButton("操作方式")
        self.btn_mode.setToolTip("设置选中持仓的操作方式：手动（不自动交易）/ 做T / 解套 / 波段")
        self.btn_mode.clicked.connect(self._set_mode)
        top.addWidget(self.btn_mode)
        self.btn_live = QPushButton("切实盘")
        self.btn_live.setToolTip("逐票实盘：把选中这只票的自动委托切到实盘（默认模拟）；再点一次切回模拟")
        self.btn_live.clicked.connect(self._toggle_live)
        top.addWidget(self.btn_live)
        # 2026-12-23：个股专属做T参数（差价/仓位/买回策略/时段/关联大盘，动态自适应）
        self.btn_tprof = QPushButton("做T参数")
        self.btn_tprof.setToolTip("设置选中持仓的专属做T参数（差价、每次股数、买回策略、时段等）")
        self.btn_tprof.clicked.connect(self._edit_t_profile)
        top.addWidget(self.btn_tprof)
        self.btn_nl = QPushButton("自然语言")
        self.btn_nl.setToolTip("自然语言做T：输入如「10点冲高减仓神州数码，14点低点接回」→ 解析成逐票做T计划")
        self.btn_nl.clicked.connect(self._nl_t_plan)
        top.addWidget(self.btn_nl)
        top.addStretch()
        if self._show_refresh:
            top.addWidget(self.btn_refresh)
        root.addLayout(top)
        # 2026-12-21：时间戳单独一行（自动刷新已移除，手动点击「刷新」）
        sub = QHBoxLayout()
        self.lbl = QLabel("账户数据 · 点击「刷新」加载")
        self.lbl.setStyleSheet("color:#8A8F98; font-size:15px;")
        sub.addWidget(self.lbl)
        sub.addStretch()
        root.addLayout(sub)

        self.table = QTableWidget(0, len(self.HEAD))
        self.table.setHorizontalHeaderLabels(self.HEAD)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        for i, w in enumerate(self.WIDTH):
            self.table.setColumnWidth(i, w)
        self.table.itemDoubleClicked.connect(self._on_double)
        self.table.cellClicked.connect(self._on_click)
        self.table.currentCellChanged.connect(lambda *_: self._update_toolbar_state())
        root.addWidget(self.table)

    # ── 数据 ────────────────────────────────────────────────────────
    def refresh(self):
        """触发一次刷新。

        2026-12-16：取数（分片读 + 可能的实时价兜底）改到**后台线程**，
        GUI 主线程不再被阻塞（原来同步执行，网络差时界面冻结 10s+ → 「很久不显示」）。
        刷新期间不清空旧表；失败时保留旧数据并把错误写到标签（原来只写 tooltip，
        用户完全看不到 → 表现为「一直空表 + 时间戳却在走」）。
        """
        if getattr(self, "_loading", False):
            return
        self._loading = True
        try:
            self.btn_refresh.setEnabled(False)
            self.btn_refresh.setText("刷新中…")
        except Exception:  # noqa: BLE001
            pass
        th = _RefreshThread(self)
        th.done.connect(self._apply_refresh)
        th.failed.connect(self._apply_failed)
        self._th = th
        th.start()

    def _apply_refresh(self, payload):
        """后台线程回填（GUI 线程）。"""
        self._loading = False
        try:
            rows, locked = payload
            self._locked = locked
            collapsed = {g["label"]: g["collapsed"] for g in self.groups}
            self.groups = []
            cur = None
            for r in rows:
                if r.get("kind") == "account":
                    cur = {"label": str(r.get("label") or ""), "rate": str(r.get("rate") or "—"),
                           "codes": r.get("codes") or [], "rows": [],
                           "collapsed": collapsed.get(str(r.get("label") or ""), False)}
                    self.groups.append(cur)
                elif cur is not None:
                    cur["rows"].append(r)
            self._fill()
        except Exception as e:  # noqa: BLE001
            self._apply_failed(str(e))
            return
        try:
            self.btn_refresh.setEnabled(True)
            self.btn_refresh.setText("刷新")
        except Exception:  # noqa: BLE001
            pass
        # 2026-12-22：手动刷新时间戳
        try:
            self.lbl.setText("账户数据 · 手动刷新 · 最近刷新 %s" % (
                QTime.currentTime().toString("HH:mm:ss")))
        except Exception:  # noqa: BLE001
            pass

    def _apply_failed(self, msg):
        """刷新失败：**保留旧表**（不清空），并把错误显示到标签上。"""
        self._loading = False
        try:
            self.btn_refresh.setEnabled(True)
            self.btn_refresh.setText("刷新")
        except Exception:  # noqa: BLE001
            pass
        try:
            self.lbl.setText("⚠ 刷新失败（保留上次数据）：%s" % str(msg)[-120:])
        except Exception:  # noqa: BLE001
            pass
        try:
            self.setToolTip("刷新失败: %s" % str(msg)[-300:])
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _mode_items():
        return _mode_items()

    def _persist_mode(self, code, val, account=None):
        """写 data/holdings.json 的逐票操作方式（原子写，供下拉/快捷按钮共用）。

        2026-12-20：同一代码可能出现在多个账户（main/qmt_live）→ 传 account 时优先按
        代码+账户精确匹配，避免只改到第一只。
        """
        import json
        p = tp.HOLDINGS
        data = tp.load_holdings()
        c6 = str(code or "")[-6:]
        acc = str(account or "").strip()
        hit = False
        targets = []
        for h in data:
            if str(h.get("code") or "")[-6:] == c6:
                targets.append(h)
        if acc:
            targets = [h for h in targets if str(h.get("account") or "main") == acc]
        if targets:
            h = targets[0]
            h["mode"] = _norm_mode({"mode": val})
            for _k in ("t_ratio", "no_cut", "add_cap_pct"):
                h.pop(_k, None)
            hit = True
        if not hit:
            return False
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)
        # 操作方式变更后立即作废旧缓存，切回做T/波段/解套页不再显示旧记录
        try:
            par = self.parent()
            while par is not None and not hasattr(par, "_invalidate_trade_tabs"):
                par = par.parent()
            if par is not None:
                par._invalidate_trade_tabs()
        except Exception:  # noqa: BLE001
            pass
        return True

    def _on_mode_combo(self, code, combo, account=None):
        val = combo.currentData()
        if self._persist_mode(code, val, account=account):
            # 延迟刷新，避免在 combo 信号栈里销毁当前控件
            QTimer.singleShot(0, self.refresh)
        else:
            QMessageBox.warning(self, "找不到", "持仓里没有 %s" % code)

    def _nl_t_plan(self):
        """自然语言做T输入：解析成逐票计划（时间窗/数量/技术面）→ 写 holdings mode 与 t_plans。"""
        from PyQt5.QtWidgets import QInputDialog
        from t import nl_t_plan as _NL
        txt, ok = QInputDialog.getMultiLineText(
            self, "自然语言做T",
            "描述（时间+动作+股票名/代码+数量规则）：", "")
        if not ok or not str(txt or "").strip():
            return
        try:
            pl = _NL.plan_and_apply(txt, apply_=True)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "解析失败", str(e))
            return
        QMessageBox.information(self, "解析并已应用", _NL.render_text(pl))
        self.setToolTip("已应用自然语言做T：%s" % ", ".join(
            "%s(%s)" % (s.get("name"), s.get("code")) for s in pl.get("stocks") or []))
        self.refresh()

    def _toggle_live(self):
        """切换选中持仓的实盘/模拟（写 holdings.json 的 live 字段，复用现有实盘开关变量）。"""
        import json
        code = self._selected_code()
        if not code:
            QMessageBox.information(self, "先选一只", "请先在表里点一只股票行，再点实盘/模拟")
            return
        p = tp.HOLDINGS
        data = tp.load_holdings()
        hit = None
        for h in data:
            if str(h.get("code") or "")[-6:] == code[-6:]:
                hit = h
                break
        if hit is None:
            QMessageBox.warning(self, "找不到", "持仓里没有 %s" % code)
            return
        newv = not bool(hit.get("live"))
        hit["live"] = newv
        try:
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, p)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "保存失败", str(e))
            return
        self.setToolTip("%s %s" % ("已切实盘" if newv else "已切模拟", code))
        self.refresh()

    def _selected_account_row(self):
        """当前选中行若为账户行，返回 (group_index, group) 否则 None。"""
        it = self.table.currentItem()
        if it is None:
            return None
        row = it.row()
        if row < 0 or row >= len(self._row_owner) or self._row_owner[row] != -1:
            return None
        gi = sum(1 for x in self._row_owner[:row + 1] if x == -1) - 1
        if 0 <= gi < len(self.groups):
            return gi, self.groups[gi]
        return None

    def _set_mode(self):
        """快捷设置选中持仓/账户的操作方式：做T / 解套 / 波段。"""
        from PyQt5.QtWidgets import QInputDialog
        code = self._selected_code()
        if not code:
            sel_acc = self._selected_account_row()
            if sel_acc is None:
                QMessageBox.information(self, "先选一只", "请先在表里点一只股票行或账户行")
                return
            gi, g = sel_acc
            vals = [x[1] for x in _mode_items()]
            items = [x[0] for x in _mode_items()]
            acc = next((str(r.get("account") or "") for r in g["rows"]
                        if r.get("account")), "main")
            txt, ok = QInputDialog.getItem(
                self, "账户操作方式",
                "%s（%d只持仓一起设置）" % (g.get("label") or acc, len(g["rows"])),
                items, 0, False)
            if not ok:
                return
            val = vals[items.index(txt)]
            n = self._persist_account_mode(
                acc, [r.get("code") for r in g["rows"] if r.get("code")], val)
            if not n:
                QMessageBox.warning(self, "找不到", "账户 %s 没有可写入的持仓" % acc)
                return
            self.setToolTip("账户 %s 全部 %d 只操作方式：%s" % (g.get("label") or acc, n, txt))
            self.refresh()
            return
        vals = [x[1] for x in _mode_items()]
        items = [x[0] for x in _mode_items()]
        cur = "manual"
        try:
            for h in tp.load_holdings():
                if str(h.get("code") or "")[-6:] == code[-6:]:
                    cur = _norm_mode(h)
                    break
        except Exception:  # noqa: BLE001
            pass
        idx = vals.index(cur) if cur in vals else 0
        txt, ok = QInputDialog.getItem(self, "操作方式", "%s 的操作方式" % code,
                                       items, idx, False)
        if not ok:
            return
        val = vals[items.index(txt)]
        if not self._persist_mode(code, val):
            QMessageBox.warning(self, "找不到", "持仓里没有 %s" % code)
            return
        self.setToolTip("%s 操作方式：%s" % (code, txt))
        self.refresh()

    @staticmethod
    def _f(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return 0.0

    def _fill(self):
        # 先算总行数
        total = sum(1 + (0 if g["collapsed"] else len(g["rows"])) for g in self.groups)
        self.table.setRowCount(total)
        self._row_owner = []
        i = 0
        for gi, g in enumerate(self.groups):
            self._fill_account(i, gi, g)
            i += 1
            if g["collapsed"]:
                continue
            for r in g["rows"]:
                self._fill_stock(i, gi, r)
                i += 1
        self._update_toolbar_state()

    def _fill_account(self, row, gi, g):
        rs = g["rows"]
        n = len(rs)
        cost_val = sum(self._f(x.get("cost")) * self._f(x.get("qty")) for x in rs)
        mv = sum(self._f(x.get("cur")) * self._f(x.get("qty")) for x in rs)
        tot_qty = sum(self._f(x.get("qty")) for x in rs)
        wcost = (cost_val / tot_qty) if tot_qty else 0.0
        pnl = ((mv - cost_val) / cost_val * 100.0) if cost_val else 0.0
        amps = [self._f(x.get("amp")) for x in rs if self._f(x.get("amp")) > 0]
        avg_amp = (sum(amps) / len(amps)) if amps else 0.0
        can_t = sum(1 for x in rs if self._f(x.get("amp")) >= 2.0)
        low_n = sum(1 for x in rs if "低吸" in str(x.get("action") or "")
                    or "加仓" in str(x.get("action") or ""))
        tt_n = sum(1 for x in rs if "做T" in str(x.get("action") or ""))
        cut_n = sum(1 for x in rs if "减仓" in str(x.get("action") or ""))
        ops = " ".join(x for x in (
            ("低吸%d" % low_n) if low_n else "",
            ("做T%d" % tt_n) if tt_n else "",
            ("减仓%d" % cut_n) if cut_n else "") if x) or "—"
        cells = [g["label"], ops, "%d只" % n,
                 ("%.2f" % wcost) if n else "—",
                 ("%+.2f%%" % pnl) if n else "—",
                 ("%.1f" % avg_amp) if avg_amp > 0 else "—",
                 ("可T%d/%d" % (can_t, n)) if n else "—",
                 ("合计市值 %.0f" % mv) if mv else "—",
                 ("持有%d只 做T成功率%s" % (n, g["rate"])),
                 "—"]
        for c, txt in enumerate(cells):
            it = QTableWidgetItem(txt)
            it.setBackground(QColor("#FFF3E0"))
            if c == 0:
                f = QFont()
                f.setBold(True)
                it.setFont(f)
                it.setForeground(QColor("#E65100"))
                it.setToolTip("双击：编辑该账户持仓")
            if c == 4 and txt.startswith("+"):
                it.setForeground(QColor("#C62828"))
            elif c == 4 and txt.startswith("-"):
                it.setForeground(QColor("#1B7A3D"))
            self.table.setItem(row, c, it)
        self._row_owner.append(-1)
        # 2026-12-23 用户口径：账户行也可选操作方式 —— 选一次，账户内全部持仓按该方式执行
        combo = QComboBox()
        modes = {_norm_mode(x) for x in rs}
        if len(modes) > 1:
            combo.addItem("按票各自（混合）", "")
        for _lbl, _val in _mode_items():
            combo.addItem(_lbl, _val)
        combo.blockSignals(True)
        if len(modes) == 1:
            combo.setCurrentIndex(max(0, combo.findData(next(iter(modes)))))
        else:
            combo.setCurrentIndex(0)
        combo.blockSignals(False)
        combo.setToolTip("账户级操作方式：修改后本账户全部 %d 只持仓一起生效" % n)
        combo.currentIndexChanged.connect(
            lambda _idx, _g=gi, _cb=combo: self._on_account_mode_changed(_g, _cb))
        self.table.setCellWidget(row, 9, combo)
        self.table.setRowHidden(row, False)

    def _on_account_mode_changed(self, gi, combo):
        val = combo.currentData()
        if not val:
            return
        if not (0 <= gi < len(self.groups)):
            return
        g = self.groups[gi]
        acc = next((str(r.get("account") or "") for r in g["rows"]
                    if r.get("account")), "main")
        codes = [r.get("code") for r in g["rows"] if r.get("code")]
        n = self._persist_account_mode(acc, codes, val)
        if not n:
            QMessageBox.warning(self, "保存失败", "账户 %s 没有可写入的持仓" % acc)
            self.refresh()
            return
        self.setToolTip("账户 %s 全部 %d 只持仓操作方式：%s" % (
            g.get("label") or acc, n, _mode_label(val)))
        QTimer.singleShot(0, self.refresh)

    def _persist_account_mode(self, account, codes, val):
        """账户级操作方式：一次原子写 data/holdings.json 该账户下全部持仓的 mode。

        qmt_live 账户同时写 data/_qmt_live_positions.json（trade_params 读取时合并）。
        """
        import json
        p = tp.HOLDINGS
        data = tp.load_holdings()
        acc = str(account or "main")
        c6 = {str(c)[-6:] for c in (codes or []) if c}
        n = 0
        for h in data:
            if str(h.get("account") or "main") != acc:
                continue
            if c6 and str(h.get("code") or "")[-6:] not in c6:
                continue
            h["mode"] = _norm_mode({"mode": val})
            for _k in ("t_ratio", "no_cut", "add_cap_pct"):
                h.pop(_k, None)
            n += 1
        if n:
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, p)
        if acc == "qmt_live":
            try:
                qp = os.path.join(tp.ROOT, "data", "_qmt_live_positions.json")
                if os.path.isfile(qp):
                    with open(qp, encoding="utf-8") as f:
                        qd = json.load(f) or {}
                    changed = False
                    for pos in (qd.get("positions") or []):
                        if c6 and str(pos.get("code") or pos.get("secid") or "")[-6:] not in c6:
                            continue
                        pos["mode"] = _norm_mode({"mode": val})
                        changed = True
                        n = max(n, 1)
                    if changed:
                        tmp = qp + ".tmp"
                        with open(tmp, "w", encoding="utf-8") as f:
                            json.dump(qd, f, ensure_ascii=False, indent=1)
                        os.replace(tmp, qp)
            except Exception:  # noqa: BLE001
                pass
        return n

    def _fill_stock(self, row, gi, r):
        code = str(r.get("code") or "")
        name = resolve_name(r.get("code"), fallback=r.get("name"))
        amp = self._f(r.get("amp"))
        locked = code[-6:] in self._locked
        note = str(r.get("note") or "")
        _m = _norm_mode(r)
        if _m == "manual":
            note = "手动（不自动交易） · " + note
        elif _m == "un":
            note = "解套（滚动T+小批加仓→回本清仓） · " + note
        elif _m == "swing":
            note = "波段（趋势持有·见顶分批清） · " + note
        _live = bool(r.get("live"))
        _name_s = ("%s(%s)" % (name, code[-6:]) if name else "(%s)" % code[-6:])
        if _live:
            _name_s = "🔴" + _name_s
        _amp_raw = str(r.get("amp") or "").strip()
        _amp_s = ("%.1f" % amp) if amp > 0 else (_amp_raw if _amp_raw in ("无K线", "—") else "—")
        _no_kline = (_amp_raw == "无K线")
        cells = [
            ("  " + _name_s),
            str(r.get("action") or ("无K线数据（补日线后计算）" if _no_kline else "—")),
            "%d股" % int(self._f(r.get("qty"))),
            "%s\n成本%.2f" % (("⚠无实时价" if r.get("rt_error") else ("%.2f" % self._f(r.get("cur")))) if self._f(r.get("cur")) > 0 else "⚠无实时价",
                             self._f(r.get("cost"))),
            ("⚠" if r.get("rt_error") else ("%+.2f%%" % self._f(r.get("pnl")))) if (self._f(r.get("cur")) > 0 and self._f(r.get("cost")) > 0) else "—",
            "无K线" if _no_kline else _amp_s,
            "锁定" if locked else ("无K线" if _no_kline else ("可T" if amp >= 2.0 else "观望")),
            str(r.get("params") or ("无K线数据（QMT/本地未覆盖）" if _no_kline else "—")),
            ("锁定不动 · " + note) if locked else (note or "—"),
        ]
        for c, txt in enumerate(cells):
            it = QTableWidgetItem(txt)
            if c == 4:
                v = self._f(r.get("pnl"))
                it.setForeground(QColor("#C62828" if v > 0 else
                                              ("#1B7A3D" if v < 0 else "#37474F")))
            if locked and c in (0, 6, 8):
                it.setForeground(QColor("#6A1B9A"))
                it.setToolTip("🔒 已锁定：程序不做T、不自动买卖、不参与削仓（点锁定/解锁 可解）")
            self.table.setItem(row, c, it)
        combo = QComboBox()
        for _lbl, _val in _mode_items():
            combo.addItem(_lbl, _val)
        combo.blockSignals(True)
        combo.setCurrentIndex(max(0, combo.findData(_m)))
        combo.blockSignals(False)
        combo.setEnabled(not locked)
        _acc = r.get("account")
        combo.currentIndexChanged.connect(
            lambda _idx, _c=code, _cb=combo, _a=_acc: self._on_mode_combo(_c, _cb, account=_a))
        self.table.setCellWidget(row, 9, combo)
        self._row_owner.append(gi)
        self.table.setRowHidden(row, False)

    # ── 交互 ────────────────────────────────────────────────────────
    def _on_click(self, item):
        """点账户行（非账户名列）→ 折叠/展开下面的股票行（APK 同款，不加三角）。"""
        if item is None:
            return
        row = item.row()
        if row >= len(self._row_owner) or self._row_owner[row] != -1:
            return
        if item.column() == 0:
            return
        gi = sum(1 for x in self._row_owner[:row + 1] if x == -1) - 1
        if 0 <= gi < len(self.groups):
            self.groups[gi]["collapsed"] = not self.groups[gi]["collapsed"]
            self._fill()

    def _on_double(self, item):
        if item is None:
            return
        row = item.row()
        if row >= len(self._row_owner):
            return
        gi = self._row_owner[row]
        if gi == -1:                     # 账户行 → 编辑该账户第一只票（等价 APK「进编辑页」）
            idx = sum(1 for x in self._row_owner[:row + 1] if x == -1) - 1
            if 0 <= idx < len(self.groups) and self.groups[idx]["rows"]:
                self._show_history(self.groups[idx]["label"], self.groups[idx]["codes"])
            return
        # 股票行 → 做T模式双击弹配置框；其他模式仍看历史做T明细
        for g in self.groups:
            for r in g["rows"]:
                if str(r.get("code") or "")[-6:] == str(
                        self.table.item(row, 0).text()).split("(")[-1].rstrip(")"):
                    if str(r.get("mode") or "").strip().lower() == "tt":
                        self._edit_t_profile(code=str(r.get("code"))[-6:])
                    else:
                        self._show_history("%s(%s)" % (resolve_name(r.get("code"), fallback=r.get("name")), str(r.get("code"))[-6:]),
                                           [r.get("code")])
                    return

    def _selected_code(self):
        it = self.table.currentItem()
        if it is None:
            return None
        txt = str(self.table.item(it.row(), 0).text() or "")
        if "(" in txt and txt.endswith(")"):
            return txt[txt.rfind("(") + 1:-1]
        return None

    def _update_toolbar_state(self):
        """2026-12-23：选中票时锁定/实盘按钮文案随状态切换（已锁定→「解锁」，模拟→「切实盘」）。"""
        code = self._selected_code()
        locked = bool(code and code[-6:] in self._locked)
        live = False
        if code:
            try:
                for h in tp.load_holdings():
                    if str(h.get("code") or "")[-6:] == code[-6:]:
                        live = bool(h.get("live"))
                        break
            except Exception:  # noqa: BLE001
                pass
        try:
            self.btn_lock.setText("解锁" if locked else "锁定")
            self.btn_live.setText("切模拟" if live else "切实盘")
        except Exception:  # noqa: BLE001
            pass

    def _add_holding(self):
        """新增持仓（替代旧「账户管理」CSV 文本框；直接写 data/holdings.json）。"""
        holdings = tp.load_holdings()
        dlg = PositionEditDialog(self, item=None,
                                 accounts=list({str(h.get("account") or "main")
                                                for h in holdings}) + ["main"])
        if dlg.exec_() != QDialog.Accepted:
            return
        v = dlg.value()
        if not v["code"]:
            QMessageBox.warning(self, "缺少代码", "请填写股票代码")
            return
        self._save_holding(v, old_code=None)
        self.refresh()

    def _edit_selected(self):
        """编辑持仓：选中股票行直接改；未选中则按代码查找。"""
        code = self._selected_code()
        holdings = tp.load_holdings()
        item = None
        if code:
            for h in holdings:
                if str(h.get("code") or "")[-6:] == code[-6:]:
                    item = h
                    break
        dlg = PositionEditDialog(self, item=item,
                                 accounts=list({str(h.get("account") or "main")
                                                for h in holdings}) + ["main"])
        if code and item is None:
            dlg.ed_code.setText(code)
        if dlg.exec_() != QDialog.Accepted:
            return
        v = dlg.value()
        if not v["code"]:
            QMessageBox.warning(self, "缺少代码", "请填写股票代码")
            return
        self._save_holding(v, old_code=(item or {}).get("code"))
        self.refresh()

    def _toggle_lock(self):
        """锁定/解锁选中持仓（2026-11-14 用户需求：标出哪些持仓不能动）。

        锁定语义（PC 与 APK 统一）：**程序不碰这只** ——
          · `_t_range.batch` 跳过（不出做T计划）；
          · 自动买卖/削仓跳过；
          · 页面上显示 🔒 标记。
        落 `data/holdings.json` 的 `locked`（同时写 `core` 兼容旧字段）。
        """
        import json
        code = self._selected_code()
        if not code:
            QMessageBox.information(self, "先选一只", "请先在表里点一只股票行，再点锁定/解锁")
            return
        p = tp.HOLDINGS
        data = tp.load_holdings()
        hit = None
        for h in data:
            if str(h.get("code") or "")[-6:] == code[-6:]:
                hit = h
                break
        if hit is None:
            QMessageBox.warning(self, "找不到", "持仓里没有 %s" % code)
            return
        newv = not bool(hit.get("locked") or hit.get("core"))
        hit["locked"] = newv
        hit["core"] = newv
        try:
            with open(p, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "保存失败", str(e))
            return
        self.setToolTip("%s %s" % ("已锁定" if newv else "已解锁", code))
        self.refresh()

    def _save_holding(self, v, old_code=None):
        import json
        p = tp.HOLDINGS
        data = tp.load_holdings()
        idx = None
        for i, h in enumerate(data):
            if old_code and str(h.get("code")) == str(old_code):
                idx = i
                break
            if str(h.get("code") or "")[-6:] == v["code"][-6:]:
                idx = i
                break
        rec = {"code": v["code"], "name": v["name"], "qty": v["qty"],
               "avg": v["avg"], "account": v["account"]}
        if v.get("sector"):
            rec["sector"] = v["sector"]
        if v.get("note"):
            rec["note"] = v["note"]
        # 2026-12-19 用户口径：逐票操作方式 做T/解套/波段；旧 t_ratio/no_cut/add_cap_pct 清理
        rec["mode"] = _norm_mode(v)
        # 2026-11-14：锁定标记必须**双向**写（否则取消勾选后旧值还在）
        rec["locked"] = bool(v.get("locked") or v.get("core"))
        rec["core"] = bool(v.get("locked") or v.get("core"))
        # 2026-12-21：逐票实盘/模拟只由工具栏「实盘/模拟」一处切换；编辑保存时保留原值
        if "live" in v:
            rec["live"] = bool(v["live"])
        elif idx is not None and "live" in data[idx]:
            rec["live"] = bool(data[idx].get("live"))
        if idx is None:
            data.append(rec)
        else:
            merged = dict(data[idx])
            merged.update(rec)
            for _k in ("t_ratio", "no_cut", "add_cap_pct"):
                merged.pop(_k, None)
            data[idx] = merged
        try:
            with open(p, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            self.setToolTip("已保存 %s → %s" % (v["code"], p))
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "保存失败", str(e))

    def _edit_t_profile(self, code=None):
        """个股专属做T参数对话框（读写 data/t_stock_profiles.json）。

        mode=做T 的股票双击直接弹出；允许手设 spread/lot/rebuy/window/dir_bias，
        回测最佳时段/差价由回测该股得出（只读展示，可一键应用）。
        """
        code = code or self._selected_code()
        if not code:
            QMessageBox.information(self, "先选一只", "请先在表里点一只股票行")
            return
        code = str(code)[-6:]
        try:
            from t import stock_t_profile as STP
            prof = STP.profile(code)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "参数库不可用", str(e)[:120])
            return
        d = QDialog(self); d.setWindowTitle("做T参数 · %s %s" % (code, prof.get("dynamic", {}).get("bench") or ""))
        form = QFormLayout(d)
        ed = {}
        ed["spread"] = QDoubleSpinBox(); ed["spread"].setRange(0, 100); ed["spread"].setDecimals(3)
        ed["spread"].setValue(float(prof.get("spread") or prof.get("dynamic", {}).get("best_spread") or 0.01))
        form.addRow("最小差价(元，0=自动)", ed["spread"])
        ed["lot"] = QSpinBox(); ed["lot"].setRange(0, 10000000); ed["lot"].setSingleStep(100)
        ed["lot"].setValue(int(prof.get("lot") or 0))
        form.addRow("每次股数(0=按持仓比例)", ed["lot"])
        ed["rebuy"] = QComboBox(); ed["rebuy"].addItems(["auto(按趋势)", "always(必买回)", "never(高抛减仓)"])
        ed["rebuy"].setCurrentIndex({"auto": 0, "always": 1, "never": 2}.get(prof.get("rebuy", "auto"), 0))
        form.addRow("买回策略", ed["rebuy"])
        ed["dir_bias"] = QComboBox(); ed["dir_bias"].addItems(["auto", "rts(先卖)", "tbuy(先买)"])
        ed["dir_bias"].setCurrentIndex({"auto": 0, "rts": 1, "tbuy": 2}.get(prof.get("dir_bias", "auto"), 0))
        form.addRow("方向偏置", ed["dir_bias"])
        ed["enabled"] = QCheckBox(); ed["enabled"].setChecked(bool(prof.get("enabled", True)))
        form.addRow("启用做T", ed["enabled"])
        dyn = prof.get("dynamic", {})
        bt_lbl = QLabel("回测最佳：点「回测」按该股近120日算最优差价/时段")
        form.addRow("回测参考(只读)", bt_lbl)
        btn_bt = QPushButton("🔬 回测该股最佳参数")
        def _do_bt():
            try:
                from t import stock_t_profile as STP
                res = STP.backtest_best(code, lot=max(1000, int(ed["lot"].value() or 20000)))
                if res.get("error"):
                    bt_lbl.setText(res["error"]); return
                bt_lbl.setText("最优差价 %.3f元｜完成率 %.1f%%｜120日净利 %.0f元（时段参考 09:30-10:30冲高 / 13:00-14:00回落）"
                               % (res["spread"], res["hit_rate_pct"], res["profit_120d"]))
                bt_lbl.setProperty("bt_spread", res["spread"])
            except Exception as e:  # noqa: BLE001
                bt_lbl.setText("回测失败: %s" % str(e)[:80])
        btn_bt.clicked.connect(_do_bt)
        form.addRow(btn_bt)
        form.addRow(QLabel("动态：振幅%.2f%%｜趋势%s｜关联%s｜最优差价%.3f元" % (
            float(dyn.get("amp_med") or 0), dyn.get("trend") or "—",
            dyn.get("bench") or "—", float(dyn.get("best_spread") or 0))))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(d.accept); bb.rejected.connect(d.reject); form.addRow(bb)
        _do_bt()   # 打开即先算一次回测参考
        if d.exec_() != QDialog.Accepted:
            return
        patch = {
            "spread": (ed["spread"].value() or None),
            "lot": (ed["lot"].value() or None),
            "rebuy": ["auto", "always", "never"][ed["rebuy"].currentIndex()],
            "dir_bias": ["auto", "rts", "tbuy"][ed["dir_bias"].currentIndex()],
            "enabled": ed["enabled"].isChecked(),
        }
        STP.update(code, patch)
        self.setToolTip("%s 做T参数已保存" % code)

    def _show_history(self, label, codes):
        """双击账户行 → 弹出该账户历史做T记录（与 APK 点「成功率」弹历史一致）。"""
        lines = []
        win = tot = 0
        try:
            for c in codes:
                recs = tp.trade_records(c)
                for rr in recs:
                    if rr.get("status") != "CLOSED":
                        continue
                    pf = rr.get("profit") or rr.get("pnl") or 0
                    tot += 1
                    if (pf or 0) > 0:
                        win += 1
                    lines.append("%s %s(%s) %s %s股@%s → 配对%s 盈亏%+.2f"
                                 % (rr.get("tradeDate") or rr.get("date") or "",
                                    rr.get("stockName") or "", str(c)[-6:],
                                    rr.get("tradeType") or "T",
                                    rr.get("quantity") or "", rr.get("price") or "",
                                    rr.get("pairedPrice") or "", pf or 0))
        except Exception as e:  # noqa: BLE001
            lines.append("（读取失败: %s）" % e)
        rate = ("%.0f%%(n=%d)" % (win * 100.0 / tot, tot)) if tot >= 3 else ("样本不足(n=%d)" % tot) if tot else "—"
        box = QMessageBox(self)
        box.setWindowTitle("%s · 做T成功率明细" % label)
        box.setText("%s：已配对 %d 笔，盈利 %d 笔，做T成功率 %s" % (label, tot, win, rate))
        box.setDetailedText("\n".join(lines[:300]) if lines else "（暂无已配对记录）")
        box.exec_()

    def _goto_manage(self):
        if callable(self._on_goto_manage):
            self._on_goto_manage()

    def _open_eval(self):
        if callable(self._on_open_eval):
            self._on_open_eval()
        else:
            try:
                QMessageBox.information(self, "买卖评估", "买卖评估入口未接入")
            except Exception:  # noqa: BLE001
                pass


class AccountManageTab(QWidget):
    """账户管理（对应 APK 账户管理 tab）：编辑 holdings.csv。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._init_ui()
        self._load()

    def _init_ui(self):
        root = QVBoxLayout(self)
        hint = QLabel("每行一条持仓，格式：代码,数量,成本价[,买入日期YYYY-MM-DD][,名称]\n"
                      "示例：sh600519,100,1500.00,2026-01-15,贵州茅台")
        hint.setStyleSheet("color:#888;")
        root.addWidget(hint)
        self.edit = QTextEdit()
        root.addWidget(self.edit, 1)
        self.status = QLabel("")
        root.addWidget(self.status)
        row = QHBoxLayout()
        self.btn_save = QPushButton("💾 保存")
        self.btn_save.setFixedWidth(90)
        self.btn_save.clicked.connect(self.save)
        row.addWidget(self.btn_save)
        row.addStretch()
        root.addLayout(row)

    def _load(self):
        p = app_path("holdings.csv")
        if os.path.exists(p):
            try:
                with open(p, encoding="utf-8-sig") as fh:
                    self.edit.setPlainText(fh.read())
            except Exception as e:  # noqa: BLE001
                self.status.setText("读取失败: %s" % e)
        else:
            self.edit.setPlainText("")

    def save(self):
        p = app_path("holdings.csv")
        text = self.edit.toPlainText()
        try:
            with open(p, "w", encoding="utf-8-sig") as fh:
                fh.write(text)
            self.status.setText("已保存到 %s" % p)
            QMessageBox.information(self, "已保存", "已写入 %s" % p)
        except Exception as e:  # noqa: BLE001
            self.status.setText("保存失败: %s" % e)
            QMessageBox.warning(self, "保存失败", str(e))


class WatchlistTab(QWidget):
    """观察池（2026-11-14 用户需求）。

    用户原话：「exe UI 能不能加入哪些持仓股票不能动，可以添加观察哪些股票么？
    因为有时候拿到比较准的信息，需要 exe/apk 观察合适的时机买入。」

    与持仓的区别：持仓=已买（做T/解套/削仓），观察池=**还没买**，只回答「现在能不能买」。
    数据 `data/picks/watchlist.json`，逻辑与 CLI 共用 `smalltools/holding/watchlist.py`（不复制一份算法）。
    档位与做T计划**同源**：`_t_range.predict_range`（20日振幅中位 + 上行占比，无未来函数），
    所以这里显示的低吸区 = 做T计划里的低吸区。
    """

    HEAD = ["代码", "名称", "现价", "低吸区", "高抛区", "振幅%", "结论/建议", "备注"]
    WIDTH = [70, 90, 70, 70, 70, 60, 320, 190]

    def __init__(self, parent=None, auto_refresh=False):
        super().__init__(parent)
        self._loaded = False
        self.rows = []
        self._init_ui()
        # 2026-12-22：exe 不自动刷新（点「刷新行情」再执行）
        if auto_refresh:
            self.refresh()

    def _init_ui(self):
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.btn_refresh = QPushButton("刷新行情")
        self.btn_refresh.setFixedWidth(90)
        self.btn_refresh.clicked.connect(self.refresh)
        top.addWidget(self.btn_refresh)
        self.btn_add = QPushButton("＋ 添加观察")
        self.btn_add.setFixedWidth(110)
        self.btn_add.clicked.connect(self._add)
        top.addWidget(self.btn_add)
        self.btn_del = QPushButton("－ 移除")
        self.btn_del.setFixedWidth(80)
        self.btn_del.clicked.connect(self._del)
        top.addWidget(self.btn_del)
        self.lbl = QLabel("观察池 = 看好但还没买的票；进低吸区才提示买（与做T计划同口径）")
        self.lbl.setStyleSheet("color:#546E7A;font-size:15px;")
        top.addWidget(self.lbl)
        top.addStretch()
        root.addLayout(top)

        self.table = QTableWidget(0, len(self.HEAD))
        self.table.setHorizontalHeaderLabels(self.HEAD)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        for i, w in enumerate(self.WIDTH):
            self.table.setColumnWidth(i, w)
        root.addWidget(self.table)

    def ensure_loaded(self):
        """2026-12-22 手动刷新制：不再自动加载。"""
        return

    def refresh(self):
        self._loaded = True
        try:
            from holding import watchlist as WL 
            self.rows = WL.status()
        except Exception as e:  # noqa: BLE001
            self.rows = []
            self.lbl.setText("观察池读取失败: %s" % str(e)[-200:])
        self._fill()

    def _fill(self):
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            def f(v):
                return ("%.2f" % v) if isinstance(v, (int, float)) and v else "—"
            cells = [r.get("code") or "", resolve_name(r.get("code"), fallback=r.get("name")), f(r.get("price")),
                     f(r.get("low")), f(r.get("high")),
                     ("%.2f" % r["amp_pct"]) if r.get("amp_pct") else "—",
                     r.get("advice") or "", r.get("note") or ""]
            for c, txt in enumerate(cells):
                it = QTableWidgetItem(str(txt))
                if c == 6:
                    zone = r.get("zone") or ""
                    if zone in ("低吸区", "到手价"):
                        it.setForeground(QColor("#1B7A3D"))
                        it.setBackground(QColor("#E8F5E9"))
                    elif zone == "高抛区":
                        it.setForeground(QColor("#C62828"))
                    elif zone == "接近":
                        it.setForeground(QColor("#EF6C00"))
                    elif zone in ("无线上", "无数据", "无现价"):
                        it.setForeground(QColor("#78909C"))
                self.table.setItem(i, c, it)
        if not self.rows:
            self.lbl.setText("观察池为空 —— 点「＋ 添加观察」把想等时机的票放进来")

    def _add(self):
        code, ok = QInputDialog.getText(self, "添加观察票", "代码（6位，可带 sh/sz）：")
        if not ok or not code.strip():
            return
        note, ok2 = QInputDialog.getText(self, "备注", "想什么价位买 / 为什么看好（可空）：")
        target, ok3 = QInputDialog.getDouble(
            self, "目标买入价", "低于此价时提示「到手价」（0 = 不设）：", 0.0, 0.0, 100000.0, 2)
        try:
            from holding import watchlist as WL 
            WL.add(code.strip(), note=note.strip() if ok2 else "",
                   target_low=(target if ok3 and target > 0 else None), source="exe")
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "添加失败", str(e))
            return
        self.refresh()

    def _del(self):
        it = self.table.currentItem()
        if it is None:
            QMessageBox.information(self, "先选一只", "请先点一行再移除")
            return
        code = self.table.item(it.row(), 0).text()
        try:
            from holding import watchlist as WL 
            WL.remove(code)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "移除失败", str(e))
            return
        self.refresh()


class HoldingsMergedTab(QTabWidget):
    """合并持仓页（PyQt 镜像 APK HoldingsMergedFragment）：账户 / 做T / 解套 / 通知。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lazy_done = set()
        self._eval_factory = None
        self._eval_widget = None
        self._manage_dlg = None
        self._eval_dlg = None
        self._init_ui()
        # 2026-12-22 用户口径：exe 页面不自动刷新/不自动加载；所有子页只显示提示，点各自「刷新」再执行。

    def set_eval_factory(self, fn):
        """注入「买卖评估」页面工厂（主窗口的 _build_holding_tab），点按钮弹对话框。"""
        self._eval_factory = fn

    def _init_ui(self):
        # 账户概览（本地数据，进入自动显示；右上角统一刷新）
        self.overview = AccountOverviewTab(auto_refresh=False, show_refresh=False)
        self.addTab(self.overview, "账户")

        # 做T / 波段 / 解套（需要算法计算，手动点右上角「🔄 刷新」再执行）
        from ui.gui.trade_tab import TradeWorkbenchTab
        self.tt_tab = TradeWorkbenchTab(mode="tt", auto_refresh=False, show_refresh=False)
        self.swing_tab = TradeWorkbenchTab(mode="swing", auto_refresh=False, show_refresh=False)
        self.un_tab = TradeWorkbenchTab(mode="un", auto_refresh=False, show_refresh=False)
        self.addTab(self.tt_tab, "做T")
        self.addTab(self.swing_tab, "波段")
        self.addTab(self.un_tab, "解套")

        # 通知（本地 notify_history.jsonl，进入自动显示）
        from ui.gui.notification_tab import NotificationPanelTab
        self.notify_tab = NotificationPanelTab(show_refresh=False)
        self.addTab(self.notify_tab, "通知")

        # 做T巡诊（本地台账+分片，进入自动显示）
        try:
            from ui.gui.apk_layout import LazyTab
            from ui.gui.t_patrol_tab import TPatrolTab
            self.t_patrol_tab = LazyTab(lambda: TPatrolTab(show_refresh=False), "做T巡诊")
            self.addTab(self.t_patrol_tab, "做T巡诊")
        except Exception as _e:  # noqa: BLE001
            print("[holdings] 做T巡诊 tab 加载失败: %s" % _e)

        # 2026-12-22 用户口径：刷新控件放页面右上角，与子页签同一水平线。
        self.corner_refresh = QPushButton("🔄 刷新")
        self.corner_refresh.setToolTip("刷新当前子页（账户/通知/做T巡诊为本地数据；做T/波段/解套需要算法计算）")
        self.corner_refresh.clicked.connect(self._refresh_current)
        self.setCornerWidget(self.corner_refresh, Qt.TopRightCorner)
        self.currentChanged.connect(self._on_tab_changed)

        # 2026-12-13 用户口径：APK 合并持仓只有 账户/做T/解套/通知（HoldingsMergedFragment
        # TITLES 四子页），没有「观察池」页 → PC 同步删除，保持两端一致。

        # 2026-12-23：「账户」按钮改为「＋ 新增持仓」（直接写 holdings.json）；旧 CSV 账户管理弹窗废弃
        self.overview._on_open_eval = self._show_eval_dialog

    def _show_eval_dialog(self):
        """买卖评估：模态单实例（重复点击不会叠窗/卡死；评估默认当前持仓账户）。"""
        try:
            if self._eval_dlg is not None:
                self._eval_dlg.raise_()
                return
            if self._eval_widget is None:
                if callable(self._eval_factory):
                    self._eval_widget = self._eval_factory()
                else:
                    self._eval_widget = QLabel("买卖评估页面不可用")
            dlg = QDialog(self)
            dlg.setWindowTitle("买卖评估")
            dlg.resize(980, 620)
            dlg.setModal(True)
            lay = QVBoxLayout(dlg)
            lay.setContentsMargins(6, 6, 6, 6)
            if self._eval_widget.parent() is not None:
                self._eval_widget.setParent(None)
            lay.addWidget(self._eval_widget)
            self._eval_dlg = dlg
            try:
                dlg.exec_()
            finally:
                self._eval_dlg = None
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "买卖评估", str(e))

    def _ensure(self, w):
        if w is None or id(w) in self._lazy_done:
            return
        self._lazy_done.add(id(w))
        fn = getattr(w, "ensure_loaded", None)
        if callable(fn):
            fn()

    def _invalidate_trade_tabs(self):
        """改 mode 后清掉算法页缓存与已加载标记，切页即按新口径重算。"""
        try:
            from ui.gui import trade_tab as TT
            TT._BUNDLE_CACHE.clear()
        except Exception:  # noqa: BLE001
            pass
        for w in (getattr(self, "tt_tab", None), getattr(self, "swing_tab", None),
                  getattr(self, "un_tab", None)):
            if w is None:
                continue
            w._loaded = False
            w._last_auto_ts = 0.0

    def _on_tab_changed(self, idx):
        """本地子页进入即刷新；做T/波段/解套为算法页，保持手动刷新。"""
        w = self.widget(idx)
        if w in (self.overview, self.notify_tab):
            try:
                w.refresh()
            except Exception:  # noqa: BLE001
                pass

    def _refresh_current(self):
        w = self.currentWidget()
        if w is None:
            return
        try:
            fn = getattr(w, "refresh", None)
            if callable(fn):
                fn()
        except Exception as e:  # noqa: BLE001
            print("[holdings] 刷新失败: %s" % e)

    def refresh_all(self):
        for w in (self.overview, self.tt_tab, self.swing_tab, self.un_tab, self.notify_tab):
            try:
                if hasattr(w, "_loaded"):
                    w._loaded = True
                w.refresh()
            except Exception:  # noqa: BLE001
                pass
