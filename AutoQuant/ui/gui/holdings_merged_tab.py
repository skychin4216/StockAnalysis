# -*- coding: utf-8 -*-
"""合并持仓页（PyQt 镜像 APK HoldingsMergedFragment）。

APK 对应实现：com.chin.stockanalysis.strategy.trade.HoldingsMergedFragment
  （2026-12-27：账户 / 做T / 波段 / 解套 / 通知 五个子 Tab；做T巡诊并入「做T」二级切换；账户管理页已删除，
   增删改并入「账户」工具条/对话框；买卖评估入口在「账户」工具条）。

本页把 PyQt 既有的 做T/解套工作台 + 账户概览 + 通知面板 收敛为一个 QTabWidget：
  - 账户    ：账户概览（账户名 / 持仓数 / 成功率），双击账户行弹历史做T记录
  - 做T    ：复用 TradeWorkbenchTab(mode="tt")
  - 解套    ：复用 TradeWorkbenchTab(mode="un")
  - 通知    ：NotificationPanelTab（读 data/notify_history.jsonl）
「账户管理」「买卖评估」保留为「账户」工具条弹出的对话框，不再占独立 Tab。

计算口径全部复用 smalltools/trade/trade_params.py（与 APK TradeTechExtras / localTRange 同口径）。
"""
import json
import os
import sys
import time

from PyQt5.QtCore import Qt, QTimer, QTime, QThread, pyqtSignal
from PyQt5.QtGui import QFont, QColor
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QStackedLayout, QTabWidget, QTableWidget,
    QTableWidgetItem, QPushButton, QHeaderView, QMessageBox, QTextEdit, QLabel,
    QDialog, QFormLayout, QLineEdit, QDoubleSpinBox, QSpinBox, QCheckBox,
    QDialogButtonBox, QComboBox, QInputDialog, QGroupBox, QMenu, QTimeEdit,
    QScrollArea, QSizePolicy, QRadioButton, QButtonGroup, QApplication,
)

# 2026-12-15：持仓页自动刷新间隔（毫秒）。只在本页可见时计时器才跑。
AUTO_REFRESH_MS = 30000


class _RadioGroup(QWidget):
    """单行互斥单选组，兼容 QComboBox 的索引接口（addItem/setCurrentIndex/currentIndex/findData/currentIndexChanged）。"""
    currentIndexChanged = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(10)
        self._items = []
        self._btns = []
        self._bg = QButtonGroup(self)
        self._bg.setExclusive(True)
        self._bg.buttonClicked.connect(self._on_clicked)
        self._last = -1

    def addItem(self, text, userData=None):
        idx = len(self._btns)
        b = QRadioButton(text)
        self._bg.addButton(b, idx)
        self._lay.addWidget(b)
        self._btns.append(b)
        self._items.append(userData)
        if idx == 0:
            b.setChecked(True)
            self._last = 0
        return idx

    def addItems(self, texts):
        for t in texts:
            self.addItem(t)

    def _on_clicked(self, b):
        idx = self._bg.id(b)
        if idx >= 0 and idx != self._last:
            self._last = idx
            self.currentIndexChanged.emit(idx)

    def setCurrentIndex(self, i):
        if 0 <= i < len(self._btns):
            self._btns[i].setChecked(True)
            if i != self._last:
                self._last = i
                self.currentIndexChanged.emit(i)

    def currentIndex(self):
        return self._bg.checkedId()

    def currentData(self):
        i = self.currentIndex()
        return self._items[i] if 0 <= i < len(self._items) else None

    def findData(self, data):
        for i, d in enumerate(self._items):
            if d == data:
                return i
        return -1

    def setToolTip(self, tip):
        super().setToolTip(tip)
        for b in self._btns:
            b.setToolTip(tip)


def _field_row(pairs, label_w=88, field_w=104):
    """同一分区多行「标签 + 输入」严格上下对齐。"""
    row = QHBoxLayout()
    row.setSpacing(8)
    for lbl, w in pairs:
        lb = QLabel(lbl)
        lb.setFixedWidth(label_w)
        lb.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(lb)
        row.addWidget(w)
        try:
            w.setFixedWidth(field_w)
        except Exception:  # noqa: BLE001
            pass
    row.addStretch(1)
    return row


# 2026-12-25：持仓导出未变化时不重复 sync（避免每次切页都读/合并/名称查询）
EXPORT_SYNC_STATE = {"mtime": None}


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
                try:
                    _mt = os.path.getmtime(_QL.EXPORT)
                except OSError:
                    _mt = None
                if _mt is not None and EXPORT_SYNC_STATE.get("mtime") != _mt:
                    _QL.sync_from_export()
                    EXPORT_SYNC_STATE["mtime"] = _mt
                _QL.merge_into_view()
            except Exception:  # noqa: BLE001  QMT 未登录/桥文件缺失时静默用现有持仓
                pass
            store = tp.load_store_slim(tp.needed_codes())
            rows = tp.build_rows(False, store, include_paper=True)  # QMT实盘 + paper模拟盘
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
        self.setWindowFlags(self.windowFlags() | Qt.WindowMinimizeButtonHint | Qt.WindowMaximizeButtonHint)
        self.setSizeGripEnabled(True)
        self.setMinimumSize(420, 360)
        self.resize(560, 460)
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
        # 2026-12-24 用户口径：清仓上限价/比例在编辑持仓弹窗里逐票设置，代码不硬编码目标价
        self.sp_cap_price = QDoubleSpinBox()
        self.sp_cap_price.setDecimals(3)
        self.sp_cap_price.setRange(0.0, 100000.0)
        self.sp_cap_price.setValue(float(item.get("exit_cap_price") or 0))
        self.sp_cap_price.setSuffix(" 元(0=不启用)")
        self.sp_cap_ratio = QDoubleSpinBox()
        self.sp_cap_ratio.setDecimals(0)
        self.sp_cap_ratio.setRange(0.0, 100.0)
        self.sp_cap_ratio.setValue(float(item.get("exit_cap_ratio") or 90))
        self.sp_cap_ratio.setSuffix("%")
        form.addRow("代码", self.ed_code)
        form.addRow("名称", self.ed_name)
        form.addRow("数量", self.sp_qty)
        form.addRow("成本价", self.sp_cost)
        form.addRow("账户", self.cb_acc)
        form.addRow("板块", self.ed_sector)
        form.addRow("备注", self.ed_note)
        form.addRow("操作方式", self.cb_mode)
        form.addRow("清仓上限价", self.sp_cap_price)
        form.addRow("触发卖出比例", self.sp_cap_ratio)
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
                "exit_cap_price": round(self.sp_cap_price.value(), 3),
                "exit_cap_ratio": round(self.sp_cap_ratio.value(), 1),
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


def load_stock_snaps(code6, bars=260):
    """读个股 + 上证日线（按票分片，缺票返回空）。"""
    snaps, idx = [], []
    try:
        from kline import kline_store as KS
        full = str(code6)[-6:]
        full = full + (".SH" if full[0] in "569" else ".SZ")
        st = KS.load_store_for([full], bars=bars) or {}
        for k, v in st.items():
            if "".join(ch for ch in str(k) if ch.isdigit())[-6:] == str(code6)[-6:]:
                snaps = (v or {}).get("snaps") or []
                break
        st2 = KS.load_store_for(["sh000001"], bars=bars) or {}
        for k, v in st2.items():
            if "".join(ch for ch in str(k) if ch.isdigit())[-6:] == "000001":
                idx = (v or {}).get("snaps") or []
                break
    except Exception:  # noqa: BLE001
        pass
    return snaps, idx


def profile_plan_map(code6):
    """读 data/t_plans/*.json → {asof_date: plan_entry}（仅该票有效计划）。"""
    out = {}
    try:
        pdir = os.path.join(tp.ROOT, "data", "t_plans")
        files = sorted(
            [f for f in os.listdir(pdir) if f.endswith(".json") and f[:2] == "20"],
            reverse=True)[:60] if os.path.isdir(pdir) else []
    except Exception:  # noqa: BLE001
        return out
    for fn in files:
        try:
            doc = json.load(open(os.path.join(pdir, fn), encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            continue
        pl = doc.get("plans") or {}
        e = pl.get(code6)
        if not e:
            for k, v in pl.items():
                if str(k)[-6:] == str(code6)[-6:]:
                    e = v
                    break
        if not isinstance(e, dict) or e.get("error"):
            continue
        if not (e.get("pred_low") and e.get("pred_high")):
            continue
        asof = str(e.get("asof") or fn[:10])[:10]
        out.setdefault(asof, e)
    return out


def profile_today_context(code6):
    """当天预测区间 + 大盘/个股走势 + 近8个交易日回溯（无未来函数）。"""
    code6 = str(code6)[-6:]
    snaps, idx_snaps = load_stock_snaps(code6)
    plan_map = profile_plan_map(code6)
    base_date = str((snaps[-1] if snaps else {}).get("date") or "")[:10]
    try:
        from t import t_range as TR
    except Exception:  # noqa: BLE001
        TR = None
    pred, pred_src = {}, "无"
    if base_date and plan_map.get(base_date):
        pred = dict(plan_map[base_date])
        pred_src = "T-1计划(%s)" % base_date
    elif TR is not None and snaps:
        try:
            r = TR.predict_range(snaps) or {}
            if r:
                pred = dict(r)
                if pred.get("pred_low") and pred.get("pred_high"):
                    try:
                        t = TR.tiers({"pred_low": pred["pred_low"], "pred_high": pred["pred_high"]})
                        pred.update(t)
                    except Exception:  # noqa: BLE001
                        pass
                pred_src = "本机预测"
        except Exception:  # noqa: BLE001
            pass
    # 大盘走势（上证）
    mkt = {}
    try:
        from market import market_env as ME
        mkt = dict(ME.state3(idx_snaps) or {})
        if idx_snaps:
            c = float(idx_snaps[-1].get("close") or 0)
            pc = float(idx_snaps[-2].get("close") or 0) if len(idx_snaps) > 1 else 0
            mkt["close"] = c
            mkt["chg1"] = ((c / pc - 1) * 100.0) if pc else None
    except Exception:  # noqa: BLE001
        pass
    # 个股走势
    stock = {}
    try:
        from t import t_position as TPOS
        stock = dict(TPOS.trend_of(snaps) or {})
        if snaps:
            c = float(snaps[-1].get("close") or 0)
            pc = float(snaps[-2].get("close") or 0) if len(snaps) > 1 else 0
            stock["close"] = c
            stock["chg1"] = ((c / pc - 1) * 100.0) if pc else None
    except Exception:  # noqa: BLE001
        pass
    # 历史回溯：近 8 个交易日预测区间 vs 实际高低收 + 大盘/个股当日
    hist = []
    for i in range(max(1, len(snaps) - 8), len(snaps)):
        bar, prev = snaps[i], snaps[i - 1]
        d = str(bar.get("date") or "")[:10]
        pv = str(prev.get("date") or "")[:10]
        pe = plan_map.get(pv)
        if pe:
            plo, phi, psrc = float(pe.get("pred_low") or 0), float(pe.get("pred_high") or 0), "T-1计划"
        elif TR is not None:
            try:
                r2 = TR.predict_range(snaps[:i]) or {}
                plo, phi, psrc = float(r2.get("pred_low") or 0), float(r2.get("pred_high") or 0), "本机预测"
            except Exception:  # noqa: BLE001
                plo = phi = 0.0
                psrc = "—"
        else:
            plo = phi = 0.0
            psrc = "—"
        o, h, l, c = [float(bar.get(k) or 0) for k in ("open", "high", "low", "close")]
        prevc = float(prev.get("close") or 0)
        chg = ((c / prevc - 1) * 100.0) if prevc else None
        try:
            from t import t_position as TPOS
            tr = TPOS.trend_of(snaps[:i + 1]).get("trend")
        except Exception:  # noqa: BLE001
            tr = None
        mkt_chg, mkt_lbl = None, ""
        try:
            for j in range(len(idx_snaps) - 1, 0, -1):
                if str(idx_snaps[j].get("date") or "")[:10] == d:
                    ic, ip = float(idx_snaps[j].get("close") or 0), float(idx_snaps[j - 1].get("close") or 0)
                    mkt_chg = ((ic / ip - 1) * 100.0) if ip else None
                    from market import market_env as ME
                    mkt_lbl = ME.state3(idx_snaps[:j + 1]).get("label") or ""
                    break
        except Exception:  # noqa: BLE001
            pass
        hist.append({"date": d, "pred_low": plo, "pred_high": phi, "pred_src": psrc,
                     "open": o, "high": h, "low": l, "close": c, "chg": chg,
                     "hit_low": bool(plo and l <= plo), "hit_high": bool(phi and h >= phi),
                     "trend": tr or "—", "mkt_chg": mkt_chg, "mkt_lbl": mkt_lbl})
    hist.reverse()
    # 2026-12-27：开盘后修正区间（T-1 区间是昨收视角，低开/高开必须按实时价+缺口重算）
    live, realtime = {}, {}
    if TR is not None and pred and float(pred.get("amp_pct") or 0) > 0:
        prev_close = float((snaps[-1] if snaps else {}).get("close") or 0)
        rt_px, now_open = 0.0, 0.0
        try:
            _mp = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
                os.path.dirname(os.path.abspath(__file__))))), "data", "qmt_bridge", "minute_export.json")
            _bm = (json.load(open(_mp, encoding="utf-8")).get("bars") or {})
            _bs = _bm.get(code6 + ".SH") or _bm.get("sh" + code6) or _bm.get(code6) or []
            if _bs:
                _d = str(_bs[0].get("t") or "")[:8]
                now_open = float(_bs[0].get("o") or 0)
                rt_px = float(_bs[-1].get("c") or 0)
                realtime["minute_date"] = _d
                realtime["first_bars"] = _bs[:5]
        except Exception:  # noqa: BLE001
            pass
        rt_px = rt_px or prev_close
        realtime.update({"price": rt_px, "open": now_open, "prev_close": prev_close,
                         "gap_pct": (((now_open or rt_px) / prev_close - 1) * 100.0) if prev_close else 0.0})
        try:
            live = TR.live_tiers(pred, rt_px, label=mkt.get("label") or "中线",
                                 prev_close=prev_close, now_open=(now_open or None)) or {}
        except Exception:  # noqa: BLE001
            live = {}
    # 2026-12-28 §276：低开/平开/高开三情景区间与概率；盘中按首根K线优化
    scenario = {}
    try:
        from t import t_scenario as SC
        scenario = SC.predict(code6) or {}
        if (not scenario.get("error") and realtime.get("minute_date") == time.strftime("%Y%m%d")
                and "09:30" <= time.strftime("%H:%M") <= "10:00"):
            _fb = realtime.get("first_bars") or []
            if _fb:
                _fh = max(float(x.get("h") or 0) for x in _fb[:5]) or None
                _fl = min(float(x.get("l") or 0) for x in _fb[:5]) or None
                _fc = float(_fb[min(4, len(_fb) - 1)].get("c") or 0) or None
                scenario = SC.refine_open(
                    scenario, now_open or rt_px, first_high=_fh, first_low=_fl,
                    first_close=_fc, bench_gap_pct=mkt.get("chg1"))
    except Exception:  # noqa: BLE001
        scenario = {}
    return {"code": code6, "base_date": base_date, "pred": pred, "pred_src": pred_src,
            "live": live, "realtime": realtime, "scenario": scenario,
            "market": mkt, "stock": stock, "history": hist}


def _fmt_pct(v, nd=2):
    return "—" if v is None else ("%+." + str(nd) + "f%%") % float(v)


def _abandon_cfg_path():
    try:
        from qmt import qmt_order_monitor as QM
        return QM.CONFIG_PATH
    except Exception:  # noqa: BLE001
        return os.path.normpath(os.path.join(_HERE, "..", "..", "..", "data", "qmt_order_monitor.json"))


