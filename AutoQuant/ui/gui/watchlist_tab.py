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

from PyQt5.QtCore import Qt
from ui.gui import py_runner
from util.code_name import resolve_name
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QTableWidget,
    QTableWidgetItem, QLabel, QHeaderView,
)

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


class WatchlistTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.mode = "all"           # 2026-12-18：APK 已合并为单一备选池
        self.selected_source = ""
        self.ai_data = []
        self.wl_data = []
        self._rows = []
        self._init_ui()
        # 纯本地 JSON 读取，无算法/无网络：进入页面立即显示（用户 2026-12-22 口径）。
        self.refresh()

    def _deferred_refresh(self):
        return

    def _init_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 6)
        root.setSpacing(4)

        top = QHBoxLayout()
        title = QLabel("备选池")
        title.setStyleSheet("font-weight:bold; font-size:13px; color:#FFB74D;")
        top.addWidget(title)
        self.status_lbl = QLabel("")
        self.status_lbl.setStyleSheet("color:#8A8F98; font-size:11px;")
        top.addWidget(self.status_lbl, 1)
        self.btn_refresh = QPushButton("🔄 刷新")
        self.btn_refresh.setToolTip("重读备选池（PC 统一池 + 手机云同步镜像）")
        self.btn_refresh.clicked.connect(self.refresh)
        top.addWidget(self.btn_refresh)
        root.addLayout(top)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["代码", "名称", "来源", "日期", "评分", "备注"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Interactive)
        hh.setStretchLastSection(True)
        for i, w in enumerate((80, 100, 130, 92, 62)):
            self.table.setColumnWidth(i, w)
        root.addWidget(self.table, 1)

    # ── 数据加载 ──
    def refresh(self):
        self.ai_data, self.wl_data = self._load_cloud_data()
        rows, counts = self._build_pool_rows()
        self._rows = rows
        self._render(rows, counts)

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
            r = rows.get(bare)
            if r is None:
                r = {"code": full, "name": "", "sources": [], "date": "",
                     "score": "", "note": "", "prio": prio}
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

        def add_pool(code, source, note="", score="", prio=10, name=""):
            if str(code)[-6:] in trend_down:
                return
            add(code, source, name=name or _name_of(code), date=updated,
                score=score, note=note, prio=prio)

        # 1) 核心龙头
        for x in (cand.get("leaders") or []):
            sec = x.get("sector") or ""
            for c in (x.get("codes") or []):
                add_pool(c, "核心龙头", note=sec, prio=1)
        # 2) 中盘
        for c in (cand.get("midcap") or []):
            add_pool(c, "中盘", prio=2)
        # 3) ETF 每板块 top10
        for sec, codes in (cand.get("etf_top10") or {}).items():
            for c in (codes or [])[:10]:
                add_pool(c, "ETF", note=str(sec), prio=3)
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
        self.status_lbl.setText(
            "备选池 %d 只（统一池 %d + 云同步 AI精选 %d / 自选 %d，按代码去重）"
            % (counts["total"], counts["pool"], counts["ai"], counts["wl"]))
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            vals = [r["code"], resolve_name(r["code"], fallback=r["name"]),
                    "·".join(r["sources"]), r["date"], r["score"], r["note"]]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(str(v))
                if c in (0, 3, 4):
                    it.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(i, c, it)
