# -*- coding: utf-8 -*-
"""备选池统一视图（PyQt 镜像 APK WatchlistUnifiedFragment 的 CANDIDATE 模式）。

2026-12-22 用户口径修正：
  · 备选池 = 与 APK CandidatePool 同口径的完整池（核心龙头 + 中盘 + ETF top10 + 关注/实仓
    + 2008 起强势股 + 近期涨停回调），再合并手机云同步镜像的 AI精选 / 自选；
  · 「评分」「备注」分两列显示（原来合在一列）；
  · 纯本地 JSON 读取，进入页面立即显示；右上角「刷新」可强制重读。
"""
import os
import sys
import json

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QColor
from ui.gui import py_runner
from util.code_name import resolve_name
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QTableWidget,
    QTableWidgetItem, QLabel, QHeaderView, QLineEdit, QCheckBox,
)
from ui.gui.sort_item import NumItem, begin_fill, enable_sort  # noqa: E402

_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.normpath(os.path.join(_HERE, "..", "..", "..", "smalltools")),
           os.path.normpath(os.path.join(_HERE, "..", ".."))):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def canonical_source(src):
    """与 APK WatchlistUnifiedFragment.canonicalSource 完全同口径。"""
    s = (src or "").lower()
    if "auto_short" in s:
        return "短线"
    if "auto_mid" in s:
        return "中线"
    if "auto_long" in s:
        return "长线"
    if "agent" in s or "unified" in s or "deep" in s:
        return "AI精选"
    return "AI精选"


def _find_data_file(rel):
    cands = []
    try:
        r = py_runner.repo_root()
        if r:
            cands.append(os.path.join(r, rel))
    except Exception:  # noqa: BLE001
        pass
    try:
        from ui.paths import resource_path
        cands.append(os.path.join(resource_path(), rel))
    except Exception:  # noqa: BLE001
        pass
    cands.append(os.path.normpath(os.path.join(_HERE, "..", "..", "..", rel)))
    for p in cands:
        if p and os.path.isfile(p):
            return p
    return ""


def _load_first_json(rels):
    for rel in rels:
        p = _find_data_file(rel)
        if not p:
            continue
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except Exception:  # noqa: BLE001
            continue
    return None


def _full_code(code):
    c = str(code or "").strip().lower()
    if len(c) == 8 and c[:2] in ("sh", "sz"):
        return c
    if len(c) == 6 and c.isdigit():
        if c[0] in "69":
            return "sh" + c
        if c[0] in "023":
            return "sz" + c
    return c


def _tech_score(snaps):
    """本地日K 技术评分（0~100，缺数据返回 None）：趋势/位置/振幅/动量综合，仅供备选池展示排序。"""
    try:
        cl = [float(x.get("close") or 0) for x in snaps if float(x.get("close") or 0) > 0]
        if len(cl) < 22:
            return None
        px = cl[-1]
        ma20 = sum(cl[-20:]) / 20.0
        ma20p = sum(cl[-25:-5]) / 20.0 if len(cl) >= 25 else ma20
        ma60 = sum(cl[-60:]) / 60.0 if len(cl) >= 60 else sum(cl) / len(cl)
        hi = max(cl[-60:]); lo = min(cl[-60:])
        pos = ((px - lo) / (hi - lo)) if hi > lo else 0.5
        amps = []
        for i in range(max(1, len(snaps) - 14), len(snaps)):
            try:
                h, l, pc = float(snaps[i].get("high") or 0), float(snaps[i].get("low") or 0), float(snaps[i - 1].get("close") or 0)
                if h > 0 and l > 0 and pc > 0:
                    amps.append((h - l) / pc * 100.0)
            except Exception:  # noqa: BLE001
                pass
        atr = sum(amps) / len(amps) if amps else 0.0
        sc = 50.0
        if px > ma20:
            sc += 8
        if ma20 > ma60:
            sc += 8
        if ma20 > ma20p * 1.005:
            sc += 6
        if 2.0 <= atr <= 7.0:
            sc += 8
        elif atr > 0:
            sc += 2
        if 0.15 <= pos <= 0.70:
            sc += 8
        chg20 = (px / cl[-21] - 1) * 100 if len(cl) > 21 and cl[-21] > 0 else 0.0
        sc += max(-12.0, min(12.0, chg20 * 0.6))
        return int(max(0, min(100, round(sc))))
    except Exception:  # noqa: BLE001
        return None