def _holding_op_mode(code6):
    """读单票操作方式（单一事实源 data/holdings.json 的 mode）。"""
    c6 = str(code6 or "")[-6:]
    try:
        for h in tp.load_holdings():
            if str(h.get("code") or "")[-6:] == c6:
                return _norm_mode(h)
    except Exception:  # noqa: BLE001
        pass
    return "manual"


def _save_holding_op_mode(code6, mode, extra=None):
    """写单票操作方式与模式专属参数（原子写 data/holdings.json）。"""
    c6 = str(code6 or "")[-6:]
    if not c6 or mode not in ("manual", "tt", "un", "swing"):
        return 0
    data = tp.load_holdings()
    n = 0
    for h in data:
        if str(h.get("code") or "")[-6:] != c6:
            continue
        h["mode"] = mode
        if extra:
            for k, v in extra.items():
                if v is None:
                    h.pop(k, None)
                else:
                    h[k] = v
        n += 1
    if n:
        tmp = tp.HOLDINGS + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, tp.HOLDINGS)
    return n


def load_full_roll_abandon_cfg(code6):
    """读单票满仓滚动放弃买回配置（data/qmt_order_monitor.json.full_roll_abandon_by_code）。"""
    c6 = str(code6 or "")[-6:]
    try:
        with open(_abandon_cfg_path(), encoding="utf-8") as f:
            doc = json.load(f)
        return dict(((doc.get("full_roll_abandon_by_code") or {}).get(c6) or {}))
    except Exception:  # noqa: BLE001
        return {}


def save_full_roll_abandon_cfg(code6, patch):
    """写单票满仓滚动放弃买回配置（不影响其它票与全局默认关）。"""
    c6 = str(code6 or "")[-6:]
    if not c6:
        return
    path = _abandon_cfg_path()
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        if not isinstance(doc, dict):
            doc = {}
    except Exception:  # noqa: BLE001
        doc = {}
    by = doc.setdefault("full_roll_abandon_by_code", {})
    row = dict(by.get(c6) or {})
    row.update(patch)
    by[c6] = row
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _full_code(code):
    """裸码/全码 → 带市场前缀全码（sh/sz/bj）。"""
    c = str(code or "").strip().lower()
    if not c:
        return ""
    c6 = c[-6:]
    if c[:2] in ("sh", "sz", "bj"):
        return c[:2] + c6
    return ("sh" if c6[:1] in ("5", "6", "9") else "sz") + c6


def open_holding_auto_order_dialog(parent, code, name=""):
    """持仓右键「选股自动单」：给该票创建/编辑单票条件单（写 auto_jobs.json）。

    两层语义：
      · 持仓操作方式（_holdings.json 的 mode: manual/tt/un/swing）管「持仓页自动买卖」；
      · 选股自动单（auto_jobs.json 的 task）管「自动交易页条件单」，两者独立，可按需同步切换。
    """
    from ui import auto_jobs as AJ
    sym = _full_code(code)
    c6 = sym[-6:]
    if not c6:
        return
    disp_name = name or resolve_name(sym, fallback="")
    existing = {}
    for j in AJ.load_jobs():
        if str(j.get("symbol") or "")[-6:] == c6:
            existing[j.get("template")] = j
    hold_mode = "manual"
    try:
        _h = next((h for h in tp.load_holdings()
                   if str(h.get("code") or "")[-6:] == c6), {})
        hold_mode = _norm_mode(_h)
    except Exception:  # noqa: BLE001
        pass
    d = QDialog(parent)
    d.setWindowTitle("选股自动单 · %s %s" % (sym, disp_name))
    d.setMinimumWidth(540)
    form = QFormLayout(d)
    form.addRow(QLabel("持仓操作方式：%s ｜ 条件单在「自动交易」任务中独立执行" % _mode_label(hold_mode)))
    cb_tpl = QComboBox()
    cb_tpl.addItem("持仓 T+0 网格（区间低吸高抛）", "t_grid")
    cb_tpl.addItem("单票条件买入（价格触发）", "single_buy")
    cb_tpl.addItem("持仓止盈止损", "stop_take")
    form.addRow("条件单类型", cb_tpl)

    # ── T+0 网格 ──
    grp_grid = QGroupBox("网格参数（mode=手动 时可自定低吸/高抛区间）")
    gl = QFormLayout(grp_grid)
    cb_mode = QComboBox()
    cb_mode.addItem("手动区间（mode=manual）", "manual")
    cb_mode.addItem("自动预测（T-1 区间 + 分档）", "auto")
    gl.addRow("区间来源", cb_mode)
    row_lh = QHBoxLayout()
    sp_low = QDoubleSpinBox(); sp_low.setRange(0, 99999); sp_low.setDecimals(3)
    sp_high = QDoubleSpinBox(); sp_high.setRange(0, 99999); sp_high.setDecimals(3)
    btn_pred = QPushButton("T-1 预测填充")
    row_lh.addWidget(QLabel("下沿")); row_lh.addWidget(sp_low)
    row_lh.addWidget(QLabel("上沿")); row_lh.addWidget(sp_high)
    row_lh.addWidget(btn_pred)
    gl.addRow("价格区间", row_lh)
    sp_tiers = QSpinBox(); sp_tiers.setRange(1, 5); sp_tiers.setValue(3)
    sp_qty = QSpinBox(); sp_qty.setRange(100, 100000); sp_qty.setSingleStep(100); sp_qty.setValue(200)
    sp_rounds = QSpinBox(); sp_rounds.setRange(1, 20); sp_rounds.setValue(2)
    ck_eod = QCheckBox("尾盘归位（卖回当日买入量）"); ck_eod.setChecked(True)
    ed_eod = QLineEdit("14:50"); ed_eod.setFixedWidth(80)
    gl.addRow("分档数", sp_tiers)
    gl.addRow("每档股数", sp_qty)
    gl.addRow("日内最多往返", sp_rounds)
    gl.addRow("", ck_eod)
    gl.addRow("归位时间", ed_eod)
    form.addRow(grp_grid)

    # ── 单票条件买入 ──
    grp_buy = QGroupBox("单票条件买入")
    bl = QFormLayout(grp_buy)
    cb_trig = QComboBox()
    cb_trig.addItem("价格 ≤ 目标价", "price_le")
    cb_trig.addItem("价格 ≥ 目标价", "price_ge")
    cb_trig.addItem("回踩 MA20 买入", "ma20_touch")
    sp_target = QDoubleSpinBox(); sp_target.setRange(0, 99999); sp_target.setDecimals(3)
    sp_max_qty = QSpinBox(); sp_max_qty.setRange(100, 100000); sp_max_qty.setSingleStep(100); sp_max_qty.setValue(500)
    sp_amount = QDoubleSpinBox(); sp_amount.setRange(0, 10000000); sp_amount.setSingleStep(1000); sp_amount.setValue(20000)
    ck_add = QCheckBox("已持仓时仍允许加仓")
    bl.addRow("触发条件", cb_trig)
    bl.addRow("目标价", sp_target)
    bl.addRow("最大股数", sp_max_qty)
    bl.addRow("最大金额(元)", sp_amount)
    bl.addRow("", ck_add)
    form.addRow(grp_buy)

    # ── 止盈止损 ──
    grp_stop = QGroupBox("持仓止盈止损")
    sl = QFormLayout(grp_stop)
    sp_cost = QDoubleSpinBox(); sp_cost.setRange(0, 99999); sp_cost.setDecimals(3)
    sp_sl = QDoubleSpinBox(); sp_sl.setRange(-50, 0); sp_sl.setDecimals(2); sp_sl.setValue(-6.0)
    sp_tp = QDoubleSpinBox(); sp_tp.setRange(0, 200); sp_tp.setDecimals(2); sp_tp.setValue(10.0)
    sp_frac = QDoubleSpinBox(); sp_frac.setRange(0.1, 1.0); sp_frac.setDecimals(2); sp_frac.setValue(1.0)
    sl.addRow("成本价(0=自动)", sp_cost)
    sl.addRow("止损%", sp_sl)
    sl.addRow("止盈%", sp_tp)
    sl.addRow("卖出比例", sp_frac)
    form.addRow(grp_stop)

    def _on_tpl(*_):
        t = cb_tpl.currentData()
        grp_grid.setVisible(t == "t_grid")
        grp_buy.setVisible(t == "single_buy")
        grp_stop.setVisible(t == "stop_take")
        _on_mode()
    def _on_mode(*_):
        _manual = cb_mode.currentData() == "manual"
        for _w in (sp_low, sp_high):
            _w.setEnabled(_manual)
    cb_tpl.currentIndexChanged.connect(lambda _i: _on_tpl())
    cb_mode.currentIndexChanged.connect(lambda _i: _on_mode())
    def _predict():
        plan = AJ._build_t_plan(sym)
        lo, hi = plan.get("pred_low"), plan.get("pred_high")
        if lo and hi:
            sp_low.setValue(float(lo)); sp_high.setValue(float(hi))
            cb_mode.setCurrentIndex(0)      # 切手动并填入预测值
            QMessageBox.information(d, "已填充", "T-1 预测区间 %.3f ~ %.3f，可再手动微调" % (float(lo), float(hi)))
        else:
            QMessageBox.information(d, "无预测", "暂无 T-1 预测区间：%s" % str(plan.get("error") or "数据不足")[:80])
    btn_pred.clicked.connect(_predict)

    # 载入该票已有的同类型任务
    _j = existing.get("t_grid") or {}
    _p = _j.get("params") or {}
    cb_mode.setCurrentIndex(0 if (_p.get("mode") or "manual") == "manual" else 1)
    sp_low.setValue(float(_p.get("low") or 0))
    sp_high.setValue(float(_p.get("high") or 0))
    sp_tiers.setValue(int(_p.get("tiers") or 3))
    sp_qty.setValue(int(_p.get("qty_per_tier") or 200))
    sp_rounds.setValue(int(_p.get("max_rounds") or 2))
    ck_eod.setChecked(bool(_p.get("eod_flat", True)))
    ed_eod.setText(str(_p.get("eod_time") or "14:50"))
    _p = (existing.get("single_buy") or {}).get("params") or {}
    cb_trig.setCurrentIndex({"price_le": 0, "price_ge": 1, "ma20_touch": 2}.get(_p.get("trigger"), 0))
    sp_target.setValue(float(_p.get("target") or 0))
    sp_max_qty.setValue(int(_p.get("max_qty") or 500))
    sp_amount.setValue(float(_p.get("max_amount") or 20000))
    ck_add.setChecked(bool(_p.get("allow_add")))
    _p = (existing.get("stop_take") or {}).get("params") or {}
    sp_cost.setValue(float(_p.get("cost") or 0))
    sp_sl.setValue(float(_p.get("stop_loss_pct") or -6.0))
    sp_tp.setValue(float(_p.get("take_profit_pct") or 10.0))
    sp_frac.setValue(float(_p.get("sell_frac") or 1.0))
    _on_tpl()

    ck_enabled = QCheckBox("保存后立即启用该条件单")
    ck_enabled.setChecked(bool(_j.get("enabled")))
    form.addRow("", ck_enabled)
    ck_hold_tt = QCheckBox("同时把持仓操作方式切为「做T」")
    ck_hold_tt.setVisible(hold_mode == "manual")
    form.addRow("", ck_hold_tt)
    row_btn = QHBoxLayout()
    btn_del = QPushButton("🗑 删除该票全部条件单")
    btn_del.setEnabled(bool(existing))
    def _del():
        if QMessageBox.question(d, "确认删除", "删除 %s 的全部自动条件单？" % sym) != QMessageBox.Yes:
            return
        jobs = [j for j in AJ.load_jobs() if str(j.get("symbol") or "")[-6:] != c6]
        AJ.save_jobs(jobs)
        QMessageBox.information(d, "已删除", "%s 的条件单已删除" % sym)
        d.reject()
    btn_del.clicked.connect(_del)
    row_btn.addWidget(btn_del); row_btn.addStretch(1)
    form.addRow(row_btn)
    bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    bb.accepted.connect(d.accept); bb.rejected.connect(d.reject)
    form.addRow(bb)
    if d.exec_() != QDialog.Accepted:
        return
    tpl = cb_tpl.currentData()
    if tpl == "t_grid":
        params = {"mode": cb_mode.currentData(), "low": sp_low.value(), "high": sp_high.value(),
                  "tiers": sp_tiers.value(), "qty_per_tier": sp_qty.value(),
                  "max_rounds": sp_rounds.value(), "min_amp_pct": 2.0,
                  "eod_flat": ck_eod.isChecked(), "eod_time": ed_eod.text().strip() or "14:50",
                  "auto_refresh": True}
    elif tpl == "single_buy":
        params = {"trigger": cb_trig.currentData(), "target": sp_target.value(),
                  "order_type": "limit", "slippage_pct": 0.2, "max_qty": sp_max_qty.value(),
                  "max_amount": sp_amount.value(), "allow_add": ck_add.isChecked(),
                  "valid_days": 5, "max_per_day": 1, "cooldown_min": 30, "note": ""}
    else:
        params = {"cost": sp_cost.value(), "stop_loss_pct": sp_sl.value(),
                  "take_profit_pct": sp_tp.value(), "trailing_pct": 0.0,
                  "sell_frac": sp_frac.value(), "pause_after": True}
    jobs = AJ.load_jobs()
    old = next((j for j in jobs if str(j.get("symbol") or "")[-6:] == c6
                and j.get("template") == tpl), None)
    if old:
        old["params"] = params
        old["enabled"] = ck_enabled.isChecked()
    else:
        job = AJ.new_job(tpl, name="%s %s" % (c6, disp_name), symbol=sym, params=params)
        job["enabled"] = ck_enabled.isChecked()
        jobs.append(job)
    AJ.save_jobs(jobs)
    if ck_hold_tt.isChecked() and hasattr(parent, "_persist_mode") and hold_mode == "manual":
        parent._persist_mode(sym, "tt")
    if hasattr(parent, "setToolTip"):
        parent.setToolTip("%s 条件单已保存（%s）" % (sym, "启用" if ck_enabled.isChecked() else "停用"))


