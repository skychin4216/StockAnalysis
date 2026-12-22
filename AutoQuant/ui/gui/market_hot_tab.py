# -*- coding: utf-8 -*-
"""板块热度页签：对应 APK「热门行情/龙头图谱」（MarketHot + SectorLeaderMap）。

数据源 = 东财 push2 实时板块行情（与 APK EastMoneySectorSource 同源）：
- 行业/概念板块实时榜：涨跌幅 + 主力净流入 + 上涨/下跌家数 + 领涨股
- 点击板块 → 该板块成分龙头 Top（按涨跌幅）
- 双击成分股 → 本地缓存有 K 线则打开 KlineDialog 全景图

无 GUI 依赖外部时数据层独立（ui/stock 板块），纯 requests 直连，失败友好提示。
"""
import json
import os
import threading
import time

import requests

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (QComboBox, QHBoxLayout, QHeaderView, QLabel,
                             QMessageBox, QPushButton, QSplitter,
                             QTableWidget, QTableWidgetItem, QVBoxLayout,
                             QWidget)
from ui.gui.sort_item import NumItem, begin_fill, enable_sort  # noqa: E402

# 与 app.py 相同的中文环境约定：红涨绿跌（收盘>开盘为红，东方财富口径）
UP = QColor(229, 77, 66)      # 红涨
DOWN = QColor(45, 178, 76)    # 绿跌
FLAT = QColor(200, 200, 200)

# 东财 clist 多域名（push2 主站有时被网络重置，push2delay 延迟镜像稳定；两者数据同源）
_API_HOSTS = (
    "https://push2delay.eastmoney.com/api/qt/clist/get",
    "https://push2.eastmoney.com/api/qt/clist/get",
)
_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/124.0 Safari/537.36"),
    "Referer": "https://quote.eastmoney.com/center/boardlist.html",
}
_TIMEOUT = 8

# 列定义: (header, key) —— diff 字段见东财 clist 接口
BOARD_FIELDS = ["f12", "f13", "f14", "f3", "f8", "f62", "f104", "f105", "f128"]
STOCK_FIELDS = ["f12", "f13", "f14", "f2", "f3", "f8", "f62", "f184"]


def _fetch_board(fs: str, fields: str, pz: int = 60) -> list:
    """东财 clist 实时榜。返回 diff 数组（每项为 dict，缺省给 None）。

    直连东财不走系统代理（exe 数据层同惯例：系统代理常为本地调试端口，未启动会阻塞）。
    多域名回退：push2delay 不通自动切 push2 主站。
    """
    params = {
        "pn": 1, "pz": pz, "po": 1, "np": 1, "fltt": 2, "invt": 2,
        "fid": "f3", "fs": fs, "fields": fields,
    }
    last_err = None
    for api in _API_HOSTS:
        try:
            resp = requests.get(api, params=params, headers=_HEADERS,
                                timeout=_TIMEOUT,
                                proxies={"http": None, "https": None})
            data = resp.json().get("data") or {}
            diff = data.get("diff") or []
            if diff:
                return diff
        except Exception as e:  # noqa: BLE001
            last_err = e
    if last_err:
        raise last_err
    return []


# ── 新浪板块源（2026-10-27 新增：本机东财 clist 全域名被拒，新浪仍稳定）──
_SINA_HY = "https://vip.stock.finance.sina.com.cn/q/view/newSinaHy.php"
_SINA_LIST = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/"
              "json_v2.php/Market_Center.getHQNodeData")
_SINA_HEADERS = {"User-Agent": _HEADERS["User-Agent"],
                 "Referer": "https://finance.sina.com.cn/"}


def _sina_get(url, params=None):
    return requests.get(url, params=params, headers=_SINA_HEADERS,
                        timeout=_TIMEOUT, proxies={"http": None, "https": None})