def _snap_stats(snaps):
    """(现价, 涨幅%, ATR%, pos60) — 本地日K 末根；缺失返回 None 项。"""
    try:
        if not snaps:
            return None, None, None, None
        px = float(snaps[-1].get("close") or 0) or None
        pc = float(snaps[-2].get("close") or 0) if len(snaps) >= 2 else 0
        chg = ((px / pc - 1) * 100) if (px and pc) else None
        amps = []
        for i in range(max(1, len(snaps) - 14), len(snaps)):
            try:
                h, l, p0 = float(snaps[i].get("high") or 0), float(snaps[i].get("low") or 0), float(snaps[i - 1].get("close") or 0)
                if h > 0 and l > 0 and p0 > 0:
                    amps.append((h - l) / p0 * 100.0)
            except Exception:  # noqa: BLE001
                pass
        atr = (sum(amps) / len(amps)) if amps else None
        cl = [float(x.get("close") or 0) for x in snaps if float(x.get("close") or 0) > 0]
        pos = None
        if len(cl) >= 20:
            hi = max(cl[-60:]) if len(cl) >= 60 else max(cl[-20:])
            lo = min(cl[-60:]) if len(cl) >= 60 else min(cl[-20:])
            pos = ((cl[-1] - lo) / (hi - lo)) if hi > lo else 0.5
        return px, chg, atr, pos
    except Exception:  # noqa: BLE001
        return None, None, None, None


class _EnrichThread(QThread):
    """备选池后台补齐 K线/实时价/ATR（避免 UI 线程网络等待导致切页卡住）。"""
    done = pyqtSignal(object)

    def __init__(self, owner, rows, parent=None):
        super().__init__(parent)
        self._owner = owner
        self._rows = rows

    def run(self):
        try:
            self.done.emit(self._owner._enrich_rows(self._rows))
        except Exception:  # noqa: BLE001
            self.done.emit(self._rows)


class WatchlistTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.mode = "all"           # 2026-12-18：APK 已合并为单一备选池
        self.selected_source = ""
        self.ai_data = []
        self.wl_data = []
        self._rows = []
        self._counts = {}
        self._init_ui()
        # 纯本地 JSON 读取，无算法/无网络：进入页面立即显示（用户 2026-12-22 口径）。
        self.refresh()

    def _deferred_refresh(self):
        return

    def _init_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 6)
        root.setSpacing(4)

        # 2026-12-27：对齐 APK 备选池：埋伏 | 持仓成分 | 仅主板 | pos120 | 搜索
        from ui.gui.gui_kit import DARK, apk_pool_bar
        _slot = lambda *_: self._render(self._rows, self._counts)
        (bar, self.chk_main, self.chk_pos120, _, _, self.search_edit,
         self.toggles, _) = apk_pool_bar(
            p=DARK, toggles=[("持仓成分", False, _slot)],
            search_text_cb=lambda *_: _slot())
        root.addWidget(bar)
        self.chk_main.stateChanged.connect(_slot)
        self.chk_pos120.stateChanged.connect(_slot)
        top = QHBoxLayout()
        title = QLabel("备选池")
        title.setStyleSheet("font-weight:bold; font-size:15px; color:#FFB74D;")
        top.addWidget(title)
        self.status_lbl = QLabel("")
        self.status_lbl.setStyleSheet("color:#8A8F98; font-size:15px;")
        top.addWidget(self.status_lbl, 1)
        self.btn_refresh = QPushButton("🔄 刷新")
        self.btn_refresh.setToolTip("重读备选池（PC 统一池 + 手机云同步镜像）")
        self.btn_refresh.clicked.connect(self.refresh)
        top.addWidget(self.btn_refresh)
        root.addLayout(top)

        self.HEAD = ["代码", "名称", "板块", "现价", "涨幅%", "ATR%", "评分", "来源", "日期", "备注"]
        self.W = (78, 96, 84, 68, 66, 60, 52, 120, 86)
        self.table = QTableWidget(0, len(self.HEAD))
        self.table.setHorizontalHeaderLabels(self.HEAD)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setStyleSheet(
            "QTableWidget{background:#0F141B;color:#E6EDF3;gridline-color:#232B36;}"
            "QTableWidget::item:selected{background:#1E3A5F;color:#FFFFFF;}"
            "QHeaderView::section{background:#141A24;color:#CFE3F2;border:1px solid #232B36;}"
            "QHeaderView::section:hover{background:#1B2733;}")
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Interactive)
        hh.setStretchLastSection(True)
        for i, w in enumerate(self.W):
            self.table.setColumnWidth(i, w)
        enable_sort(self.table, 6, True)
        root.addWidget(self.table, 1)
        self._rows = []
        self._counts = {}

    # ── 数据加载 ──
    def refresh(self):
        """先毫秒级出本地池，再后台补齐 K线/实时价/ATR（2027-01-01 修切页卡住）。"""
        self.ai_data, self.wl_data = self._load_cloud_data()
        rows, counts = self._build_pool_rows()
        self._rows = rows
        self._counts = counts
        self.status_lbl.setText("备选池 %d 只 · 后台补齐行情/ATR…" % len(rows))
        self._render(rows, counts)
        if getattr(self, "_enrich_worker", None) is not None and self._enrich_worker.isRunning():
            return
        w = _EnrichThread(self, rows)
        self._enrich_worker = w
        w.done.connect(self._on_enrich_done)
        w.start()

    def _on_enrich_done(self, rows):
        if not rows:
            return
        self._rows = rows
        self._render(rows, self._counts)
        self.status_lbl.setText("备选池 %d 只 · 行情/ATR 已更新" % len(rows))

    @staticmethod
    def _sector_map():
        """6 位代码 → 板块名（dragon_sector_map / board_pos_map 兜底，仅本地 JSON）。"""
        out = {}
        for rel, key in (("data/dragon_sector_map.json", None),
                         ("data/board_pos_map.json", "codes")):
            d = _load_first_json([rel]) or {}
            if key:
                d = d.get(key) or {}
            if not isinstance(d, dict):
                continue
            for k, v in d.items():
                arr = v if isinstance(v, list) else (
                    (v or {}).get("boards") if isinstance(v, dict) else [])
                arr = [x for x in (arr or []) if x and "ETF" not in str(x)]
                if arr and str(k)[-6:] not in out:
                    out[str(k)[-6:]] = str(arr[0])
        return out

    _QMT_BARS_CACHE = {}

    @classmethod
    def _qmt_export_bars(cls):
        """QMT 桥接 K 线导出（只用当日 kline_export.json，按 mtime 缓存）。

        2026-12-27 内存纪律：不要在此整份 json.load data/qmt_bridge/qmt_kline_store.json
        （93MB JSON → ~765MB Python 对象，且被 _QMT_BARS_CACHE 长期持有，
        实测点开「备选池」内存 114MB→879MB）。缺票的 QMT 历史改走下面的
        _qmt_dat_bars 按票读 DAT / 主库分片 / 腾讯轻量补，均不整库加载。
        """
        out = {}
        for rel in ("data/qmt_bridge/kline_export.json",):
            p = _find_data_file(rel)
            if not p:
                continue
            try:
                mt = os.path.getmtime(p)
            except OSError:
                continue
            ck = cls._QMT_BARS_CACHE.get(rel)
            if ck and ck[0] == mt:
                out.update(ck[1])
                continue
            try:
                with open(p, encoding="utf-8") as f:
                    doc = json.load(f) or {}
                bars = doc.get("bars") or {}
                norm = {}
                for k, arr in bars.items():
                    if not isinstance(arr, list) or len(arr) < 25:
                        continue
                    k6 = str(k).split(".")[0][-6:]
                    snaps = []
                    for x in arr:
                        try:
                            d = str(x.get("date") or "")
                            if len(d) == 8 and d.isdigit():
                                d = "%s-%s-%s" % (d[:4], d[4:6], d[6:])
                            snaps.append({"date": d, "open": float(x.get("open") or 0),
                                          "high": float(x.get("high") or 0),
                                          "low": float(x.get("low") or 0),
                                          "close": float(x.get("close") or 0),
                                          "volume": float(x.get("volume") or 0)})
                        except Exception:  # noqa: BLE001
                            continue
                    if snaps:
                        norm[k6] = {"name": "", "industry": "", "snaps": snaps,
                                    "src": "qmt_export"}
                cls._QMT_BARS_CACHE[rel] = (mt, norm)
                out.update(norm)
            except Exception:  # noqa: BLE001
                continue
        return out

    def _qmt_dat_bars(self, code):
        """QMT 客户端本地 datadir/{SH,SZ}/86400/<code>.DAT 日线（不需要网络）。"""
        try:
            from qmt import qmt_dat_import as _QDI
            full = _full_code(code)
            sn = _QDI.parse_dat(full)
            if sn and len(sn) >= 25:
                return {"name": "", "industry": "", "snaps": sn, "src": "qmt_dat"}
        except Exception:  # noqa: BLE001
            pass
        return None

    def _fill_missing_klines(self, missing):
        """缺主库分片的备选票补 K 线 —— 数据源优先级：QMT 优先，腾讯仅兜底。

        顺序：短线库已有 → QMT 桥接导出(kline_export/qmt_kline_store) → QMT 本地 datadir 日线 DAT
              → 仍缺才腾讯 fqkline 轻量拉（每轮 8s 预算，失败 6h 冷却）。
        补到的统一写 data/kline_store_short.json（src=qmt_export/qmt_dat/tencent_fill）。
        """
        if not missing:
            return {}
        out = {}
        root = ""
        try:
            from ui.gui import py_runner as _pr
            root = _pr.repo_root() or ""
        except Exception:  # noqa: BLE001
            root = ""
        short_p = _find_data_file("data/kline_store_short.json")
        short_raw = {}
        if short_p:
            try:
                with open(short_p, encoding="utf-8") as f:
                    short_raw = json.load(f) or {}
            except Exception:  # noqa: BLE001
                short_raw = {}
        if not isinstance(short_raw, dict):
            short_raw = {}
        for k, v in short_raw.items():
            out.setdefault(str(k)[-6:], v)

        def _save_short():
            if not short_p:
                return
            try:
                tmp = short_p + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(short_raw, f, ensure_ascii=False)
                os.replace(tmp, short_p)
            except Exception:  # noqa: BLE001
                pass

        def _put(code, entry):
            full = _full_code(code)
            c6 = str(code)[-6:]
            short_raw[full] = entry
            out[c6] = entry

        # ① QMT 桥接导出（kline_export / qmt_kline_store）
        still = []
        qmt_exp = self._qmt_export_bars()
        for c in missing:
            c6 = str(c)[-6:]
            cur = out.get(c6)
            if cur and cur.get("src", "").startswith("qmt"):
                continue
            hit = qmt_exp.get(c6)
            if hit:
                _put(c, dict(hit))
            else:
                still.append(c)
        # ② QMT 本地 datadir 日线 DAT
        still2 = []
        for c in still:
            c6 = str(c)[-6:]
            if out.get(c6) and out[c6].get("src", "").startswith("qmt"):
                continue
            ent = self._qmt_dat_bars(c)
            if ent:
                _put(c, ent)
            else:
                still2.append(c)
        # ③ 腾讯兜底（只对 QMT 也没有的票；冷却 6h）
        cache_p = os.path.join(root, "data", "cache", "watchlist_kline_fill.json") if root else ""
        state = {}
        if cache_p and os.path.isfile(cache_p):
            try:
                with open(cache_p, encoding="utf-8") as f:
                    state = json.load(f) or {}
            except Exception:  # noqa: BLE001
                state = {}
        now = __import__("time").time()
        failed = {k: float(v) for k, v in (state.get("failed") or {}).items()
                  if now - float(v) < 6 * 3600}
        todo = [c for c in still2
                if not (out.get(str(c)[-6:]) or {}).get("snaps")
                and str(c)[-6:] not in failed]
        if todo:
            try:
                import time as _time
                from ingest import dynamic_kline as _DK
                end = _time.strftime("%Y%m%d")
                t0 = _time.monotonic()
                for c in todo:
                    if _time.monotonic() - t0 > 8.0:
                        break
                    full = _full_code(c)
                    sn = _DK.fetch_light(full, end)
                    if sn and len(sn) >= 25:
                        _put(c, {"name": "", "industry": "", "snaps": sn,
                                 "src": "tencent_fill"})
                    else:
                        failed[str(c)[-6:]] = now
            except Exception:  # noqa: BLE001
                pass
            if cache_p:
                try:
                    os.makedirs(os.path.dirname(cache_p), exist_ok=True)
                    tmp = cache_p + ".tmp"
                    with open(tmp, "w", encoding="utf-8") as f:
                        json.dump({"ts": now, "failed": failed}, f, ensure_ascii=False)
                    os.replace(tmp, cache_p)
                except Exception:  # noqa: BLE001
                    pass
        _save_short()
        return out

    def _enrich_rows(self, rows):
        """补现价/涨幅/ATR%/技术评分/板块/更完整备注（本地 kline 分片 + 缺票短线库/腾讯一次补拉）。"""
        codes = [r["code"] for r in rows]
        store = {}
        try:
            from kline.kline_store import load_store_for
            store = load_store_for(codes, bars=65) or {}
        except Exception:  # noqa: BLE001
            store = {}
        by6 = {str(k)[-6:]: v for k, v in (store or {}).items()}
        # 缺主库分片的票：短线库/腾讯轻量补一次（写 kline_store_short.json，下次直接命中）
        missing = [str(r["code"]) for r in rows
                   if not (by6.get(str(r["code"])[-6:]) or {}).get("snaps")]
        try:
            extra = self._fill_missing_klines(missing)
            for k6, v in (extra or {}).items():
                if k6 not in by6 or not (by6.get(k6) or {}).get("snaps"):
                    by6[k6] = v
        except Exception:  # noqa: BLE001
            pass
        sec_map = {}
        try:
            sec_map = self._sector_map()
        except Exception:  # noqa: BLE001
            sec_map = {}
        # 实时价/涨幅：全部票统一批量取（rt_quote 内部 QMT tick 优先 → 腾讯兜底，TTL 缓存）
        # 2026-12-23 用户口径：备选池现价/涨幅/ATR 必须 **QMT 优先**，腾讯只作兜底。
        all_px = [str(r["code"]) for r in rows]
        rt = {}
        if all_px:
            try:
                from market import rt_quote as _RT
                rt = _RT.rt_quote(all_px) or {}
            except Exception:  # noqa: BLE001
                rt = {}
        rt6 = {str(k)[-6:]: v for k, v in rt.items() if not str(k).startswith("_")}
        for r in rows:
            c6 = str(r["code"])[-6:]
            it0 = by6.get(c6) or {}
            if not r.get("sector") or r.get("sector") == "—":
                r["sector"] = str(it0.get("industry") or sec_map.get(c6) or "")
            snaps = it0.get("snaps") or []
            px, chg, atr, pos = _snap_stats(snaps)
            q = rt6.get(c6) or {}
            qpx = float(q.get("price") or 0)
            if qpx > 0:
                px = qpx
                pre = float(q.get("pre_close") or 0)
                chg = ((px / pre - 1) * 100) if pre > 0 else None
                if chg is None and q.get("chg_pct") is not None:
                    chg = float(q.get("chg_pct"))
            r["px"] = px; r["chg"] = chg; r["atr"] = atr; r["pos"] = pos
            if not str(r.get("score") or "").strip():
                sc = _tech_score(snaps)
                r["score"] = str(sc) if sc is not None else "—"
            try:
                if float(r.get("score")) > 100:
                    r["score"] = "100"
            except (TypeError, ValueError):
                pass
            # 备注合并：原备注 + 板块/来源补充（内容不再是空或只一项）
            parts = []
            if r.get("note"):
                parts.append(str(r["note"]))
            if r.get("sector") and r["sector"] not in parts:
                parts.append(str(r["sector"]))
            if pos is not None:
                parts.append("60日位置%.0f%%" % (pos * 100))
            for sname in (r.get("sources") or []):
                if sname in ("中盘", "强势股", "ETF", "热门股", "ETF热门", "涨停回调", "核心龙头", "关注", "实仓", "自选"):
                    continue
            r["note2"] = " · ".join(dict.fromkeys([x for x in parts if x])) or "—"
        return rows

    def _load_cloud_data(self):
        # 2026-12-18 冻结包路径修复：__file__ 在 _MEI 里不能用，统一走 py_runner.repo_root()
        root = py_runner.repo_root() or os.environ.get("STOCKANALYSIS_ROOT", "")
        base = os.path.join(root, "smalltools", "records", "cloud") if root else os.path.normpath(
            os.path.join(_HERE, "..", "..", "..", "smalltools", "records", "cloud"))
        if not os.path.isdir(base):
            return [], []
        mirrors = sorted(d for d in os.listdir(base)
                        if d.startswith("phone_") and os.path.isdir(os.path.join(base, d)))
        if not mirrors:
            return [], []
        p = os.path.join(base, mirrors[-1], "data.json")
        if not os.path.exists(p):
            return [], []
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
        except Exception:  # noqa: BLE001
            return [], []
        return (d.get("ai_selected_stock") or []), (d.get("user_watchlist") or [])

    def _build_pool_rows(self):
        """与 APK CandidatePool 同口径：PC 统一池 + 强势股 + 涨停回调 + 云同步。"""
        rows = {}
        order = []

        def add(code, source="", name="", date="", score="", note="", prio=99):
            raw = str(code or "").strip()
            if not raw:
                return
            full = _full_code(raw)
            bare = full[-6:]
            if len(bare) != 6 or not bare.isdigit():
                return
            # 2026-12-27 用户口径：ST/*ST/PT/退 一律不管理、不进备选池（单点总闸）
            try:
                from tools import name_filter as NF
                nm = str(name or "") or _name_of(bare) or resolve_name(bare, fallback="") or ""
                if NF.is_excluded_code(bare, nm):
                    return
            except Exception:  # noqa: BLE001
                pass
            r = rows.get(bare)
            if r is None:
                r = {"code": full, "name": "", "sources": [], "date": "",
                     "score": "", "note": "", "sector": "", "prio": prio}
                rows[bare] = r
                order.append(bare)
            if name and not r["name"]:
                r["name"] = str(name)
            if source and source not in r["sources"]:
                r["sources"].append(source)
            if date and not r["date"]:
                r["date"] = str(date)
            if score not in (None, "") and not r["score"]:
                r["score"] = str(score)
            if note and not r["note"]:
                r["note"] = str(note)
            if prio < r["prio"]:
                r["prio"] = prio

        cand = _load_first_json(["data/picks/candidate_universe.json",
                                 "app/src/main/assets/data/candidate_universe.json"]) or {}
        updated = cand.get("updated") or ""
        names = cand.get("names") or {}

        def _name_of(c):
            return names.get(c) or names.get(_full_code(c)) or names.get(str(c)[-6:]) or ""

        # 0) 板块趋势向下的成分股（与 APK CandidatePool.loadEtfTrendDown 同口径）
        trend_down = set()
        et = _load_first_json(["data/etf_sector_trend.json",
                               "app/src/main/assets/data/etf_sector_trend.json"]) or {}
        if isinstance(et, dict) and not et.get("stale"):
            for k, v in (et.get("stock_overrides") or {}).items():
                if isinstance(v, dict) and str(v.get("trend") or "") == "down":
                    trend_down.add(str(k)[-6:])

        def add_pool(code, source, note="", score="", prio=10, name="", sector=""):
            if str(code)[-6:] in trend_down:
                return
            add(code, source, name=name or _name_of(code), date=updated,
                score=score, note=note, prio=prio)
            if sector:
                rr = rows.get(str(code)[-6:])
                if rr is not None and not rr.get("sector"):
                    rr["sector"] = sector

        # 1) 核心龙头
        for x in (cand.get("leaders") or []):
            sec = x.get("sector") or ""
            for c in (x.get("codes") or []):
                add_pool(c, "核心龙头", note=sec, prio=1, sector=sec)
        # 2) 中盘
        for c in (cand.get("midcap") or []):
            add_pool(c, "中盘", prio=2)
        # 3) ETF 每板块 top10
        for sec, codes in (cand.get("etf_top10") or {}).items():
            for c in (codes or [])[:10]:
                add_pool(c, "ETF", note=str(sec), prio=3, sector=str(sec))
        # 4) 关注 / 实仓
        for c in (cand.get("watch") or []):
            add_pool(c, "关注", prio=4)
        for c in (cand.get("holdings") or []):
            add_pool(c, "实仓", prio=4)

        # 5) 2008 起强势股
        strong = _load_first_json(["app/src/main/assets/data/strong_leaders_since2008.json",
                                   "data/picks/strong_leaders_since2008.json"]) or {}
        for x in (strong.get("rows") or []):
            if isinstance(x, dict):
                add_pool(x.get("code"), "强势股", name=x.get("name") or "",
                         note="10日≥5板/5连板", prio=5)
        # 6) 近期涨停回调
        pull = _load_first_json(["app/src/main/assets/data/recent_limit_pullback.json",
                                 "data/picks/recent_limit_pullback.json"]) or {}
        for x in (pull.get("rows") or []):
            if not isinstance(x, dict):
                continue
            nm = str(x.get("name") or "")
            if "ST" in nm.upper() or "退" in nm:
                continue
            stars = x.get("stars")
            pct = x.get("pullback_pct")
            note = "%s %s" % (x.get("star_state") or "", ("%.2f%%" % float(pct)) if pct is not None else "")
            add_pool(x.get("code"), "涨停回调", name=nm,
                     score=("%s星" % stars) if stars else "", note=note.strip(), prio=6)

        # 6.5) 热门股 / ETF 热门成分（与 APK 全板块取样同向，补充候选池外遗漏）
        hsp = _load_first_json(["data/picks/hot_stock_pool.json",
                                "app/src/main/assets/data/hot_stock_pool.json"]) or {}
        hsp_ts = hsp.get("updated") or ""
        for code, ent in (hsp.get("stocks") or {}).items():
            if not isinstance(ent, dict):
                continue
            nm = str(ent.get("name") or names.get(code) or names.get(_full_code(code)) or "")
            if "ST" in nm.upper() or "退" in nm:
                continue
            secs = ent.get("sectors") or []
            add_pool(code, "热门股", name=nm,
                     note="·".join(str(x) for x in secs[:2]), prio=6)
        hs = _load_first_json(["data/picks/hot_sector_pool.json",
                               "app/src/main/assets/data/hot_sector_pool.json"]) or {}
        for code, ent in (hs.get("stocks") or {}).items():
            if not isinstance(ent, dict):
                continue
            nm = str(ent.get("name") or names.get(code) or names.get(_full_code(code)) or "")
            if "ST" in nm.upper() or "退" in nm:
                continue
            secs = ent.get("sectors") or []
            add_pool(code, "ETF热门", name=nm,
                     note="·".join(str(x) for x in secs[:2]), prio=6)

        # 7) 手机云同步镜像：AI精选 + 自选（合并进同一池；不在池内的也保留）
        for r in self.ai_data or []:
            add(r.get("stock_code"), canonical_source(r.get("source", "")),
                name=r.get("stock_name") or "", date=r.get("selected_date", ""),
                score=r.get("score", ""),
                note=r.get("reason") or r.get("note") or r.get("notes") or "", prio=7)
        for r in self.wl_data or []:
            add(r.get("stock_code"), "自选", name=r.get("stock_name") or "",
                date=r.get("added_date") or r.get("date", ""), score="",
                note=r.get("notes") or r.get("note") or r.get("reason") or "", prio=8)

        # 排序：来源优先级 → 代码
        out = [rows[b] for b in order]
        out.sort(key=lambda r: (r["prio"], r["code"]))
        counts = {
            "total": len(out),
            "pool": sum(1 for r in out if r["prio"] <= 6),
            "ai": len(self.ai_data or []),
            "wl": len(self.wl_data or []),
        }
        return out, counts

    # ── 渲染 ──
    def _render(self, rows, counts):
        q = (self.search_edit.text() if hasattr(self, "search_edit") else "").strip().lower()
        only_main = bool(self.chk_main.isChecked()) if hasattr(self, "chk_main") else False
        pos120 = bool(self.chk_pos120.isChecked()) if hasattr(self, "chk_pos120") else False
        hold_only = bool((self.toggles or {}).get("持仓成分", QCheckBox()).isChecked())
        hold_codes = set()
        if hold_only:
            try:
                import json as _json
                base = py_runner.data_dir() or os.path.normpath(
                    os.path.join(os.path.dirname(__file__), "..", "..", "..", "data"))
                hp = os.path.join(base, "holdings.json")
                for h in (_json.load(open(hp, encoding="utf-8")) or []):
                    if isinstance(h, dict) and h.get("code"):
                        hold_codes.add(str(h["code"])[-6:])
            except Exception:  # noqa: BLE001
                pass
        view = []
        for r in rows or []:
            code6 = str(r.get("code") or "")[-6:]
            if only_main and not (code6.startswith("60") or code6.startswith("00")):
                continue
            if pos120 and r.get("pos120") is not None:
                try:
                    if float(r.get("pos120") or 0) >= 0.5:
                        continue
                except (TypeError, ValueError):
                    pass
            if hold_only and code6 not in hold_codes:
                continue
            if q:
                hay = " ".join([str(r.get("code") or ""), resolve_name(r.get("code"), fallback=r.get("name")),
                                str(r.get("sector") or ""), str(r.get("note") or ""),
                                "·".join(r.get("sources") or [])]).lower()
                if q not in hay:
                    continue
            view.append(r)
        self.status_lbl.setText(
            "备选池 %d 只（显示 %d ｜统一池 %d + 云同步 AI精选 %d / 自选 %d，按代码去重）"
            % (counts.get("total", len(rows or [])), len(view), counts.get("pool", 0),
               counts.get("ai", 0), counts.get("wl", 0)))
        _done = begin_fill(self.table)
        self.table.setRowCount(len(view))
        for i, r in enumerate(view):
            def _f(v, nd=2):
                try:
                    return ("%%.%df" % nd) % float(v) if v is not None else "—"
                except (TypeError, ValueError):
                    return "—"
            try:
                z = float(r.get("chg")) if r.get("chg") is not None else None
            except (TypeError, ValueError):
                z = None
            vals = [str(r.get("code") or "")[-6:],
                    resolve_name(r.get("code"), fallback=r.get("name")),
                    r.get("sector") or "—",
                    _f(r.get("px"), 2),
                    ("%+.2f%%" % z) if z is not None else "—",
                    ("%.1f" % r["atr"]) if r.get("atr") is not None else "—",
                    str(r.get("score") or "—"),
                    "·".join(r.get("sources") or []),
                    r.get("date") or "",
                    r.get("note2") or r.get("note") or "—"]
            for c, v in enumerate(vals):
                it = NumItem(str(v))
                if c in (0, 3, 4, 5, 6, 8):
                    it.setTextAlignment(Qt.AlignCenter)
                if c == 4 and z is not None:
                    it.setForeground(QColor("#FF6B6B" if z > 0 else ("#4CD97B" if z < 0 else "#E6EDF3")))
                if c == 6 and str(v) not in ("—", ""):
                    try:
                        sv = float(v)
                        it.setForeground(QColor("#FFD54F" if sv >= 65 else ("#B0BEC5" if sv < 50 else "#E6EDF3")))
                    except ValueError:
                        pass
                if c == 10 and v:
                    it.setToolTip(str(v))
                self.table.setItem(i, c, it)
        _done()