def open_t_profile_dialog(parent, code6):
    """统一「操作参数」面板（持仓页 / 账户管理双击共用）：互斥操作模式 + 模式专属参数 + 做T参数/预测/回溯。

    2026-12-27：原「启用做T」复选框升级为互斥四档（手动/做T/解套/波段），与持仓操作方式同一事实源；
    同一面板按模式显示不同参数，避免再做多个弹窗。
    """
    code = str(code6 or "")[-6:]
    if not code:
        return
    AP = None
    try:
        from t import stock_t_profile as STP
        from t import t_auto_params as AP
        # 盘中按当日实时分时重算（内部 3min 节流）；收盘后按最新已收日线重算
        try:
            AP.refresh([code], live_intraday=True, bar_min=3, interval_min=3)
        except Exception:  # noqa: BLE001
            pass
        if time.strftime("%H%M") >= "1500":
            try:
                AP.refresh([code], after_close_only=True)
            except Exception:  # noqa: BLE001
                pass
        eff = AP.effective(code)
        prof = STP.profile(code)
    except Exception as e:  # noqa: BLE001
        QMessageBox.warning(parent, "参数库不可用", str(e)[:120])
        return
    disp_name = resolve_name(code, fallback="")
    d = QDialog(parent)
    d.setWindowTitle("操作参数 · %s(%s)" % (disp_name or code, code))
    # 2026-12-29：用 Qt.Window 让弹窗在 Windows 任务栏独立显示，可最小化后再从任务栏恢复
    d.setWindowFlags(Qt.Window | Qt.WindowMinimizeButtonHint | Qt.WindowMaximizeButtonHint
                     | Qt.WindowCloseButtonHint)
    d.setModal(True)
    d.setSizeGripEnabled(True)
    d.setMinimumSize(820, 600)
    d.resize(1080, 860)
    d.setStyleSheet(
        "QGroupBox { font-weight:bold; margin-top:10px; padding:10px 10px 8px 10px;"
        " border:1px solid #d0d7de; border-radius:6px; }"
        "QGroupBox::title { subcontrol-origin:margin; left:10px; padding:0 4px; }"
        "QFormLayout { spacing:6px; }"
        "QDoubleSpinBox, QSpinBox, QTimeEdit, QComboBox { min-width:96px; padding:2px 4px; }")
    outer = QVBoxLayout(d)
    outer.setContentsMargins(10, 8, 10, 8)
    outer.setSpacing(6)
    # 2026-12-31：四模式与早盘承接共同算法参数（588170 248日1m+864组网格实证）统一放在做T参数面板
    try:
        from t import t_mode_config as _CFG
        _pcfg = _CFG.effective(code)
        _prow = QHBoxLayout()
        _ped = {}
        _specs = [("A拉起%", "early_a_rally_min_pct", 0.0, 5.0, 1),
                  ("A量比", "early_a_vol_min", 0.0, 10.0, 1),
                  ("B轨系数", "early_b_boll_k", 0.0, 1.0, 2),
                  ("B量比", "early_b_vol_min", 0.0, 10.0, 1),
                  ("止盈%", "early_take_profit_pct", 0.0, 5.0, 1),
                  ("止损%", "early_stop_pct", -5.0, 0.0, 1),
                  ("隔日反T分", "overnight_reverse_score", -10, 0, 0),
                  ("隔日正T分", "overnight_forward_score", 0, 10, 0),
                  # 2026-12-31 1m 量价分流与量能确认（249日网格：0.6/0.9 净利+盈亏比最优）
                  ("上冲斜率%", "rally_slope_min_pct", 0.0, 3.0, 2),
                  ("上冲VWAP%", "rally_vwap_min_pct", 0.0, 3.0, 2),
                  ("阳阴量比", "fwd_up_down_vr_min", 0.0, 3.0, 1),
                  ("低吸量比", "fwd_vr_min", 0.0, 3.0, 1)]
        for _lab, _key, _lo, _hi, _dec in _specs:
            _sp = QDoubleSpinBox() if _dec else QSpinBox()
            _sp.setRange(_lo, _hi)
            if _dec:
                _sp.setDecimals(_dec)
            _sp.setValue(float(_pcfg[_key]) if _dec else int(_pcfg[_key]))
            _prow.addWidget(QLabel(_lab))
            _prow.addWidget(_sp)
            _ped[_key] = _sp
        _psave = QPushButton("保存模式参数")
        _preset = QPushButton("恢复实证默认")

        def _save_pcfg():
            _CFG.set_params(code, **{k: (float(v.value()) if isinstance(v, QDoubleSpinBox) else int(v.value()))
                                     for k, v in _ped.items()})

        def _reset_pcfg():
            _CFG.set_params(code, **{k: 0 for k in _ped})
            _p2 = _CFG.effective(code)
            for _k, _sp in _ped.items():
                _sp.setValue(float(_p2[_k]) if isinstance(_sp, QDoubleSpinBox) else int(_p2[_k]))

        _psave.clicked.connect(_save_pcfg)
        _preset.clicked.connect(_reset_pcfg)
        _prow.addWidget(_psave)
        _prow.addWidget(_preset)
        outer.addLayout(_prow)
    except Exception:  # noqa: BLE001
        pass
    # 顶部常驻栏：中文名称 + 当前生效来源 + 系统自算/用户设置切换
    hdr = QHBoxLayout()
    hdr_lbl = QLabel()
    hdr_lbl.setWordWrap(True)
    hdr_btn = QPushButton("⇄ 切换：系统自算 / 用户设置")
    hdr_btn.setToolTip("同一组输入框来回切换显示「系统自算统计值」与「用户设置值」，保存时写回当前显示的一套")
    hdr_status = QLabel("")
    hdr_status.setWordWrap(True)
    hdr_status.setStyleSheet("color:#7DD3FC;")
    hdr.addWidget(hdr_lbl, 1)
    hdr.addWidget(hdr_status)
    hdr.addWidget(hdr_btn)
    outer.addLayout(hdr)
    # 2026-12-29：让用户直接看到后台实际生效的动态股数 / 板块层 / 即时生效口径
    _runtime_lbl = QLabel("")
    _runtime_lbl.setWordWrap(True)
    _runtime_lbl.setStyleSheet("color:#FFCC80; font-size:14px;")
    try:
        from t import holding_plan_params as _HPP
        from t import t_sector_gate as _TSG
        _lot, _lot_src = _HPP.effective_lot(code)
        _sg = _TSG.sector_info(code)
        _runtime_lbl.setText(
            "后台生效：单笔做T %d 股（%s）｜板块层 %s=%s（%s）｜参数保存后后台即时生效，无需重启"
            % (_lot, _lot_src, _sg["sector"], _sg["trend"],
               "仅许反T高抛" if _sg["trend"] == "down" else "正/反T均可"))
    except Exception:  # noqa: BLE001
        pass
    outer.addWidget(_runtime_lbl)
    _scroll = QScrollArea(d)
    _scroll.setWidgetResizable(True)
    _scroll.setFrameShape(QScrollArea.NoFrame)
    _inner = QWidget(_scroll)
    form = QFormLayout(_inner)
    form.setContentsMargins(6, 4, 6, 4)
    form.setHorizontalSpacing(14)
    form.setVerticalSpacing(7)
    form.setLabelAlignment(Qt.AlignLeft | Qt.AlignTop)
    _scroll.setWidget(_inner)
    outer.addWidget(_scroll, 1)
    ed = {}
    _view = "auto" if eff.get("source") == "系统自算" else "user"
    _user_edits = set()
    _applying = False
    _cur_mode = _holding_op_mode(code)
    ed["opMode"] = _RadioGroup()
    for _lbl, _val in _mode_items():
        # 单行互斥单选框：短标签 + 完整 tooltip，数据与保存口径不变
        ed["opMode"].addItem({"manual": "手动", "tt": "做T", "un": "解套", "swing": "波段"}.get(_val, _lbl), _val)
        ed["opMode"].setToolTip("手动 / 做T / 解套 / 波段 四档互斥：" +
                                "；".join("%s=%s" % (v, l) for l, v in _mode_items()))
    ed["opMode"].setCurrentIndex(max(0, ed["opMode"].findData(_cur_mode)))
    form.addRow("操作模式", ed["opMode"])
    _tt_start = form.rowCount()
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
    ed["enabled"] = QCheckBox(); ed["enabled"].setChecked(_cur_mode == "tt")
    ed["enabled"].hide()   # 由互斥「操作模式」决定，不再单独显示开关
    # 2026-12-25：动态仓位（当日已实现盈利+趋势未破放大到上限20%底仓）此前只有 JSON 无 UI
    ed["lotMode"] = QComboBox()
    ed["lotMode"].addItems([
        "固定股数 (static)",
        "分仓滚动 (dynamic · 结合三类买点/大盘/仓位管理，上限20%持仓)",
        "满仓滚动 (full_roll · 有卖必买回，总股数不变，找当天高低点)",
    ])
    ed["lotMode"].setCurrentIndex(
        {"static": 0, "dynamic": 1, "full_roll": 2}.get(str(prof.get("lotMode") or "static").lower(), 0))
    ed["lotMode"].setToolTip(
        "满仓滚动：专用于 ETF/高息股，单次高抛=全部可卖持仓、有卖必买回，只赚当天高低差、总股数不变；"
        "分仓滚动：结合三类买点/大盘走势/仓位管理，当日已实现盈利且 MA20 未破 → 20%；盈利但趋势破 → 10%；"
        "无闭环盈亏 → 10%（趋势破 5%）；三类买点成立 → 封顶 5% 防卖飞；亏损停手 → 0%")
    form.addRow("仓位模式", ed["lotMode"])
    _tt_rows = [("最小差价(元，0=自动)", ed["spread"]), ("每次股数(0=按持仓比例)", ed["lot"]),
                ("买回策略", ed["rebuy"]), ("方向偏置", ed["dir_bias"]), ("仓位模式", ed["lotMode"])]
    _tt_inserted = True
    # ── 2026-12-25：当天预测价格范围 + 大盘/个股走势 + 历史回溯 ──
    try:
        ctx = profile_today_context(code)
    except Exception as e:  # noqa: BLE001
        ctx = {"pred": {}, "pred_src": "失败:%s" % str(e)[:40], "market": {}, "stock": {}, "history": []}
    rng = ctx.get("pred") or {}
    # 2026-12-28：T-1 预测(次日) 与 当日盘中修正 分两块显示，杜绝 12.28/12.29 口径混排
    _base_d = str(ctx.get("base_date") or "—")
    try:
        import datetime as _dt
        _next_d = (_dt.date.fromisoformat(_base_d[:10]) + _dt.timedelta(days=1)).isoformat() \
            if len(_base_d) >= 10 else "次日"
    except Exception:  # noqa: BLE001
        _next_d = "次日"
    _pred_blocks = []
    if rng.get("pred_low") and rng.get("pred_high"):
        tiers_b = "/".join("%.3f" % float(x) for x in (rng.get("buy_tiers") or [])) or "—"
        tiers_s = "/".join("%.3f" % float(x) for x in (rng.get("sell_tiers") or [])) or "—"
        _pred_blocks.append(
            "【T-1 预测 %s → %s】基准收 %.3f｜区间 %.3f ~ %.3f（振幅 %s%%）\n"
            "低吸档 %s   ｜   高抛档 %s"
            % (_base_d, _next_d, float(rng.get("base") or 0),
               float(rng["pred_low"]), float(rng["pred_high"]),
               rng.get("amp_pct") if rng.get("amp_pct") is not None else "—",
               tiers_b, tiers_s))
    else:
        _pred_blocks.append("【T-1 预测 %s → %s】暂无预测区间（数据不足）" % (_base_d, _next_d))
    _scn = ctx.get("scenario") or {}
    if _scn.get("scenarios"):
        _s_line = "   ｜   ".join(
            "%s %.1f%%（缺口%+.2f%%，%.3f~%.3f）"
            % (_s["key"], _s["prob"], _s["gap_pct"], _s["pred_low"], _s["pred_high"])
            for _s in _scn["scenarios"])
        _pred_blocks.append("三情景(%s)：%s" % (_scn.get("stage") or "T-1收盘", _s_line))
    lv = ctx.get("live") or {}
    rt = ctx.get("realtime") or {}
    if lv.get("low") and lv.get("high"):
        lb = "/".join("%.3f" % float(x) for x in (lv.get("buy_tiers") or [])) or "—"
        ls = "/".join("%.3f" % float(x) for x in (lv.get("sell_tiers") or [])) or "—"
        _md = str(rt.get("minute_date") or "")[:8]
        _md_fmt = ("%s-%s-%s" % (_md[:4], _md[4:6], _md[6:8])) if len(_md) == 8 else "当日"
        _pred_blocks.append(
            "【当日盘中修正 %s】现价 %.3f / 缺口 %+.2f%%（%s）→ 区间 %.3f ~ %.3f\n"
            "修正低吸档 %s   ｜   修正高抛档 %s"
            % (_md_fmt, float(rt.get("price") or 0), float(rt.get("gap_pct") or 0),
               lv.get("label") or "中线", float(lv["low"]), float(lv["high"]), lb, ls))
    pred_txt = "\n\n".join(_pred_blocks)
    _tt_end = form.rowCount()
    # 2026-12-30：与下方「满仓滚动」对齐，「当天预测区间」作为分组框标题
    pred_grp = QGroupBox("当天预测区间")
    pred_lay = QVBoxLayout(pred_grp)
    pred_lbl = QLabel(pred_txt); pred_lbl.setWordWrap(True)
    pred_lay.addWidget(pred_lbl)
    form.addRow(pred_grp)
    # ── 2026-12-27：满仓滚动尾盘放弃买回（tick / 近20日振幅自适应，按票可改） ──
    _ab = load_full_roll_abandon_cfg(code)
    try:
        from qmt import qmt_order_monitor as QM
        _ref_px = float((ctx.get("stock") or {}).get("close") or 0) or \
            float((rng.get("base") or 0)) or 1.0
        _rec = QM.adaptive_abandon_threshold(code, _ref_px, {"full_roll_abandon_mode": "auto"})
        _amp, _tick = _rec["amp20"], _rec["tick"]
        _rec_txt = ("统计估值：近20日振幅 %.3f元(%.0ftick)×12%% → 放弃 %.0ftick≈%.3f元(%.2f%%)，"
                    "补回上限 %.0ftick(+%.3f元)；§257.5 回测显示 588170 放弃买回劣于 +0.5%% 认错买回，故默认关闭"
                    % (_amp, _amp / _tick, _rec["ticks"], _rec["yuan"], _rec["pct"],
                       _rec["cap_ticks"], _rec["cap_ticks"] * _tick))
        _stat_est = _rec
    except Exception as e:  # noqa: BLE001
        _rec_txt = "自动阈值参考不可用：%s" % str(e)[:60]
        _stat_est = {"ticks": 0.0, "pct": 0.0, "cap_ticks": 0.0}
    ab_grp = QGroupBox("满仓滚动·尾盘放弃买回（默认关）")
    ab_lay = QFormLayout(ab_grp)
    ed["abandonMode"] = _RadioGroup()
    for _lbl, _val in (("关闭(必买回)", "off"), ("自动(振幅+tick)", "auto"),
                       ("手动tick", "ticks"), ("手动百分比", "pct")):
        ed["abandonMode"].addItem(_lbl, _val)
    ed["abandonMode"].setToolTip(
        "满仓滚动尾盘不买回条件：关闭=当天高抛后必买回；自动=按近20日振幅+tick 自适应；"
        "手动tick / 手动百分比=达到阈值则放弃当日买回（可顺延，受补回上限与超期天数约束）")
    ed["abandonMode"].setCurrentIndex(
        {"off": 0, "auto": 1, "ticks": 2, "pct": 3}.get(str(_ab.get("mode") or "off").lower(), 0))
    ab_lay.addRow("尾盘不买回条件", ed["abandonMode"])
    ab_row = QHBoxLayout()
    ed["abandonTicks"] = QDoubleSpinBox(); ed["abandonTicks"].setRange(0, 50); ed["abandonTicks"].setDecimals(0)
    # 统计估值作为手动参数默认值（没手设过时直接显示统计结果，而非 0）
    ed["abandonTicks"].setValue(float(_ab.get("ticks") if _ab.get("ticks") is not None else _stat_est["ticks"]))
    ed["abandonTicks"].setSuffix(" tick")
    ed["abandonPct"] = QDoubleSpinBox(); ed["abandonPct"].setRange(0, 10); ed["abandonPct"].setDecimals(2)
    ed["abandonPct"].setValue(float(_ab.get("pct") if _ab.get("pct") is not None else _stat_est["pct"]))
    ed["abandonPct"].setSuffix(" %")
    ed["deferCapTicks"] = QSpinBox(); ed["deferCapTicks"].setRange(0, 30)
    ed["deferCapTicks"].setValue(int(_ab.get("cap_ticks") if _ab.get("cap_ticks") is not None else _stat_est["cap_ticks"]))
    ed["deferCapTicks"].setSuffix(" tick(0=自动)")
    ed["deferMaxWait"] = QSpinBox(); ed["deferMaxWait"].setRange(1, 20)
    ed["deferMaxWait"].setValue(int(_ab.get("max_wait") or 5))
    ed["deferMaxWait"].setSuffix(" 日")
    for _lbl, _w in (("tick", ed["abandonTicks"]), ("%", ed["abandonPct"]),
                     ("补回上限", ed["deferCapTicks"]), ("超期", ed["deferMaxWait"])):
        ab_row.addWidget(QLabel(_lbl)); ab_row.addWidget(_w)
    ab_lay.addRow("手动参数", ab_row)
    ab_lay.addRow(QLabel(_rec_txt))
    def _ab_mode_changed(*_):
        _m = ["off", "auto", "ticks", "pct"][ed["abandonMode"].currentIndex()]
        ed["abandonTicks"].setEnabled(_m == "ticks")
        ed["abandonPct"].setEnabled(_m == "pct")
        ed["deferCapTicks"].setEnabled(_m != "off")
        ed["deferMaxWait"].setEnabled(_m != "off")
    ed["abandonMode"].currentIndexChanged.connect(lambda _i: _ab_mode_changed())
    _ab_mode_changed()
    form.addRow(ab_grp)
    # ── 2026-12-27：方向化做T参数（反T=先卖后买 / 正T=先买后卖；0=不设，走模型）──
    # 单一事实源 data/t_stock_profiles.json，镜像 APK assets/data/t_stock_profiles.json
    rt_grp = QGroupBox("反T参数（先卖后买：高抛 → 买回）")
    ed["minSell"] = QDoubleSpinBox(); ed["minSell"].setRange(0, 100); ed["minSell"].setDecimals(3)
    ed["minSell"].setValue(float(prof.get("min_sell_price") or 0))
    ed["minSell"].setToolTip(
        "反T低档卖价，同时是最低卖出价硬闸：策略信号照常发出，仅写 QMT 订单前拦截卖价低于此值的单；"
        "0=系统未设（如 588170 A 单档固定只用差价/股数，用户设置可覆写 0.720）")
    ed["sellPriceHi"] = QDoubleSpinBox(); ed["sellPriceHi"].setRange(0, 100); ed["sellPriceHi"].setDecimals(3)
    ed["sellPriceHi"].setValue(float(prof.get("sell_price_hi") or 0))
    ed["sellPriceHi"].setToolTip("反T高档卖价；0=系统未设（A 单档固定不使用双档价，用户设置可覆写 0.750）")
    ed["buybackTarget"] = QDoubleSpinBox(); ed["buybackTarget"].setRange(0, 100); ed["buybackTarget"].setDecimals(3)
    ed["buybackTarget"].setValue(float(prof.get("buyback_target_price") or 0))
    ed["rebuyStep"] = QDoubleSpinBox(); ed["rebuyStep"].setRange(0, 2); ed["rebuyStep"].setDecimals(3)
    ed["rebuyStep"].setValue(float(prof.get("rebuy_step") or 0))
    ed["qtyMin"] = QSpinBox(); ed["qtyMin"].setRange(0, 10000000); ed["qtyMin"].setSingleStep(100)
    ed["qtyMin"].setValue(int((prof.get("sell_qty_range") or [0, 0])[0] or 0))
    ed["qtyMax"] = QSpinBox(); ed["qtyMax"].setRange(0, 10000000); ed["qtyMax"].setSingleStep(100)
    ed["qtyMax"].setValue(int((prof.get("sell_qty_range") or [0, 0])[1] or 0))
    ed["dailyMaxSell"] = QSpinBox(); ed["dailyMaxSell"].setRange(0, 10000000); ed["dailyMaxSell"].setSingleStep(100)
    ed["dailyMaxSell"].setValue(int(prof.get("daily_max_sell_qty") or 0))
    rt_lay = QFormLayout(rt_grp)
    rt_lay.addRow(_field_row((("低档卖价", ed["minSell"]), ("高档卖价", ed["sellPriceHi"]),
                              ("预期买回价", ed["buybackTarget"]), ("买回差价", ed["rebuyStep"]))))
    rt_lay.addRow(_field_row((("低档卖量", ed["qtyMin"]), ("高档卖量", ed["qtyMax"]),
                              ("当日最多卖出", ed["dailyMaxSell"]))))
    form.addRow(rt_grp)

    ft_grp = QGroupBox("正T参数（先买后卖：低开 → 买入 → 预期卖出）")
    ed["fwdBuyBelow"] = QDoubleSpinBox(); ed["fwdBuyBelow"].setRange(0, 100); ed["fwdBuyBelow"].setDecimals(3)
    ed["fwdBuyBelow"].setValue(float(prof.get("fwd_buy_below") or 0))
    ed["fwdQty"] = QSpinBox(); ed["fwdQty"].setRange(0, 10000000); ed["fwdQty"].setSingleStep(100)
    ed["fwdQty"].setValue(int(prof.get("fwd_qty") or (prof.get("sell_qty_range") or [0])[0] or 0))
    ed["fwdSellPx"] = QDoubleSpinBox(); ed["fwdSellPx"].setRange(0, 100); ed["fwdSellPx"].setDecimals(3)
    ed["fwdSellPx"].setValue(float(prof.get("fwd_sell_price") or 0))
    ed["maxBuy"] = QDoubleSpinBox(); ed["maxBuy"].setRange(0, 100); ed["maxBuy"].setDecimals(3)
    ed["maxBuy"].setValue(float(prof.get("max_buy_price") or 0))
    ed["maxBuy"].setToolTip(
        "最高买入价硬闸：策略信号照常发出，仅写 QMT 订单前拦截买价高于此值的单；0=不设")
    ft_lay = QFormLayout(ft_grp)
    ft_lay.addRow(_field_row((("低开触发价", ed["fwdBuyBelow"]), ("买入股数", ed["fwdQty"]),
                              ("预期卖出价", ed["fwdSellPx"]), ("最高买价(下单闸)", ed["maxBuy"])),
                             label_w=104))
    try:
        from t import t_order_gate as _GATE
        _gate_txt = _GATE.gate_line(code)
    except Exception:  # noqa: BLE001
        _gate_txt = "下单前价格闸不可用"
    # 2026-12-28：下单前价格闸与当前闭环合并到一行显示
    ft_sum = QLabel(""); ft_sum.setWordWrap(True)
    def _upd_ft_prev():
        _tr, _qt, _sp = (ed["fwdBuyBelow"].value(), ed["fwdQty"].value(), ed["fwdSellPx"].value())
        if _tr > 0 and _qt > 0 and _sp > _tr:
            _loop = "当前闭环：低开 <%.3f → 买 %d 股(≤%.3f) → 预期卖 %.3f（%+.2f%%）" \
                % (_tr, _qt, round(_tr + 0.001, 3), _sp, (_sp / _tr - 1.0) * 100)
        else:
            _loop = "未启用正T（触发价 / 股数 / 预期卖价三项需均 >0 且卖价 > 触发价）"
        ft_sum.setText("下单前价格闸（信号照发，生成订单前拦截）：%s｜最低卖价=上方「低档卖价」   ｜   %s"
                       % (_gate_txt, _loop))
    for _w in (ed["fwdBuyBelow"], ed["fwdQty"], ed["fwdSellPx"]):
        if hasattr(_w, "valueChanged"):
            _w.valueChanged.connect(lambda _v: _upd_ft_prev())
    _upd_ft_prev()
    ft_lay.addRow(ft_sum)
    ft_grp.setToolTip("纪律：09:31~09:35 首根1m确认入场｜买单2分钟未成交撤单｜止损 -0.6%｜14:45 截止｜每日1次")
    form.addRow(ft_grp)
    # ── 2026-12-27：全局做T公共参数（统计自动定稿 + 全部参数可见 + 可选覆盖）──
    # 单一事实源 t.t_common：截止/超时/轮次/不追高/费用/斜率/撤单/改价一律收敛于此
    try:
        from t import t_common as _TC
        _tm = _TC.effective_timing()
        _groups = _TC.common_param_groups()
        _params = [p for _, rows in _groups for p in rows]
    except Exception:  # noqa: BLE001
        _TC, _tm, _params = None, {}, []
    if _TC:
        tg = QGroupBox("全局做T参数（统计自动定稿，可覆盖）")
        tl = QFormLayout(tg)
        ed["cutoff"] = QTimeEdit(); ed["cutoff"].setDisplayFormat("HH:mm")
        _cut = str(_tm.get("cutoff_time") or "14:45")
        ed["cutoff"].setTime(QTime(int(_cut[:2]), int(_cut[3:])))
        ed["bucketMin"] = QComboBox()
        ed["bucketMin"].addItems([str(x) + " 分钟" for x in _TC.BUCKET_MINUTES_CANDIDATES])
        try:
            ed["bucketMin"].setCurrentIndex(
                list(_TC.BUCKET_MINUTES_CANDIDATES).index(int(_tm.get("bucket_min") or 5)))
        except ValueError:
            pass
        tl.addRow(_field_row((("反T截止", ed["cutoff"]), ("统计分桶", ed["bucketMin"]))))
        ed["slopeWin"] = QDoubleSpinBox(); ed["slopeWin"].setRange(1.0, 10.0)
        ed["slopeWin"].setDecimals(1); ed["slopeWin"].setSingleStep(0.5)
        ed["slopeWin"].setValue(float(_tm.get("slope_window_min") or _TC.SLOPE_WINDOW_MIN))
        ed["slopePct"] = QDoubleSpinBox(); ed["slopePct"].setRange(0.05, 2.0)
        ed["slopePct"].setDecimals(2); ed["slopePct"].setSingleStep(0.05)
        ed["slopePct"].setValue(float(_tm.get("slope_min_pct", _TC.SLOPE_MIN_PCT)))
        ed["slopeCons"] = QSpinBox(); ed["slopeCons"].setRange(30, 100)
        ed["slopeCons"].setValue(int(round(100 * float(
            _tm.get("slope_min_consistency", _TC.SLOPE_MIN_CONSISTENCY)))))
        tl.addRow(_field_row((("斜率窗口(分)", ed["slopeWin"]), ("幅度%", ed["slopePct"]),
                              ("一致%", ed["slopeCons"]))))
        ed["sellReplaceTicks"] = QSpinBox(); ed["sellReplaceTicks"].setRange(1, 20)
        ed["sellReplaceTicks"].setValue(int(_tm.get("sell_replace_ticks", _TC.SELL_REPLACE_TICKS)))
        ed["sellReplaceTicks"].setSuffix(" tick")
        ed["sellReplaceMode"] = QComboBox()
        ed["sellReplaceMode"].addItems(["按 tick", "按百分比 0.5%"])
        ed["sellReplaceMode"].setToolTip("按 tick（1tick=0.001ETF/0.01股）或按百分比 0.5% 改价")
        ed["sellReplaceMode"].setCurrentIndex(
            1 if str(_tm.get("sell_replace_mode") or "").lower() == "pct" else 0)
        tl.addRow(_field_row((("卖单改价", ed["sellReplaceTicks"]), ("模式", ed["sellReplaceMode"]))))
        _timing_dirty = {"v": False}
        for _k in ("cutoff", "bucketMin", "slopeWin", "slopePct",
                   "slopeCons", "sellReplaceTicks", "sellReplaceMode"):
            _w = ed[_k]
            (_w.timeChanged if isinstance(_w, QTimeEdit) else
             _w.currentIndexChanged if isinstance(_w, QComboBox) else _w.valueChanged).connect(
                 lambda _v, _k=_k: _timing_dirty.__setitem__("v", True))
        _auto_txt = ("统计最佳：%s 起（净利 %.0f / PF %.2f）｜%s｜公共参数共 %d 项"
                     % (_tm.get("best_start_hm") or "—", float(_tm.get("best_profit") or 0),
                        float(_tm.get("best_pf") or 0), _tm.get("auto_source") or "—",
                        len(_params)))
        _al = QLabel(_auto_txt); _al.setWordWrap(True)
        tl.addRow(_al)
        # 全部公共参数按来源分组展示（单一事实源 t.t_common；可搜索过滤）
        _pfilter = QLineEdit(); _pfilter.setPlaceholderText("搜索公共参数（中文名 / key / 分组）")
        tl.addRow("参数检索", _pfilter)
        _ptbl = QTableWidget(0, 4)
        _ptbl.setHorizontalHeaderLabels(["分组", "参数", "当前值", "说明"])
        _ptbl.verticalHeader().setVisible(False)
        _ptbl.setEditTriggers(QTableWidget.NoEditTriggers)
        _ptbl.setSelectionMode(QTableWidget.NoSelection)
        _ptbl.setAlternatingRowColors(True)
        _ptbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        _ptbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        _ptbl.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        _ptbl.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        _prows = [(grp, key, lbl, val, desc)
                  for grp, rows in _groups for key, lbl, val, desc in rows]

        def _render_params(q=""):
            q = (q or "").strip().lower()
            show = [r for r in _prows if not q or any(q in str(x).lower() for x in r)]
            _ptbl.setRowCount(len(show))
            for i, r in enumerate(show):
                for j, cell in enumerate(r):
                    _ptbl.setItem(i, j, QTableWidgetItem(str(cell)))
        _render_params()
        _pfilter.textChanged.connect(_render_params)
        _ptbl.setMinimumHeight(180); _ptbl.setMaximumHeight(260)
        tl.addRow(_ptbl)
        form.addRow(tg)
    # 2026-12-29：个股走势 / 大盘走势 / 回溯日期 / 回溯详情 统一框起来，视觉成组
    grp_ctx = QGroupBox("个股与大盘走势 · 历史回溯")
    ctx_lay = QFormLayout(grp_ctx)
    ctx_lay.setLabelAlignment(Qt.AlignLeft | Qt.AlignTop)
    ctx_lay.setHorizontalSpacing(14)
    ctx_lay.setVerticalSpacing(6)
    st = ctx.get("stock") or {}
    st_txt = ("趋势 %s｜最新 %s（%s）｜MA20 %s / MA60 %s\n5日 %s｜20日 %s｜60日位置 %s%%｜距60日高 %s"
              % (st.get("trend") or "—",
                 ("%.3f" % float(st.get("close") or 0)) if st.get("close") else "—",
                 _fmt_pct(st.get("chg1")),
                 ("%.3f" % float(st["ma20"])) if st.get("ma20") else "—",
                 ("%.3f" % float(st["ma60"])) if st.get("ma60") else "—",
                 _fmt_pct(st.get("chg5")), _fmt_pct(st.get("chg20")),
                 ("%.0f" % (float(st.get("pos60") or 0) * 100)) if st.get("pos60") is not None else "—",
                 _fmt_pct(st.get("from_high"))))
    stock_lbl = QLabel(st_txt); stock_lbl.setWordWrap(True)
    ctx_lay.addRow("个股走势", stock_lbl)
    mk = ctx.get("market") or {}
    mk_txt = ("上证 %s（%s）｜三态 %s｜5日 %s｜20日 %s｜60日位置 %s%%\n%s"
              % (("%.2f" % float(mk["close"])) if mk.get("close") else "—",
                 _fmt_pct(mk.get("chg1")), mk.get("label") or "—",
                 _fmt_pct(mk.get("chg5")), _fmt_pct(mk.get("chg20")),
                 ("%.0f" % float(mk.get("pos60"))) if mk.get("pos60") is not None else "—",
                 mk.get("note") or ""))
    market_lbl = QLabel(mk_txt); market_lbl.setWordWrap(True)
    ctx_lay.addRow("大盘走势", market_lbl)
    hist = ctx.get("history") or []
    if hist:
        cb_hist = QComboBox()
        cb_hist.addItems([h["date"] for h in hist])
        hist_lbl = QLabel(""); hist_lbl.setWordWrap(True)

        def _upd_hist():
            i = cb_hist.currentIndex()
            if i < 0 or i >= len(hist):
                return
            h = hist[i]
            pr = ("%.3f ~ %.3f" % (h["pred_low"], h["pred_high"])) if (h["pred_low"] and h["pred_high"]) else "—"
            hist_lbl.setText(
                "%s：预测 %s（%s）\n实际 开%.3f 高%.3f 低%.3f 收%.3f（%s）｜触低吸 %s / 触高抛 %s\n个股趋势 %s｜大盘 %s（%s）"
                % (h["date"], pr, h["pred_src"], h["open"], h["high"], h["low"], h["close"],
                   _fmt_pct(h["chg"]), "✓" if h["hit_low"] else "✗", "✓" if h["hit_high"] else "✗",
                   h["trend"], _fmt_pct(h["mkt_chg"]), h["mkt_lbl"] or "—"))
        cb_hist.currentIndexChanged.connect(lambda _i: _upd_hist())
        ctx_lay.addRow("回溯日期", cb_hist)
        ctx_lay.addRow("回溯详情", hist_lbl)
        _upd_hist()
    else:
        ctx_lay.addRow("回溯日期", QLabel("暂无历史日线"))
    form.addRow(grp_ctx)
    dyn = prof.get("dynamic", {})
    bt_lbl = QLabel("回测最佳：点下方「🔬 回测该股最佳参数」按该股近120日算最优差价")
    bt_lbl.setWordWrap(True)
    form.addRow("回测参考(只读)", bt_lbl)
    btn_bt = QPushButton("🔬 回测该股最佳参数")
    def _do_bt():
        # 2026-12-29：显式执行反馈（按钮禁用+顶部状态栏+时间戳），避免点了像没反应
        btn_bt.setText("⏳ 回测中…"); btn_bt.setEnabled(False)
        hdr_status.setText("⏳ 正在回测 %s 近120日最佳参数…" % code)
        QApplication.processEvents()
        t0 = time.time()
        try:
            from t import stock_t_profile as STP
            res = STP.backtest_best(code, lot=max(1000, int(ed["lot"].value() or 20000)))
            if res.get("error"):
                msg = "⚠ 回测未执行：%s（%s）" % (res["error"], time.strftime("%H:%M:%S"))
            else:
                msg = ("✅ 已回测 %s（%.2fs，%d日/每次%d股）：最优差价 %.3f元｜完成率 %.1f%%｜120日净利 %.0f元"
                       % (time.strftime("%H:%M:%S"), time.time() - t0, int(res.get("days") or 120),
                          int(res.get("lot") or 0), res["spread"], res["hit_rate_pct"], res["profit_120d"]))
                bt_lbl.setProperty("bt_spread", res["spread"])
        except Exception as e:  # noqa: BLE001
            msg = "⚠ 回测失败 %s：%s" % (time.strftime("%H:%M:%S"), str(e)[:80])
        hdr_status.setText(msg)
        bt_lbl.setText(msg)
        btn_bt.setEnabled(True)
        btn_bt.setText("🔬 回测该股最佳参数")
    btn_bt.clicked.connect(_do_bt)
    # 按钮移到下方与「💾 保存参数」同一行（bb 登记，见文件末尾）
    form.addRow(QLabel("动态：振幅%.2f%%｜趋势%s｜关联%s｜最优差价%.3f元" % (
        float(dyn.get("amp_med") or 0), dyn.get("trend") or "—",
        dyn.get("bench") or "—", float(dyn.get("best_spread") or 0))))
    try:
        from t import t_volume_profile as _VP
        _vol_row = QHBoxLayout()
        ed["volGran"] = QComboBox()
        ed["volGran"].addItems(["5 分钟桶", "10 分钟桶", "30 分钟桶 ★推荐"])
        ed["volGran"].setCurrentIndex(2)
        _vol_reco = ("★ 588170 推荐 30 分钟桶：246 日统计 Top3 时段覆盖 65.9% 高点 / 69.5% 低点 / 56.0% 成交量；"
                     "5/10 分钟桶仅用于 09:30-09:50 开盘细粒度入场确认。")
        _vol_lbl = QLabel(_vol_reco + "\n" + (_VP.summary_line(code, 30) or ""))
        _vol_lbl.setWordWrap(True)
        ed["volGran"].setToolTip(_vol_reco)
        ed["volGran"].currentIndexChanged.connect(
            lambda _i: _vol_lbl.setText((_vol_reco if _i == 2 else "")
                                        + (_VP.summary_line(code, (5, 10, 30)[_i]) or "")))
        _vol_row.addWidget(QLabel("量能分桶")); _vol_row.addWidget(ed["volGran"])
        _vol_row.addWidget(_vol_lbl, 1)
        form.addRow(_vol_row)
    except Exception:  # noqa: BLE001
        pass
    # ── 2026-12-27：互斥模式专属参数（同一面板按模式显示不同设置）──
    try:
        with open(tp.HOLDINGS, encoding="utf-8") as _f:
            _hrow = next((h for h in json.load(_f)
                          if str(h.get("code") or "")[-6:] == code), {})
    except Exception:  # noqa: BLE001
        _hrow = {}
    un_grp = QGroupBox("解套参数（滚动T降成本 + 小批加仓 → 回本清仓）")
    un_lay = QFormLayout(un_grp)
    ed["unTRatio"] = QDoubleSpinBox(); ed["unTRatio"].setRange(0.1, 1.0)
    ed["unTRatio"].setDecimals(2); ed["unTRatio"].setSingleStep(0.1)
    ed["unTRatio"].setValue(float(_hrow.get("t_ratio") or 0.4))
    ed["unNoCut"] = QCheckBox("不止损（只降成本，不触发止损清仓）")
    ed["unNoCut"].setChecked(bool(_hrow.get("no_cut")))
    un_lay.addRow("滚动T仓比例", ed["unTRatio"])
    un_lay.addRow(ed["unNoCut"])
    un_lay.addRow(QLabel("纪律：滚动T+小批加仓摊薄成本 → 回本清仓；仅约束解套仓，不参与自动选股。"))
    swing_grp = QGroupBox("波段参数（趋势持有 · 见顶分批清）")
    sw_lay = QFormLayout(swing_grp)
    ed["swCapPrice"] = QDoubleSpinBox(); ed["swCapPrice"].setRange(0, 100000); ed["swCapPrice"].setDecimals(3)
    ed["swCapPrice"].setValue(float(_hrow.get("exit_cap_price") or 0))
    ed["swCapRatio"] = QSpinBox(); ed["swCapRatio"].setRange(0, 100)
    ed["swCapRatio"].setValue(int(_hrow.get("exit_cap_ratio") or 0))
    ed["swCapRatio"].setSuffix(" %")
    sw_lay.addRow("清仓上限价(0=不设)", ed["swCapPrice"])
    sw_lay.addRow("触发卖出比例", ed["swCapRatio"])
    sw_lay.addRow(QLabel("纪律：按趋势持有，见顶/触上限价分批清仓；不按日内分时频繁做T。"))
    manual_lbl = QLabel("手动模式：程序不自动买卖、不做T、不参与削仓。")
    manual_lbl.setWordWrap(True)
    _mode_extra = [(un_grp, ("un",)), (swing_grp, ("swing",)), (manual_lbl, ("manual",))]
    for _w, _ in _mode_extra:
        form.addRow(_w)

    def _apply_mode_visibility():
        nonlocal _tt_inserted
        _m = ed["opMode"].currentData()
        # 2026-12-29：整行 takeRow / insertRow，避免隐藏行仍留 6×7=42px 空行
        if _m == "tt" and not _tt_inserted:
            for _k, (_lbl, _w) in enumerate(_tt_rows):
                form.insertRow(_tt_start + _k, _lbl, _w)
            _tt_inserted = True
        elif _m != "tt" and _tt_inserted:
            for _k in range(len(_tt_rows) - 1, -1, -1):
                form.takeRow(_tt_start + _k)
            _tt_inserted = False
        for _r in range(form.rowCount()):
            _fi = form.itemAt(_r, QFormLayout.FieldRole)
            _si = form.itemAt(_r, QFormLayout.SpanningRole)
            _fw = _fi.widget() if _fi else (_si.widget() if _si else None)
            for _w, _modes in _mode_extra:
                if _fw is _w:
                    _vis = (_m in _modes)
                    if hasattr(form, "setRowVisible"):
                        form.setRowVisible(_r, _vis)
                    else:
                        _w.setVisible(_vis)
                    break
    ed["opMode"].currentIndexChanged.connect(lambda _i: _apply_mode_visibility())
    _apply_mode_visibility()

    # ── 2026-12-28：系统自算 ⇄ 用户设置 双值切换（同一组显示框，仅内容切换） ──
    _src_map = [
        ("spread", "spread", "v"), ("lot", "lot", "v"),
        ("lotMode", "lotMode", "i", ["static", "dynamic", "full_roll"]),
        ("rebuy", "rebuy", "i", ["auto", "always", "never"]),
        ("dir_bias", "dir_bias", "i", ["auto", "rts", "tbuy"]),
        ("min_sell_price", "minSell", "v"), ("sell_price_hi", "sellPriceHi", "v"),
        ("daily_max_sell_qty", "dailyMaxSell", "v"),
        ("buyback_target_price", "buybackTarget", "v"), ("rebuy_step", "rebuyStep", "v"),
        ("fwd_buy_below", "fwdBuyBelow", "v"), ("fwd_qty", "fwdQty", "v"),
        ("fwd_sell_price", "fwdSellPx", "v"), ("max_buy_price", "maxBuy", "v"),
    ]

    def _set_field(field, spec, val):
        key, kind = spec[1], spec[2]
        w = ed[key]
        if kind == "v":
            w.setValue(int(val or 0) if isinstance(w, QSpinBox) else float(val or 0))
        else:
            opts = spec[3]
            w.setCurrentIndex(opts.index(str(val or "auto").lower())
                              if str(val or "").lower() in opts else 0)

    def _get_field(spec):
        w = ed[spec[1]]
        if spec[2] == "v":
            return (float(w.value() or 0) or None)
        return spec[3][w.currentIndex()]

    def _mark_edit(field):
        if not _applying:
            _user_edits.add(field)

    for _spec in _src_map:
        _w = ed[_spec[1]]
        (_w.currentIndexChanged if _spec[2] == "i" else _w.valueChanged).connect(
            lambda _v, _f=_spec[0]: _mark_edit(_f))
    for _w in (ed["qtyMin"], ed["qtyMax"]):
        _w.valueChanged.connect(lambda _v: _mark_edit("sell_qty_range"))

    def _hdr_refresh():
        _basis = eff.get("basis") or ""
        if eff.get("calc_mode") == "intraday_live" and eff.get("window_hm"):
            _when = "统计分时 %s · %dm 当日实时（昨收仅参考）" % (
                eff.get("window_hm"), eff.get("bar_min") or 3)
        else:
            _when = "统计日期 %s" % (eff.get("as_of") or "—")
        hdr_lbl.setText("⚙ <b>%s(%s)</b> ｜ 当前显示：<b>%s</b> ｜ %s%s"
                        % (disp_name or "—", code,
                           "系统自算" if _view == "auto" else "用户设置",
                           _when,
                           (" ｜ " + _basis[:68]) if _basis else ""))
        hdr_btn.setText("⇄ 切换为%s" % ("用户设置" if _view == "auto" else "系统自算"))

    def _apply_view():
        nonlocal _applying
        _applying = True
        try:
            _vals = eff.get(_view) or {}
            for _spec in _src_map:
                _set_field(_spec[0], _spec, _vals.get(_spec[0]))
            _qr = _vals.get("sell_qty_range") or []
            if len(_qr) >= 2:
                ed["qtyMin"].setValue(int(_qr[0] or 0))
                ed["qtyMax"].setValue(int(_qr[1] or 0))
        finally:
            _applying = False
        _hdr_refresh()

    def _toggle_view():
        nonlocal _view
        _view = "user" if _view == "auto" else "auto"
        _apply_view()

    hdr_btn.clicked.connect(_toggle_view)
    _apply_view()

    def _same(a, b):
        if a in (None, 0, 0.0, "") and b in (None, 0, 0.0, ""):
            return True
        if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
            return list(a) == list(b)
        try:
            return abs(float(a) - float(b)) < 1e-9
        except Exception:  # noqa: BLE001
            return str(a) == str(b)

    # ── 2026-12-28：单票全面分析报告（M1~M7，默认应用；用户改过参数须点「应用报告参数」） ──
    import threading
    _orig = {"spread": float(ed["spread"].value()), "lot": int(ed["lot"].value()),
             "minSell": float(ed["minSell"].value()), "fwdBuyBelow": float(ed["fwdBuyBelow"].value()),
             "maxBuy": float(ed["maxBuy"].value())}
    _job = {"done": False, "doc": None, "err": None, "modified": False}

    def _user_modified():
        return (abs(ed["spread"].value() - _orig["spread"]) > 1e-9
                or int(ed["lot"].value()) != _orig["lot"]
                or abs(ed["minSell"].value() - _orig["minSell"]) > 1e-9
                or abs(ed["fwdBuyBelow"].value() - _orig["fwdBuyBelow"]) > 1e-9
                or abs(ed["maxBuy"].value() - _orig["maxBuy"]) > 1e-9)

    def _sync_report_ed(sugg):
        for _k, _f in (("spread", "spread"), ("lot", "lot"),
                       ("minSell", "min_sell_price"), ("fwdBuyBelow", "fwd_buy_below")):
            if sugg.get(_f) is not None and _k in ed:
                ed[_k].setValue(float(sugg[_f]))
        _orig.update(spread=float(ed["spread"].value()), lot=int(ed["lot"].value()),
                     minSell=float(ed["minSell"].value()),
                     fwdBuyBelow=float(ed["fwdBuyBelow"].value()))

    def _on_deep_report():
        try:
            from analysis import stock_deep_analysis as SDA
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(d, "全面分析不可用", str(e)[:160])
            return
        _job.update(done=False, doc=None, err=None, modified=_user_modified())

        def _run():
            try:
                _job["doc"] = SDA.analyze(code, apply_profile=not _job["modified"])
            except Exception as e:  # noqa: BLE001
                _job["err"] = str(e)
            finally:
                _job["done"] = True

        threading.Thread(target=_run, daemon=True).start()
        _btn_report.setEnabled(False)
        rpt = QDialog(d)
        rpt.setWindowTitle("全面分析报告 · %s" % code)
        rpt.setWindowFlags(rpt.windowFlags() | Qt.WindowMinimizeButtonHint | Qt.WindowMaximizeButtonHint)
        rpt.setSizeGripEnabled(True)
        rpt.resize(960, 740)
        rlay = QVBoxLayout(rpt)
        rtxt = QTextEdit(rpt)
        rtxt.setReadOnly(True)
        rtxt.setPlainText("⏳ 正在生成 %s 全面分析报告（本地量化 + CodeBuddy/LLM 产业段，约 10~25 秒）…" % code)
        rlay.addWidget(rtxt, 1)
        rbb = QDialogButtonBox()
        _btn_apply_rpt = QPushButton("💾 应用报告参数")
        _btn_apply_rpt.setEnabled(False)
        _btn_close_rpt = QPushButton("关闭")
        rbb.addButton(_btn_apply_rpt, QDialogButtonBox.AcceptRole)
        rbb.addButton(_btn_close_rpt, QDialogButtonBox.RejectRole)
        rlay.addWidget(rbb)
        _btn_close_rpt.clicked.connect(rpt.reject)

        def _poll():
            if not _job["done"]:
                return
            _timer.stop()
            _btn_report.setEnabled(True)
            if _job["err"] or not _job["doc"] or _job["doc"].get("error"):
                rtxt.setPlainText("分析失败：%s" % (_job["err"] or (_job["doc"] or {}).get("error")))
                return
            rtxt.setPlainText(SDA.to_markdown(_job["doc"]))
            _btn_apply_rpt.setEnabled(True)
            if _job["modified"]:
                _btn_apply_rpt.setText("💾 应用报告参数（覆盖我改的值）")
            else:
                _btn_apply_rpt.setText("💾 应用报告参数（已默认应用）")

        _timer = QTimer(rpt)
        _timer.timeout.connect(_poll)
        _timer.start(200)
        rpt.exec_()
        if rpt.result() == QDialog.Accepted and (_job.get("doc") or {}).get("M5_t_params"):
            _sugg = _job["doc"]["M5_t_params"].get("suggested") or {}
            _patch = {k: v for k, v in _sugg.items() if k in (
                "spread", "lot", "min_sell_price", "fwd_buy_below",
                "fwd_offset_ticks", "fwd_vr_shrink", "fwd_vr_expand",
                "timing_bucket_min", "timing_hot_amp", "timing_cold_amp")}
            if _patch:
                STP.update(code, _patch)
            _sync_report_ed(_patch)

    bb = QDialogButtonBox()
    _btn_min = QPushButton("📥 收起")
    _btn_min.setToolTip("最小化到任务栏，可从任务栏点回")
    _btn_min.clicked.connect(d.showMinimized)
    bb.addButton(_btn_min, QDialogButtonBox.ActionRole)
    _btn_report = QPushButton("📋 全面分析报告")
    _btn_report.clicked.connect(_on_deep_report)
    bb.addButton(_btn_report, QDialogButtonBox.ActionRole)
    bb.addButton(btn_bt, QDialogButtonBox.ActionRole)   # 与「保存参数」同一行
    _btn_save = QPushButton("💾 保存参数")
    _btn_save.setDefault(True)
    _btn_cancel = QPushButton("取消")
    bb.addButton(_btn_save, QDialogButtonBox.AcceptRole)
    bb.addButton(_btn_cancel, QDialogButtonBox.RejectRole)
    _btn_save.clicked.connect(d.accept)
    _btn_cancel.clicked.connect(d.reject)
    outer.addWidget(bb)
    _do_bt()   # 打开即先算一次回测参考
    if d.exec_() != QDialog.Accepted:
        return
    _new_mode = ed["opMode"].currentData() or "manual"
    _extra = {}
    if _new_mode == "un":
        _extra = {"t_ratio": ed["unTRatio"].value(), "no_cut": bool(ed["unNoCut"].isChecked())}
    elif _new_mode == "swing":
        _extra = {"exit_cap_price": (ed["swCapPrice"].value() or None),
                  "exit_cap_ratio": (ed["swCapRatio"].value() or None)}
    _save_holding_op_mode(code, _new_mode, _extra)
    patch = {
        "spread": (ed["spread"].value() or None),
        "lot": (ed["lot"].value() or None),
        "rebuy": ["auto", "always", "never"][ed["rebuy"].currentIndex()],
        "dir_bias": ["auto", "rts", "tbuy"][ed["dir_bias"].currentIndex()],
        "enabled": (_new_mode == "tt"),
        "lotMode": ["static", "dynamic", "full_roll"][ed["lotMode"].currentIndex()],
        "min_sell_price": (ed["minSell"].value() or None),
        "max_buy_price": (ed["maxBuy"].value() or None),
        "sell_price_hi": (ed["sellPriceHi"].value() or None),
        "sell_qty_range": ([ed["qtyMin"].value(), ed["qtyMax"].value()]
                           if ed["qtyMax"].value() > 0 else None),
        "daily_max_sell_qty": (ed["dailyMaxSell"].value() or None),
        "buyback_target_price": (ed["buybackTarget"].value() or None),
        "rebuy_step": (ed["rebuyStep"].value() or None),
        "fwd_buy_below": (ed["fwdBuyBelow"].value() or None),
        "fwd_qty": (ed["fwdQty"].value() or None),
        "fwd_sell_price": (ed["fwdSellPx"].value() or None),
    }
    # 2026-12-28：按「系统自算 / 用户设置」来源写回参数与用户设置标记
    if AP is not None:
        _now = {_s[0]: _get_field(_s) for _s in _src_map}
        _now["sell_qty_range"] = patch["sell_qty_range"]
        _auto = eff.get("auto") or {}
        if _view == "auto" and not _user_edits:
            for _k in AP.USER_FIELDS:
                if _k in _now:
                    patch[_k] = _now[_k]
            AP.clear_user_set(code)
        else:
            _changed = [k for k in AP.USER_FIELDS
                        if k in _now and not _same(_now[k], _auto.get(k))]
            for _k in AP.USER_FIELDS:
                patch[_k] = _now[_k] if _k in _changed else _auto.get(_k)
            if _changed:
                AP.mark_user_set(code, _changed)
            else:
                AP.clear_user_set(code)
    try:
        STP.update(code, patch)
        save_full_roll_abandon_cfg(code, {
            "mode": ["off", "auto", "ticks", "pct"][ed["abandonMode"].currentIndex()],
            "ticks": ed["abandonTicks"].value(),
            "pct": ed["abandonPct"].value(),
            "cap_ticks": ed["deferCapTicks"].value(),
            "max_wait": ed["deferMaxWait"].value(),
        })
        if _TC and _timing_dirty["v"]:
            _qt = ed["cutoff"].time()
            _TC.save_user_timing(
                reverse_t_cutoff_hm=_qt.hour() * 100 + _qt.minute(),
                bucket_min=_TC.BUCKET_MINUTES_CANDIDATES[ed["bucketMin"].currentIndex()],
                slope_window_min=ed["slopeWin"].value(),
                slope_min_pct=ed["slopePct"].value(),
                slope_min_consistency=ed["slopeCons"].value() / 100.0,
                sell_replace_ticks=ed["sellReplaceTicks"].value(),
                sell_replace_mode="pct" if ed["sellReplaceMode"].currentIndex() == 1 else "ticks")
        if hasattr(parent, "setToolTip"):
            parent.setToolTip("%s 做T参数已保存" % code)
    except Exception as e:  # noqa: BLE001
        QMessageBox.warning(parent, "保存失败", str(e)[:120])