def fetch_board_list_sina() -> list:
    """新浪行业板块榜（含涨跌幅、家数、领涨股）。

    newSinaHy 返回 `var S_Finance_bankuai_sinaindustry = {...}`，
    每项字段序：node,名称,家数,均价,涨跌额,涨跌幅,成交量,成交额,
               领涨代码,领涨涨幅,领涨涨跌额,领涨股名称
    """
    txt = _sina_get(_SINA_HY).text
    i, j = txt.find("{"), txt.rfind("}")
    if i < 0 or j <= i:
        raise RuntimeError("新浪板块列表格式异常")
    raw = json.loads(txt[i:j + 1])
    rows = []
    for node, v in raw.items():
        p = str(v).split(",")
        if len(p) < 6:
            continue
        try:
            rows.append({"code": node, "name": p[1], "pct": float(p[5]),
                         "turn": None, "net": None, "up": None, "down": None,
                         "leader": p[12] if len(p) > 12 else "-",
                         "count": int(p[2]) if p[2].isdigit() else None})
        except (IndexError, ValueError):
            continue
    rows.sort(key=lambda x: x["pct"], reverse=True)
    return rows


def fetch_board_stocks_sina(node: str, pz: int = 30) -> list:
    """新浪板块成分股（node 形如 new_blhy / hangye_ZA01）。"""
    params = {"page": 1, "num": pz, "sort": "changepercent", "asc": 0,
              "node": node, "symbol": "", "_s_r_a": "page"}
    txt = _sina_get(_SINA_LIST, params).text.strip()
    if not txt.startswith("["):
        return []
    arr = json.loads(txt)
    out = []
    for x in arr:
        try:
            out.append({"name": x.get("name") or "-",
                        "code": x.get("symbol") or "-",
                        "price": float(x.get("trade") or 0),
                        "pct": float(x.get("changepercent") or 0),
                        "turn": float(x.get("turnoverratio") or 0),
                        "net": None, "net_pct": None})
        except (TypeError, ValueError):
            continue
    return out


def _norm_em_board(r):
    return {"code": r.get("f12") or "-", "name": r.get("f14") or "-",
            "pct": _num(r, "f3"), "turn": _num(r, "f8"), "net": _num(r, "f62"),
            "up": r.get("f104"), "down": r.get("f105"), "leader": r.get("f128") or "-"}


def _norm_em_stock(r):
    return {"name": r.get("f14") or "-", "code": r.get("f12") or "-",
            "price": _num(r, "f2"), "pct": _num(r, "f3"), "turn": _num(r, "f8"),
            "net": _num(r, "f62"), "net_pct": _num(r, "f184")}


def fetch_board_list(concept: bool) -> list:
    """板块榜：行业走新浪（稳定），概念仅有东财源。返回统一 dict 结构。"""
    if not concept:
        try:
            rows = fetch_board_list_sina()
            if rows:
                return rows
        except Exception:  # noqa: BLE001
            pass
    fs = "m:90+t:3+f:!50" if concept else "m:90+t:2+f:!50"
    return [_norm_em_board(r) for r in _fetch_board(fs, ",".join(BOARD_FIELDS))]


def fetch_board_stocks(board_code: str, pz: int = 30) -> list:
    """板块成分股：新浪 node（new_*/hangye_*）走新浪，其余按东财 BK 代码。"""
    if board_code.startswith(("new_", "hangye")):
        return fetch_board_stocks_sina(board_code, pz)
    fs = "b:%s+f:!50" % board_code
    return [_norm_em_stock(r) for r in _fetch_board(fs, ",".join(STOCK_FIELDS), pz=pz)]


def _num(row, key, default=None):
    v = row.get(key)
    if v in (None, "-", ""):
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


# ── 后台线程 ────────────────────────────────────────────────────────────
class BoardWorker(QThread):
    """拉板块榜。"""
    done_signal = pyqtSignal(list)
    error_signal = pyqtSignal(str)

    def __init__(self, concept: bool, parent=None):
        super().__init__(parent)
        self.concept = concept

    def run(self):
        try:
            self.done_signal.emit(fetch_board_list(self.concept))
        except Exception as e:  # noqa: BLE001
            self.error_signal.emit(str(e))


class StocksWorker(QThread):
    """拉板块成分龙头。"""
    done_signal = pyqtSignal(list)
    error_signal = pyqtSignal(str)

    def __init__(self, board_code: str, parent=None):
        super().__init__(parent)
        self.board_code = board_code

    def run(self):
        try:
            self.done_signal.emit(fetch_board_stocks(self.board_code))
        except Exception as e:  # noqa: BLE001
            self.error_signal.emit(str(e))