def open_holding_manage_dialog(parent, code6):
    """通用「持仓管理」面板（持仓页双击/右键入口，2026-12-29）。

    优先显示 smalltools/t/holding_plan_stats.compute() 的系统默认参数（按票量能/成交额/
    成交量趋势/均线/上证情景 + 588170 QMT 1m 定稿口径统计），用户可逐项修改并保存到
    data/records/holding_plan_user.json；支持「系统默认 / 用户设置」一键切换与恢复默认。
    """
    code = str(code6 or "")[-6:]
    if not code:
        return
    from ui.paths import repo_data_dir
    from t import holding_plan_stats as HPS
    user_path = repo_data_dir("records/holding_plan_user.json")

    def _read_users():
        try:
            with open(user_path, encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except Exception:  # noqa: BLE001
            return {}

    def _write_users(d):
        os.makedirs(os.path.dirname(user_path), exist_ok=True)
        tmp = user_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, user_path)

    try:
        doc = HPS.compute(code)
    except Exception as e:  # noqa: BLE001
        QMessageBox.warning(parent, "统计不可用", str(e)[:160])
        return
    if doc.get("error"):
        QMessageBox.warning(parent, "统计不足", "%s：%s" % (code, doc["error"]))
        return
    plan0 = dict(doc.get("plan") or {})
    st = doc.get("stats") or {}
    users = _read_users()
    user_patch = dict(users.get(code) or {})
    disp_name = resolve_name(code, fallback=doc.get("name") or "")

    d = QDialog(parent)
    d.setWindowTitle("持仓管理 · %s(%s)" % (disp_name or code, code))
    d.setWindowFlags(Qt.Window | Qt.WindowMinimizeButtonHint | Qt.WindowMaximizeButtonHint
                     | Qt.WindowCloseButtonHint)
    d.setModal(True)
    d.setSizeGripEnabled(True)
    d.setMinimumSize(840, 620)
    d.resize(1060, 860)
    d.setStyleSheet(
        "QGroupBox { font-weight:bold; margin-top:10px; padding:10px 10px 8px 10px;"
        " border:1px solid #d0d7de; border-radius:6px; }"
        "QGroupBox::title { subcontrol-origin:margin; left:10px; padding:0 4px; }"
        "QFormLayout { spacing:6px; }"
        "QDoubleSpinBox, QSpinBox, QTimeEdit, QLineEdit { min-width:96px; padding:2px 4px; }")
    outer = QVBoxLayout(d)
    outer.setContentsMargins(10, 8, 10, 8)
    outer.setSpacing(6)
    hdr = QHBoxLayout()
    hdr_lbl = QLabel()
    hdr_lbl.setWordWrap(True)
    hdr_status = QLabel("")
    hdr_status.setStyleSheet("color:#7DD3FC;")
    hdr_status.setWordWrap(True)
    btn_view = QPushButton("⇄ 切换：系统默认 / 用户设置")
    btn_view.setToolTip("来回切换显示「系统默认统计值」与「用户修改值」，保存时写回当前显示的一套")
    hdr.addWidget(hdr_lbl, 1)
    hdr.addWidget(hdr_status)
    hdr.addWidget(btn_view)
    outer.addLayout(hdr)
    # 2026-12-30：个股持仓管理引用当日 3m 分时作加减仓/做T只读参考；主决策仍以大盘+板块+个股趋势为重
    try:
        from t import intraday_ref as _IR
        _ref = _IR.holding_ref(code)
        ref_lbl = QLabel(_ref["text"])
        ref_lbl.setWordWrap(True)
        ref_lbl.setStyleSheet("color:#93C5FD;")
        outer.addWidget(ref_lbl)
    except Exception:  # noqa: BLE001
        pass
    # 2026-12-30：人工减仓意图状态行 + 显式模式/买回触发价控件
    try:
        from t import manual_intent as _MI
        _mi_cur = _MI.active(code) or {}
        mi_lbl = QLabel(_MI.status_line(code))
        mi_lbl.setWordWrap(True)
        mi_lbl.setStyleSheet("color:#FCD34D;")
        outer.addWidget(mi_lbl)
        _mi_row = QHBoxLayout()
        _mi_mode = QComboBox()
        _mi_mode.addItems(["暂不买回", "隔日反T买回"])
        _mi_mode.setCurrentIndex(1 if _mi_cur.get("mode") == "overnight_reverse_t" else 0)
        _mi_px = QDoubleSpinBox()
        _mi_px.setRange(0.0, 100000.0)
        _mi_px.setDecimals(3)
        _mi_px.setValue(float(_mi_cur.get("buyback_price") or 0))
        _mi_qty = QSpinBox()
        _mi_qty.setRange(0, 10000000)
        _mi_qty.setValue(int(_mi_cur.get("buyback_qty") or 0))
        _mi_save = QPushButton("保存意图")
        _mi_clear = QPushButton("解除意图")

        def _save_mi():
            _mode = "overnight_reverse_t" if _mi_mode.currentIndex() == 1 else "temporary_defensive"
            _MI.set_intent(code, _mode, _mi_px.value(), _mi_qty.value())
            mi_lbl.setText(_MI.status_line(code) or "无生效意图")

        def _clear_mi():
            _MI.clear(code)
            mi_lbl.setText(_MI.status_line(code) or "无生效意图")

        _mi_save.clicked.connect(_save_mi)
        _mi_clear.clicked.connect(_clear_mi)
        _mi_row.addWidget(QLabel("意图"))
        _mi_row.addWidget(_mi_mode)
        _mi_row.addWidget(QLabel("买回价"))
        _mi_row.addWidget(_mi_px)
        _mi_row.addWidget(QLabel("股数"))
        _mi_row.addWidget(_mi_qty)
        _mi_row.addWidget(_mi_save)
        _mi_row.addWidget(_mi_clear)
        _mi_row.addStretch(1)
        outer.addLayout(_mi_row)
    except Exception:  # noqa: BLE001
        pass
    # 2026-12-31：单票「寻找机会卖出」意图（盈利≥2% 后按量能/成交额/MACD/KDJ/OBV/BB 拐点卖）
    try:
        from t import seek_sell as _SS
        _ss_cur = _SS.active(code)
        _ss_row = QHBoxLayout()
        _ss_chk = QCheckBox("寻找机会卖出（按下方最低浮盈寻高卖；MACD/KDJ/OBV/BB/量能走弱即使未达也可卖）")
        _ss_chk.setChecked(bool(_ss_cur))
        _ss_pct = QDoubleSpinBox()
        _ss_pct.setRange(0.0, 50.0); _ss_pct.setDecimals(1); _ss_pct.setSuffix(" %")
        _ss_pct.setValue(float(_ss_cur.get("min_gain_pct") or 2.0))
        _ss_save = QPushButton("保存卖出意图")
        _ss_clear = QPushButton("解除卖出意图")

        def _save_ss():
            if _ss_chk.isChecked():
                _SS.set_intent(code, True, _ss_pct.value())
            else:
                _SS.set_intent(code, False)
            QMessageBox.information(d, "寻找机会卖出", _SS.status_line(code) or "已解除")

        def _clear_ss():
            _SS.set_intent(code, False)
            _ss_chk.setChecked(False)
            QMessageBox.information(d, "寻找机会卖出", "已解除")

        _ss_save.clicked.connect(_save_ss)
        _ss_clear.clicked.connect(_clear_ss)
        for _w in (_ss_chk, QLabel("最低浮盈"), _ss_pct, _ss_save, _ss_clear):
            _ss_row.addWidget(_w)
        _ss_row.addStretch(1)
        outer.addLayout(_ss_row)
    except Exception:  # noqa: BLE001
        pass
    # 2026-12-30：统一做T模式（自动推断 / 用户选择）与公共自适应股数展示
    try:
        from t import t_mode as _TM
        from t import t_lot as _LOT
        _tm_rec = _TM.effective(code)
        tm_lbl = QLabel(_TM.status_line(code, _tm_rec))
        tm_lbl.setWordWrap(True)
        tm_lbl.setStyleSheet("color:#86EFAC;")
        outer.addWidget(tm_lbl)
        _lot_lbl = QLabel(_LOT.status_line(code))
        _lot_lbl.setWordWrap(True)
        _lot_lbl.setStyleSheet("color:#A5B4FC;")
        outer.addWidget(_lot_lbl)
        _tm_row = QHBoxLayout()
        _tm_combo = _RadioGroup()
        for _m in _TM.MODES:
            _tm_combo.addItem(_TM.LABEL[_m], _m)
        _tm_combo.setCurrentIndex(_TM.MODES.index(_tm_rec.get("user_choice") or "AUTO"))
        _tm_apply = QPushButton("应用做T模式")
        _tm_refresh = QPushButton("⟳ 刷新推荐")

        def _refresh_tm():
            _r = _TM.effective(code)
            tm_lbl.setText(_TM.status_line(code, _r))
            _lot_lbl.setText(_LOT.status_line(code))
            try:
                mi_lbl.setText(_MI.status_line(code) or "无生效意图")
            except Exception:  # noqa: BLE001
                pass

        def _apply_tm():
            _m = _tm_combo.currentData()
            _r = _TM.set_user_choice(code, _m)
            if _r and _r.get("effective") == "OVERNIGHT_REVERSE":
                _TM.sync_intent(code)
            _refresh_tm()

        _tm_apply.clicked.connect(_apply_tm)
        _tm_refresh.clicked.connect(_refresh_tm)
        _tm_row.addWidget(QLabel("做T模式"))
        _tm_row.addWidget(_tm_combo)
        _tm_row.addWidget(_tm_apply)
        _tm_row.addWidget(_tm_refresh)
        _tm_row.addStretch(1)
        outer.addLayout(_tm_row)
        _tm_timer = QTimer(d)
        _tm_timer.setInterval(60000)
        _tm_timer.timeout.connect(_refresh_tm)
        _tm_timer.start()
        # 2026-12-31：共同算法参数只读摘要（编辑统一在「操作参数」面板，避免双处冲突）
        from t import t_mode_config as _CFG
        _pc = _CFG.effective(code)
        _pcfg_lbl = QLabel("模式参数 A%.1f%%/量%.1f · B轨%.2f/量%.1f · 止盈%.1f%%/止损%.1f%%" % (
            float(_pc["early_a_rally_min_pct"]), float(_pc["early_a_vol_min"]),
            float(_pc["early_b_boll_k"]), float(_pc["early_b_vol_min"]),
            float(_pc["early_take_profit_pct"]), float(_pc["early_stop_pct"])))
        _pcfg_lbl.setStyleSheet("color:#93C5FD;")
        outer.addWidget(_pcfg_lbl)
    except Exception:  # noqa: BLE001
        pass
    _scroll = QScrollArea(d)
    _scroll.setWidgetResizable(True)
    _scroll.setFrameShape(QScrollArea.NoFrame)
    _inner = QWidget(_scroll)
    form = QFormLayout(_inner)
    form.setContentsMargins(6, 4, 6, 4)
    form.setHorizontalSpacing(14)
    form.setVerticalSpacing(7)
    form.setLabelAlignment(Qt.AlignLeft | Qt.AlignTop)
    _scroll.setWidget(_inner)
    outer.addWidget(_scroll, 1)

    ed = {}
    _dirty = set()
    _applying = False
    _view = "user" if user_patch else "auto"
    # UI 显示百分比（plan 中 t_gap 为小数，其余 *_pct 已是百分数）
    _SCALE = {"t_gap": 100.0}

    def _mark(key):
        if not _applying:
            _dirty.add(key)
            hdr_status.setText("已修改 %d 项（保存后写入用户设置）" % len(_dirty))

    def _num(key, lo=0, hi=100000000, dec=0, step=1, suffix="", field_w=128):
        w = QDoubleSpinBox() if dec else QSpinBox()
        w.setRange(lo, hi)
        if dec:
            w.setDecimals(dec)
        w.setSingleStep(step)
        if suffix:
            w.setSuffix(suffix)
        w.setFixedWidth(field_w)
        w.valueChanged.connect(lambda _v, k=key: _mark(k))
        ed[key] = w
        return w

    def _chk(key, text, field_w=128):
        w = QCheckBox(text)
        w.setFixedWidth(field_w)
        w.stateChanged.connect(lambda _v, k=key: _mark(k))
        ed[key] = w
        return w

    def _line(key, field_w=128):
        w = QLineEdit()
        w.setFixedWidth(field_w)
        w.textChanged.connect(lambda _v, k=key: _mark(k))
        ed[key] = w
        return w

    def _group(title):
        gb = QGroupBox(title)
        gv = QVBoxLayout(gb)
        gv.setContentsMargins(8, 8, 8, 4)
        gv.setSpacing(4)
        form.addRow(gb)
        return gv

    # ① 持仓概览（只读统计）
    g1 = _group("持仓概览 · 系统统计（量能 / 成交额 / 趋势）")
    qty = int(doc.get("qty") or 0)
    avail = int(doc.get("available") or qty)
    cost = float(doc.get("cost") or 0)
    cur = float(doc.get("close") or 0)
    pnl = (cur - cost) * qty
    pnl_pct = ((cur / cost - 1) * 100) if cost > 0 else 0
    r1 = QHBoxLayout()
    r1.setSpacing(18)
    for txt in (
        "持仓 %d 股 / 可用 %d 股" % (qty, avail),
        "成本 %.3f → 现价 %.3f" % (cost, cur),
        "浮盈亏 %+.0f（%+.2f%%）" % (pnl, pnl_pct),
    ):
        r1.addWidget(QLabel(txt))
    r1.addStretch(1)
    g1.addLayout(r1)
    r2 = QHBoxLayout()
    r2.setSpacing(18)
    for txt in (
        "成交额 %.2f亿 / 20日 %.2f亿（%s，%.2fx，250日分位 %.1f%%）"
        % (st.get("amount", 0) / 1e8, st.get("amount_ma20", 0) / 1e8,
           st.get("amount_trend", "—"), st.get("amount_vs_ma20", 0), st.get("amount_pct250", 0)),
        "MA5 %.3f / MA20 %.3f / MA60 %.3f · 60日位置 %.0f%%"
        % (st.get("ma5", 0), st.get("ma20", 0), st.get("ma60", 0), st.get("pos60", 0)),
        "上证 %.2f（%s）" % (st.get("sse_close", 0), st.get("sse_zone", "—")),
    ):
        r2.addWidget(QLabel(txt))
    r2.addStretch(1)
    g1.addLayout(r2)

    # ② 长期底仓
    g2 = _group("长期底仓（守产业逻辑，不因回踩 3200~3400 减仓）")
    ed["base_qty_lbl"] = QLabel("")
    g2.addLayout(_field_row([
        ("长期底仓 %", _num("base_ratio", 0, 100, 0, 5, "%")),
        ("底仓股数", ed["base_qty_lbl"]),
    ]))

    # ③ 每日做T
    g3 = _group("每日做T（QMT 1m | A 单档固定 · 低开正T / 高开反T）")
    g3.addLayout(_field_row([
        ("启用做T", _chk("t_enabled", "启用", 96)),
        ("每日做T股数", _num("t_qty", 0, max(10000000, qty * 2), 0, 100)),
    ]))
    g3.addLayout(_field_row([
        ("缺口阈值 %", _num("t_gap", 0.0, 5.0, 3, 0.1)),
        ("挂单偏移 %", _num("t_offset_pct", 0.0, 10.0, 3, 0.1)),
    ]))
    g3.addLayout(_field_row([
        ("目标差价 %", _num("t_target_pct", 0.0, 20.0, 3, 0.1)),
        ("每日最多轮数", _num("t_max_rounds", 1, 10, 0, 1)),
    ]))
    ed["t_cutoff"] = QTimeEdit()
    ed["t_cutoff"].setDisplayFormat("HH:mm")
    ed["t_cutoff"].setFixedWidth(128)
    ed["t_cutoff"].timeChanged.connect(lambda _v: _mark("t_cutoff"))
    g3.addLayout(_field_row([
        ("截止平仓时间", ed["t_cutoff"]),
        ("未达标收盘平", _chk("t_eod_flat", "收盘平", 96)),
    ]))
    g3.addLayout(_field_row([
        ("T利润转加仓池", _chk("t_profit_to_add_pool", "转入", 96)),
        ("做T适用性", QLabel(plan0.get("t_note") or "持仓满足做T最小规模")),
    ]))
    try:
        from t import holding_plan_params as _HPP
        _lot, _lot_src = _HPP.effective_lot(code)
        _eff_txt = "%d 股（%s）· 保存即时生效" % (_lot, _lot_src)
    except Exception:  # noqa: BLE001
        _eff_txt = "—"
    g3.addLayout(_field_row([("后台实际生效股数", QLabel(_eff_txt))]))

    # ④ 加仓一档（2026-12-29：加仓要慢，须低位 + 大盘冰点/三类买点确认）
    g4 = _group("加仓一档（加仓要慢：低位 + 大盘冰点/三类买点 + 连续不创新低）")
    g4.addLayout(_field_row([
        ("加仓一档股数", _num("add1_qty", 0, max(10000000, qty * 3), 0, 100)),
        ("上证下限", _num("add1_sse_lo", 0, 10000, 0, 50)),
    ]))
    g4.addLayout(_field_row([
        ("上证上限", _num("add1_sse_hi", 0, 10000, 0, 50)),
        ("连续不新低天数", _num("add1_no_new_low_days", 1, 30, 0, 1)),
    ]))
    g4.addLayout(_field_row([
        ("分批笔数", _num("add1_batches", 1, 10, 0, 1)),
        ("每笔股数", _num("add1_per_batch", 0, max(10000000, qty * 3), 0, 100)),
    ]))
    g4.addLayout(_field_row([("均线条件", _line("add1_ma"))]))

    # ⑤ 加仓二档
    g5 = _group("加仓二档（上证破 3200 恐慌段 · 只用T利润/新增现金，不融资）")
    g5.addLayout(_field_row([
        ("加仓二档股数", _num("add2_qty", 0, max(10000000, qty * 3), 0, 100)),
        ("上证破位阈值", _num("add2_sse_below", 0, 10000, 0, 50)),
    ]))
    g5.addLayout(_field_row([
        ("单日最大接货", _num("add2_daily_cap", 0, max(10000000, qty * 3), 0, 100)),
        ("资金来源", QLabel("T利润 / 新增现金（不融资）")),
    ]))

    # ⑥ 防守 / 暂停（2026-12-29：减仓要快、加仓要慢）
    g6 = _group("防守 / 暂停（减仓要快：跌破MA20且下行即快速降仓，加仓要慢）")
    g6.addLayout(_field_row([
        ("跌破MA20降仓%", _num("derisk_ratio", 0, 100, 0, 5, "%")),
        ("降仓停加仓", _chk("derisk_pause_add", "停加仓", 96)),
    ]))
    g6.addLayout(_field_row([
        ("恢复确认天数", _num("recover_days", 1, 30, 0, 1)),
        ("恢复需买点/冰点", _chk("recover_need_buy_point", "需确认", 96)),
    ]))
    g6.addLayout(_field_row([
        ("上证反抽减仓", _num("def_sse_rebound", 0, 10000, 0, 50)),
        ("回本价", _num("def_breakeven", 0.0, 100000.0, 3, 0.1)),
    ]))
    g6.addLayout(_field_row([
        ("单周急涨 %", _num("def_week_gain_pct", 0.0, 100.0, 1, 1.0)),
        ("连亏笔数", _num("def_t_loss_streak", 1, 30, 0, 1)),
    ]))
    g6.addLayout(_field_row([
        ("月T亏损上限元", _num("def_t_month_loss", 0, 1000000, 0, 100)),
        ("暂停天数", _num("def_pause_days", 1, 60, 0, 1)),
    ]))

    # ⑦ 量能暂停
    g7 = _group("量能再缩暂停加仓")
    g7.addLayout(_field_row([
        ("20日均量比阈值", _num("vol_pause_ratio", 0.0, 2.0, 2, 0.05, "x")),
        ("观测天数", _num("vol_pause_days", 1, 30, 0, 1)),
    ]))

    # ⑧ 统计依据（可复制）
    g8 = _group("统计依据（量能 / 成交额 / 均线 / 上证情景 / 做T回测）")
    basis = QTextEdit()
    basis.setReadOnly(True)
    basis.setMaximumHeight(150)
    basis.setPlainText(doc.get("basis") or "")
    g8.addWidget(basis)

    def _values():
        return dict(plan0, **user_patch) if _view == "user" else dict(plan0)

    def _refresh_base_qty():
        try:
            ed["base_qty_lbl"].setText("≈ %d 股" % int(round(qty * ed["base_ratio"].value() / 100.0)))
        except Exception:  # noqa: BLE001
            pass
    ed["base_ratio"].valueChanged.connect(lambda _v: _refresh_base_qty())

    def _set_view(v):
        nonlocal _view
        _view = v
        _applying = True
        vals = _values()
        for k, w in ed.items():
            if k.endswith("_lbl") or k == "t_cutoff":
                continue
            if k not in vals:
                continue
            val = vals[k] * _SCALE[k] if k in _SCALE else vals[k]
            if isinstance(w, QCheckBox):
                w.setChecked(bool(val))
            elif isinstance(w, QLineEdit):
                w.setText(str(val))
            else:
                w.setValue(float(val) if isinstance(w, QDoubleSpinBox) else int(round(float(val))))
        hhmm = str(vals.get("t_cutoff") or "14:45").split(":")
        try:
            ed["t_cutoff"].setTime(QTime(int(hhmm[0]), int(hhmm[1]) if len(hhmm) > 1 else 0))
        except Exception:  # noqa: BLE001
            pass
        _applying = False
        _dirty.clear()
        _refresh_base_qty()
        btn_view.setText("⇄ 切换：%s（点此切换）" % ("用户设置" if v == "user" else "系统默认"))
        hdr_status.setText("当前显示：%s%s" % (
            "用户修改值" if v == "user" else "系统默认统计值",
            "｜%s" % plan0.get("t_note") if plan0.get("t_note") else ""))

    def _toggle_view():
        _set_view("user" if _view == "auto" else "auto")

    btn_view.clicked.connect(_toggle_view)
    _set_view(_view)

    bb = QDialogButtonBox(d)
    btn_restat = QPushButton("🔬 重新统计")
    btn_reset = QPushButton("↺ 恢复系统默认")
    btn_min = QPushButton("📥 收起")
    btn_save = QPushButton("💾 保存参数")
    btn_cancel = QPushButton("取消")
    bb.addButton(btn_restat, QDialogButtonBox.ActionRole)
    bb.addButton(btn_reset, QDialogButtonBox.ActionRole)
    bb.addButton(btn_min, QDialogButtonBox.ActionRole)
    bb.addButton(btn_save, QDialogButtonBox.AcceptRole)
    bb.addButton(btn_cancel, QDialogButtonBox.RejectRole)
    outer.addWidget(bb)

    def _on_restat():
        btn_restat.setEnabled(False)
        hdr_status.setText("⏳ 正在按最新量能/成交额/日线重新统计…")
        QApplication.processEvents()
        try:
            new_doc = HPS.compute(code, force=True)
            if new_doc.get("error"):
                raise RuntimeError(new_doc["error"])
            plan0.clear()
            plan0.update(new_doc.get("plan") or {})
            basis.setPlainText(new_doc.get("basis") or "")
            hdr_status.setText("✅ 已按最新数据重算默认参数（%s）" % time.strftime("%H:%M:%S"))
            _set_view("auto")
        except Exception as e:  # noqa: BLE001
            hdr_status.setText("重算失败：%s" % str(e)[:100])
        finally:
            btn_restat.setEnabled(True)

    def _on_reset():
        us = _read_users()
        if code in us:
            us.pop(code, None)
            _write_users(us)
        _set_view("auto")
        hdr_status.setText("↺ 已恢复系统默认参数")

    btn_restat.clicked.connect(_on_restat)
    btn_reset.clicked.connect(_on_reset)
    btn_min.clicked.connect(d.showMinimized)
    btn_cancel.clicked.connect(d.reject)

    def _on_save():
        patch = {}
        for k, w in ed.items():
            if k.endswith("_lbl") or k == "t_cutoff":
                continue
            if isinstance(w, QCheckBox):
                patch[k] = bool(w.isChecked())
            elif isinstance(w, QLineEdit):
                patch[k] = str(w.text()).strip()
            else:
                v = float(w.value()) / _SCALE.get(k, 1.0)
                patch[k] = round(v, 6) if isinstance(w, QDoubleSpinBox) else int(round(v))
        hhmm = ed["t_cutoff"].time()
        patch["t_cutoff"] = "%02d:%02d" % (hhmm.hour(), hhmm.minute())
        diff = {}
        for k, v in patch.items():
            old = plan0.get(k)
            if isinstance(old, (int, float)) and isinstance(v, (int, float)):
                if abs(float(old) - float(v)) > 1e-9:
                    diff[k] = v
            elif old != v:
                diff[k] = v
        us = _read_users()
        if _view == "auto" and not _dirty and not diff:
            us.pop(code, None)
            _write_users(us)
            hdr_status.setText("✅ 已恢复纯系统默认（无用户覆盖）")
            QTimer.singleShot(300, d.accept)
            return
        merged = dict(us.get(code) or {})
        merged.update(diff)
        if merged:
            us[code] = merged
        else:
            us.pop(code, None)
        _write_users(us)
        if hasattr(parent, "setToolTip"):
            parent.setToolTip("%s 持仓管理参数已保存（%d 项覆盖）" % (code, len(merged)))
        d.accept()

    btn_save.clicked.connect(_on_save)
    d.exec_()


class AccountOverviewTab(QWidget):
    """账户工作台（2026-11-02 按 APK 账户页 9 列改版）。

    对齐 APK `UnwindWorkbenchFragment`：
      · 表头 9 列：账户 | 操作 | 持仓 | 成本 | 盈亏 | 振幅 | 适宜度 | 操作方式 | 参数 | 备注；
      · 账户行 = 账户级汇总（持仓N只 / 加权成本 / 账户盈亏% / 振幅均值 / 可T只数 / 成功率）；
      · 双击「账户名」→ 账户编辑；点账户行其它列 → 折叠/展开下面股票行（不加三角）；
      · 双击股票行 → 该票历史做T明细。
    """

    HEAD = ["账户", "操作", "持仓", "成本", "盈亏", "振幅", "适宜度", "操作方式", "参数", "备注"]
    WIDTH = [110, 150, 55, 80, 60, 55, 90, 140, 260, 270]
    # 2026-12-27：账户行按账户配色（暗色主题下浅橙底+浅灰字发白看不清），操作方式下拉同色对齐
    ACC_COLORS = {
        "MidTermQuant": ("#17324D", "#64B5F6"),   # 中线量化 · 深蓝
        "main": ("#16402E", "#81C784"),           # APK精选 · 深绿
        "qmt_live": ("#47243E", "#F48FB1"),       # QMT实盘 · 深紫红
        "paper": ("#16402E", "#69F0AE"),          # paper模拟盘 · 深绿
    }

    @classmethod
    def _acc_colors(cls, account, label=""):
        key = str(account or "")
        if key in cls.ACC_COLORS:
            return cls.ACC_COLORS[key]
        for k, v in cls.ACC_COLORS.items():
            if k and (k.lower() in str(label or "").lower()):
                return v
        return ("#1B3A5C", "#64B5F6")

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
        # 2026-12-25：切页刷新节流 30s（原来 3s 导致来回切页反复起后台线程）
        if (not getattr(self, "_loading", False)
                and time.time() - self._last_auto_ts > AUTO_REFRESH_MS / 1000.0):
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
        # 2026-12-29：持仓页统一入口改为「持仓管理」（做T参数只在「自动交易→账户管理」打开）
        self.btn_tprof = QPushButton("持仓管理")
        self.btn_tprof.setToolTip("按量能/成交额/趋势统计生成的通用持仓管理方案：底仓/每日做T/加仓/防守，默认系统值可改")
        self.btn_tprof.clicked.connect(self._edit_holding_manage)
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
        # 2026-12-27 持仓右键 → 选股自动单 / 做T参数 / 切换持仓操作方式
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._on_context_menu)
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
        self._last_auto_ts = time.time()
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
        _acc = next((str(x.get("account") or "") for x in rs if x.get("account")), "")
        _bg, _fg = self._acc_colors(_acc, g.get("label") or "")
        for c, txt in enumerate(cells):
            it = QTableWidgetItem(txt)
            it.setBackground(QColor(_bg))
            it.setForeground(QColor(_fg))
            if c == 0:
                f = QFont()
                f.setBold(True)
                it.setFont(f)
                it.setToolTip("双击：编辑该账户持仓")
            if c == 4 and txt.startswith("+"):
                it.setForeground(QColor("#FF8A80"))
            elif c == 4 and txt.startswith("-"):
                it.setForeground(QColor("#69F0AE"))
            self.table.setItem(row, c if c <= 6 else c + 1, it)
        self._row_owner.append(-1)
        # 2026-12-23 用户口径：账户行也可选操作方式 —— 选一次，账户内全部持仓按该方式执行
        # 2026-12-27：下拉底色/文字色与账户行对齐，避免白底白字看不清
        combo = QComboBox()
        combo.setStyleSheet("QComboBox { background:%s; color:%s; border:1px solid %s; }"
                            % (_bg, _fg, _fg))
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
        self.table.setCellWidget(row, 7, combo)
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
        try:
            from t import stock_t_profile as STP
            _lm = str(STP.profile(code[-6:]).get("lotMode") or "static").lower()
            if _lm == "dynamic":
                note = "分仓滚动(上限20%底仓) · " + note
            elif _lm == "full_roll":
                note = "满仓滚动(有卖必买回) · " + note
        except Exception:  # noqa: BLE001
            pass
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
            self.table.setItem(row, c if c <= 6 else c + 1, it)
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
        self.table.setCellWidget(row, 7, combo)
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

    def _on_context_menu(self, pos):
        """持仓股票行右键：持仓管理 / 切换持仓操作方式 / 历史做T明细。

        2026-12-29 用户口径：做T参数弹窗仅从「自动交易→账户管理」双击或右键打开。
        """
        it = self.table.itemAt(pos)
        if it is None:
            return
        row = it.row()
        if row >= len(self._row_owner) or self._row_owner[row] == -1:
            return
        txt = str(self.table.item(row, 0).text() or "")
        if "(" not in txt or not txt.endswith(")"):
            return
        code = txt[txt.rfind("(") + 1:-1]
        if not code:
            return
        name = resolve_name(code, fallback="")
        menu = QMenu(self)
        # 2026-12-27：「选股自动单」入口在「自动交易→账户管理→持仓表」右键（本页不重复）
        a_manage = menu.addAction("📋 持仓管理…")
        a_tprof = menu.addAction("⚙ 操作参数（做T模式与共同参数）…")
        m_mode = menu.addMenu("切换操作方式（手动/做T/解套/波段）")
        mode_acts = {}
        for _lbl, _val in _mode_items():
            _a = m_mode.addAction(_lbl)
            mode_acts[_a] = _val
        menu.addSeparator()
        a_hist = menu.addAction("📜 查看历史做T明细")
        act = menu.exec_(self.table.viewport().mapToGlobal(pos))
        if act == a_manage:
            self._edit_holding_manage(code=code)
        elif act == a_tprof:
            open_t_profile_dialog(self, code)
        elif act == a_hist:
            self._show_history("%s(%s)" % (name, code), [code])
        elif act in mode_acts:
            self._persist_mode(code, mode_acts[act])
            self.setToolTip("%s 操作方式：%s" % (code, _mode_label(mode_acts[act])))
            self.refresh()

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
        # 股票行 → 打开「持仓管理」面板（做T参数仅在「自动交易→账户管理」打开）
        for g in self.groups:
            for r in g["rows"]:
                if str(r.get("code") or "")[-6:] == str(
                        self.table.item(row, 0).text()).split("(")[-1].rstrip(")"):
                    self._edit_holding_manage(code=str(r.get("code"))[-6:])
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
        # 2026-12-24：逐票清仓上限 UI 参数（0=不启用；qmt_live 白名单保留，避免同步时被抹掉）
        rec["exit_cap_price"] = round(float(v.get("exit_cap_price") or 0), 3)
        rec["exit_cap_ratio"] = round(float(v.get("exit_cap_ratio") or 0), 1)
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

    def _edit_holding_manage(self, code=None):
        """持仓页双击/右键/工具条 → 通用「持仓管理」面板（系统默认参数优先，允许用户修改）。"""
        code = code or self._selected_code()
        if not code:
            QMessageBox.information(self, "先选一只", "请先在表里点一只股票行")
            return
        open_holding_manage_dialog(self, str(code)[-6:])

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