class MarketHotTab(QWidget):
    """板块热度（对齐 APK 股池「龙头」+「板块」两入口）。

    2026-12-17：APK 把「行业/概念」合并为单一「板块」入口（二级切行业/概念，
    因东财 t:2/t:3 数据源不同不能删）。exe 同步：只挂 龙头 + 板块 两个 tab；
    `concept` 仅作下拉初始档，板块页用内置 combo 在行业/概念间切换。
    """

    def __init__(self, concept=None, parent=None):
        super().__init__(parent)
        self._init_concept = concept
        self._board_worker = None
        self._stocks_worker = None
        self._loaded_once = False
        self._init_ui()
        # 2026-12-22：行业/概念板块列表不是算法；进入即先显示缓存，再后台自动拉一次。
        self._load_cache()
        self.refresh()

    # ── UI ──────────────────────────────────────────────────────────
    def _init_ui(self):
        lay = QVBoxLayout(self)

        top = QHBoxLayout()
        top.addWidget(QLabel("板块类型:"))
        self.type_combo = QComboBox()
        self.type_combo.addItem("🏭 行业板块", False)
        self.type_combo.addItem("💡 概念板块", True)
        if self._init_concept is not None:
            self.type_combo.setCurrentIndex(1 if self._init_concept else 0)
        self.type_combo.currentIndexChanged.connect(lambda *_: self.refresh())
        top.addWidget(self.type_combo)
        self.status = QLabel("状态: 加载中…")
        top.addWidget(self.status, 1)
        self.refresh_btn = QPushButton("刷新")
        self.refresh_btn.clicked.connect(self.refresh)
        top.addWidget(self.refresh_btn)
        lay.addLayout(top)

        split = QSplitter(Qt.Vertical)

        # 上：板块榜
        lay.addWidget(QLabel("板块实时热度（涨跌幅 ↓ 领涨股）"))
        self.board_table = self._make_table(
            ["名称", "代码", "涨跌幅%", "换手%", "主力净流入(万)", "上涨", "下跌",
             "20日涨%", "20日红天", "领涨股"])
        self.board_table.cellClicked.connect(self._on_board_clicked)
        split.addWidget(self.board_table)

        # 下：成分龙头
        lbl2 = QLabel("🏆 点击上方板块 → 成分龙头 Top（双击行开K线）")
        lay.addWidget(lbl2)
        self.stock_table = self._make_table(
            ["名称", "代码", "最新", "涨跌幅%", "换手%", "主力净流入(万)", "主力净占比%"])
        self.stock_table.cellDoubleClicked.connect(self._on_stock_double_clicked)
        split.addWidget(self.stock_table)

        split.setSizes([420, 260])
        lay.addWidget(split, 1)

        foot = QLabel("数据源: 东财 push2 实时 · 红涨绿跌 · 双击成分股可开本地K线全景图")
        lay.addWidget(foot)

    def _make_table(self, headers):
        t = QTableWidget(0, len(headers))
        enable_sort(t, 0, True)
        t.setHorizontalHeaderLabels(headers)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QTableWidget.NoEditTriggers)
        t.setSelectionBehavior(QTableWidget.SelectRows)
        return t

    # ── 刷新 ────────────────────────────────────────────────────────
    def _cache_path(self):
        concept = bool(self.type_combo.currentData())
        base = None
        try:
            from ui.paths import repo_data_dir
            base = repo_data_dir()
        except Exception:  # noqa: BLE001
            pass
        if not base:
            base = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                 "..", "..", "..", "data"))
        return os.path.join(base, "cache", "market_hot_%s.json" % ("concept" if concept else "industry"))

    def _load_cache(self):
        try:
            p = self._cache_path()
            if not os.path.isfile(p):
                return
            with open(p, encoding="utf-8") as f:
                obj = json.load(f)
            rows = obj.get("rows") or []
            if rows:
                self._fill_boards(rows)
                self.status.setText("状态: 缓存 %s（后台更新中…）" % (obj.get("ts") or "—"))
        except Exception:  # noqa: BLE001
            pass

    def _save_cache(self, rows):
        try:
            p = self._cache_path()
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "rows": rows},
                          f, ensure_ascii=False)
            os.replace(tmp, p)
        except Exception:  # noqa: BLE001
            pass

    def showEvent(self, ev):
        super().showEvent(ev)
        if not self._loaded_once:
            self._loaded_once = True
            return
        # 切回本页时若上一次已拉过，则后台刷新一次（不阻塞显示）
        if self._board_worker is None or not self._board_worker.isRunning():
            self.refresh()

    def refresh(self):
        if self._board_worker is not None and self._board_worker.isRunning():
            return
        self._loaded_once = True
        concept = bool(self.type_combo.currentData())
        self.status.setText("状态: 正在拉取板块行情…")
        self.refresh_btn.setEnabled(False)
        self._board_worker = BoardWorker(concept)
        self._board_worker.done_signal.connect(self._on_board_done)
        self._board_worker.error_signal.connect(self._on_error)
        self._board_worker.start()

    def _on_board_done(self, rows):
        self.refresh_btn.setEnabled(True)
        self.status.setText("状态: 已更新 (%s)" % time.strftime("%H:%M:%S"))
        self._save_cache(rows)
        self._fill_boards(rows)

    def _on_error(self, msg):
        self.refresh_btn.setEnabled(True)
        # 2026-10-26：启动时的自动刷新失败**不再弹模态框**（会挡住主界面，且 APK 的
        # 热门行情页失败只显示状态条）。改为状态栏提示 + 悬浮显示原因，手动点刷新可重试。
        brief = str(msg).strip().splitlines()[0][:80] if str(msg).strip() else "未知原因"
        self.status.setText("状态: 获取失败（%s）· 可点「刷新」重试" % brief)
        self.status.setToolTip(str(msg)[-800:])

    def _msg(self, title, detail):
        QMessageBox.warning(self, title, str(detail)[-400:] +
                            "\n\n提示: 请检查网络后点「刷新」。")

    # ── 填充 ────────────────────────────────────────────────────────
    def _sector20_stats(self):
        """从 sector_flow_hist.json 算近20日涨幅/上涨天数（与 APK sector_daily_record 口径对齐）。"""
        out = {}
        try:
            p = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                             "data", "sector_flow_hist.json")
            hist = json.load(open(p, encoding="utf-8")) if os.path.isfile(p) else {}
            for name, ent in hist.items():
                rr = (ent or {}).get("rows") or []
                if len(rr) < 2:
                    continue
                win = rr[-21:]
                base = float(win[0].get("close") or 0)
                last = float(win[-1].get("close") or 0)
                chg20 = ((last / base - 1) * 100) if base > 0 and last > 0 else 0.0
                up = sum(1 for x in win[1:] if float(x.get("chg") or 0) > 0)
                rec = (round(chg20, 2), up)
                out[name] = rec
                if ent.get("code"):
                    out[str(ent["code"])] = rec
        except Exception:
            pass
        return out

    def _fill_boards(self, rows):
        t = self.board_table
        st20 = self._sector20_stats()
        _done = begin_fill(t)
        t.setRowCount(0)
        for r in rows:
            name = r.get("name") or "-"
            code = r.get("code") or "-"
            pct = r.get("pct")
            turn = r.get("turn")
            net = r.get("net")
            up = r.get("up")
            down = r.get("down")
            leader = r.get("leader") or "-"
            if code == "-" or name == "-":
                continue
            i = t.rowCount()
            t.insertRow(i)
            vals = [name, code,
                    "-" if pct is None else "%.2f" % pct,
                    "-" if turn is None else "%.2f" % turn,
                    "-" if net is None else "%.0f" % (net / 1e4),
                    "-" if up is None else str(up),
                    "-" if down is None else str(down),
                    ("%+.2f" % st20.get(code, st20.get(name, (0, 0)))[0]),
                    ("%d/20" % st20.get(code, st20.get(name, (0, 0)))[1]),
                    leader]
            for c, v in enumerate(vals):
                item = NumItem(str(v))
                if c in (2, 3, 4):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    if c == 2 and pct is not None:
                        item.setForeground(UP if pct >= 0 else DOWN)
                if c == 4 and net is not None:
                    item.setForeground(UP if net >= 0 else DOWN)
                if c in (7, 8):
                    v7 = st20.get(code, st20.get(name, (0, 0)))
                    item.setForeground(UP if (v7[0] if c == 7 else v7[1]) > 0 else DOWN)
                t.setItem(i, c, item)
        _done()
        self.status.setText("状态: 已更新 (%s) · %d 个板块"
                            % (time.strftime("%H:%M:%S"), t.rowCount()))

    # ── 板块点击 → 成分 ──────────────────────────────────────────────
    def _on_board_clicked(self, row, _col):
        if row < 0 or self._stocks_worker is not None and self._stocks_worker.isRunning():
            return
        code_item = self.board_table.item(row, 1)
        if code_item is None:
            return
        code = code_item.text()
        self.status.setText("状态: 正在加载板块成分 %s…" % code)
        self._stocks_worker = StocksWorker(code)
        self._stocks_worker.done_signal.connect(self._on_stocks_done)
        self._stocks_worker.error_signal.connect(self._on_error)
        self._stocks_worker.start()

    def _on_stocks_done(self, rows):
        self.status.setText("状态: 成分已加载 (%s)" % time.strftime("%H:%M:%S"))
        t = self.stock_table
        _done = begin_fill(t)
        t.setRowCount(0)
        for r in rows:
            name = r.get("name") or "-"
            code = r.get("code") or "-"
            price = r.get("price")
            pct = r.get("pct")
            turn = r.get("turn")
            net = r.get("net")
            ratio = r.get("net_pct")
            if code == "-":
                continue
            i = t.rowCount()
            t.insertRow(i)
            vals = [name, code,
                    "-" if price is None else "%.2f" % price,
                    "-" if pct is None else "%.2f" % pct,
                    "-" if turn is None else "%.2f" % turn,
                    "-" if net is None else "%.0f" % (net / 1e4),
                    "-" if ratio is None else "%.1f" % ratio]
            for c, v in enumerate(vals):
                item = NumItem(str(v))
                if c in (2, 3):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    if c == 3 and pct is not None:
                        item.setForeground(UP if pct >= 0 else DOWN)
                if c == 5 and net is not None:
                    item.setForeground(UP if net >= 0 else DOWN)
                t.setItem(i, c, item)
        _done()

    # ── 双击成分 → 本地 K 线 ────────────────────────────────────────
    def _on_stock_double_clicked(self, row, _col):
        if row < 0:
            return
        t = self.stock_table
        code = t.item(row, 1).text() if t.item(row, 1) else ""
        name = t.item(row, 0).text() if t.item(row, 0) else code
        if not code:
            return
        try:
            from ui.gui.stock_tab import KlineDialog, _load_kline
        except Exception as e:  # noqa: BLE001
            self.status.setText("无法打开K线: %s" % e)
            return
        # 本地 csv 命名形如: cache/600519.SH_贵州茅台.csv 或 cache/600519_SH.csv
        root = os.path.abspath(os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", ".."))
        want_syms = {code, "%s.SH" % code, "%s.SZ" % code,
                     "%s_SH" % code, "%s_SZ" % code}
        df = None
        for folder in (os.path.join(root, "data", "cache"),
                       os.path.join(root, "data")):
            if not os.path.isdir(folder):
                continue
            for fn in sorted(os.listdir(folder)):
                if not fn.lower().endswith(".csv"):
                    continue
                base = fn[:-4]
                if base in want_syms or base.split("_")[0] == code:
                    try:
                        df = _load_kline(os.path.join(folder, fn))
                        if df is not None and len(df) >= 30:
                            break
                    except Exception:  # noqa: BLE001
                        df = None
            if df is not None:
                break
        if df is None:
            self.status.setText("本地无 %s 日K缓存（≥30根）；请先在「股票」扫描/缓存后双击查看。"
                                % code)
            return
        KlineDialog(df, "%s %s" % (code, name), self).exec_()