class TSignalLogTab(QWidget):
    """今日真实做T信号推送记录（读 t_signal_push_state.json + _short_t_plan.json，纯本地秒开）。"""

    HEAD = ["时间", "代码", "名称", "动作", "现价", "建议股数", "推送", "说明"]

    def __init__(self, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 4, 6, 4)
        top = QHBoxLayout()
        self.status = QLabel("")
        self.status.setStyleSheet("color:#CFD8E3;font-size:15px;")
        top.addWidget(self.status, 1)
        btn = QPushButton("🔄 刷新")
        btn.clicked.connect(self.refresh)
        top.addWidget(btn)
        v.addLayout(top)
        self.tbl = QTableWidget(0, len(self.HEAD))
        self.tbl.setHorizontalHeaderLabels(self.HEAD)
        self.tbl.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tbl.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl.verticalHeader().setVisible(False)
        hh = self.tbl.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Interactive)
        hh.setStretchLastSection(True)
        self.tbl.setStyleSheet(
            "QTableWidget{background:#0F141B;color:#E6EDF3;gridline-color:#232B36;}"
            "QHeaderView::section{background:#141A24;color:#CFE3F2;border:1px solid #232B36;}")
        v.addWidget(self.tbl, 1)
        from ui.gui.sort_item import enable_sort
        enable_sort(self.tbl)
        self.refresh()

    def refresh(self):
        from ui.gui import py_runner
        root = py_runner.repo_root() or os.environ.get("STOCKANALYSIS_ROOT", "")
        state_p = os.path.join(root, "data", "records", "t_signal_push_state.json")
        plan_p = os.path.join(root, "data", "_short_t_plan.json")
        today = time.strftime("%Y-%m-%d")
        rows = []
        try:
            with open(state_p, encoding="utf-8") as f:
                doc = json.load(f) or {}
        except Exception:  # noqa: BLE001
            doc = {}
        for s in (doc.get("sent") or []):
            if today not in str(s.get("ts") or ""):
                continue
            why = str(s.get("why") or "")
            if not why:
                try:
                    with open(plan_p, encoding="utf-8") as f:
                        pl = json.load(f) or {}
                    for r in (pl.get("rows") or []):
                        if str(r.get("code") or "")[-6:] == str(s.get("code") or ""):
                            why = str(r.get("why") or "")
                            break
                except Exception:  # noqa: BLE001
                    pass
            c6 = str(s.get("code") or "")[-6:]
            try:
                from util.code_name import resolve_name
                nm = str(s.get("name") or resolve_name(c6, strict=False) or "")
            except Exception:  # noqa: BLE001
                nm = str(s.get("name") or "")
            rows.append([str(s.get("ts") or "")[11:], c6, nm, str(s.get("action") or ""),
                         "%.3f" % float(s.get("price") or 0), str(s.get("qty") or ""),
                         "✅已推送" if s.get("ok") else "推送失败", why[:110]])
        self.tbl.setRowCount(len(rows))
        from ui.gui.sort_item import NumItem, begin_fill
        done = begin_fill(self.tbl)
        for i, r in enumerate(rows):
            for c, val in enumerate(r):
                self.tbl.setItem(i, c, NumItem(str(val)))
        done()
        self.status.setText("今日做T推送信号 %d 条 · %s" % (len(rows), state_p))


class _TTWithPatrolWidget(QWidget):
    """做T复合页：二级切换「做T信号 | 做T计划 | 做T巡诊」。"""

    def __init__(self, tt_tab, patrol_tab, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QHBoxLayout()
        bar.setContentsMargins(6, 2, 6, 2)
        self.btn_signal = QPushButton("做T信号")
        self.btn_plan = QPushButton("做T计划")
        self.btn_patrol = QPushButton("做T巡诊")
        for b in (self.btn_signal, self.btn_plan, self.btn_patrol):
            b.setCheckable(True)
            b.setObjectName("tt_subtab_btn")
            b.setStyleSheet(
                "QPushButton{border:none;background:#141A24;color:#8A8F98;font-size:15px;padding:4px 10px;}"
                "QPushButton:checked{border-bottom:2px solid #E65100;color:#FF8A50;font-weight:bold;}")
            bar.addWidget(b)
        bar.addStretch(1)
        scope = QLabel("⚡ QMT实盘持仓")
        scope.setStyleSheet("color:#F48FB1;background:#141A24;border:1px solid #47243E;"
                            "border-radius:10px;padding:2px 9px;font-size:15px;")
        bar.addWidget(scope)
        lay.addLayout(bar)

        self.stack = QStackedLayout()
        self._signals = TSignalLogTab()
        self.stack.addWidget(self._signals)       # 0: 今日真实做T推送信号
        self.stack.addWidget(tt_tab)              # 1: 原持仓做T计划
        self._patrol = patrol_tab
        if patrol_tab is not None:
            self.stack.addWidget(patrol_tab)      # 2: 做T巡诊
            self.btn_patrol.clicked.connect(lambda: self._switch(2))
        else:
            self.btn_patrol.setEnabled(False)
        self.btn_signal.clicked.connect(lambda: self._switch(0))
        self.btn_plan.clicked.connect(lambda: self._switch(1))
        lay.addLayout(self.stack, 1)
        self._switch(0)

    def _switch(self, idx):
        self.stack.setCurrentIndex(idx)
        self.btn_signal.setChecked(idx == 0)
        self.btn_plan.setChecked(idx == 1)
        self.btn_patrol.setChecked(idx == 2)

    def refresh(self, force=False):
        w = self.stack.currentWidget()
        fn = getattr(w, "refresh", None)
        if callable(fn):
            try:
                return fn(force=True) if force else fn()
            except TypeError:
                return fn()

    def ensure_loaded(self):
        fn = getattr(self.stack.widget(1), "ensure_loaded", None)
        if callable(fn):
            fn()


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
        # 2026-12-27：做T巡诊并入「做T」（二级切换 做T信号 | 做T巡诊），持仓 6→5 页
        self.t_patrol_tab = None
        try:
            from ui.gui.t_patrol_tab import TPatrolTab
            self.t_patrol_tab = TPatrolTab(show_refresh=False)
        except Exception as _e:  # noqa: BLE001
            print("[holdings] 做T巡诊加载失败: %s" % _e)
        self.tt_host = _TTWithPatrolWidget(self.tt_tab, self.t_patrol_tab)
        self.addTab(self.tt_host, "做T")
        self.addTab(self.swing_tab, "波段")
        self.addTab(self.un_tab, "解套")

        # 通知（本地 notify_history.jsonl，进入自动显示）
        from ui.gui.notification_tab import NotificationPanelTab
        self.notify_tab = NotificationPanelTab(show_refresh=False)
        self.addTab(self.notify_tab, "通知")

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
            if hasattr(TT, "reset_bundle_cache"):
                TT.reset_bundle_cache()
            else:
                TT._BUNDLE_CACHE.clear()
        except Exception:  # noqa: BLE001
            pass
        for w in (getattr(self, "tt_tab", None), getattr(self, "swing_tab", None),
                  getattr(self, "un_tab", None)):
            if w is None:
                continue
            w._loaded = False
            w._rows_loaded = False
            w._last_auto_ts = 0.0

    def _on_tab_changed(self, idx):
        """2026-12-31：showEvent 已统一触发 ensure_loaded()，这里不再重复调用，
        避免一次切页起两轮 load 造成来回切换延迟。"""
        return

    def _refresh_current(self):
        w = self.currentWidget()
        if w is None:
            return
        if w is getattr(self, "tt_host", None):
            try:
                w.refresh(force=True)
            except Exception as e:  # noqa: BLE001
                print("[holdings] 刷新失败: %s" % e)
            return
        try:
            fn = getattr(w, "refresh", None)
            if callable(fn):
                from ui.gui.trade_tab import TradeWorkbenchTab
                if isinstance(w, TradeWorkbenchTab):
                    try:
                        fn(force=True)
                    except TypeError:
                        fn()
                else:
                    fn()
        except Exception as e:  # noqa: BLE001
            print("[holdings] 刷新失败: %s" % e)

    def refresh_all(self):
        for w in (self.overview, self.tt_tab, self.swing_tab, self.un_tab, self.notify_tab):
            try:
                if hasattr(w, "_loaded"):
                    w._loaded = True
                if hasattr(w, "refresh"):
                    try:
                        w.refresh(force=True)
                    except TypeError:
                        w.refresh()
            except Exception:  # noqa: BLE001
                pass
