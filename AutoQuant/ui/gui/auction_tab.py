# -*- coding: utf-8 -*-
"""竞价龙头巡诊（2026-12-11，exe 新增）

用户口径：exe 要有「竞价龙头」的巡诊统计 UI。本页只做展示：

  ① 当前榜（`data/qmt_bridge/auction_leaders.json`，9:25 竞价榜）
     —— 复用 `push.push_bundle._auction_fwd()` 补 D+1~D+5（与 APK「远程→下载→竞价龙头」
     同一份 fwd 判结论，前向列与 paper / QMT 巡诊统一为 D+0~D+5 入选后最高涨跌%）。
  ② 汇总：最高价胜率 / ≥1% / ≥3% / ≥5% / 均最高 / 均最低 / 期末收盘。
  ③ 历史台账（`data/auction_leaders/leaders_history.jsonl`）：按年份 r1/r3/r5 收盘口径
     的胜率与均值，回答「竞价龙头长期到底有没有效」。

不重算竞价榜（榜单由 9:25 `qmt/qmt_force_select.py` 生成），不改任何算法。
"""
from __future__ import annotations

import json
import os
import sys

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ui.gui import py_runner
from ui.gui import qmt_monitor_tab as _QMT
from ui.gui.gui_kit import DARK, table
from util.code_name import resolve_name  # 2026-12-13 统一补名

_SMALLTOOLS = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "smalltools"))
if _SMALLTOOLS not in sys.path:
    sys.path.insert(0, _SMALLTOOLS)

DATE_GROUPS = 5          # 按日期分隔显示最近 5 个交易日
TOP_PER_DAY = 5          # 每日展示分数最高的 5 只（完整台账仍在 data/auction_leaders/*.jsonl）

# 2026-12-30：与 paper / QMT / 备选埋伏完全同一套公共列，竞价龙头额外保留 竞价% / 板块 / 直达标记
_HEAD_CUR = _QMT.PATROL_COMMON_HEAD + ["竞价%", "板块", "直达标记"]
_W_CUR = [74, 72, 86, 92, 64, 48, 60, 76, 68, 52, 52, 80, 80, 80, 80, 80, 80, 66, 78,
          62, 104, 92]
FWD0 = len(_QMT.PATROL_COMMON_HEAD) - len(_QMT.PATROL_FWD_HEAD)
_HEAD_HIS = ["年份", "n", "D+1胜率%", "D+1均%", "D+3胜率%", "D+3均%", "D+5胜率%", "D+5均%"]
_W_HIS = [70, 60, 84, 76, 84, 76, 84, 76]


def _data_dir():
    d = ""
    try:
        d = py_runner.data_dir()
    except Exception:  # noqa: BLE001
        d = ""
    if d and os.path.isdir(d):
        return d
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(sys.executable), "data")
    return os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data"))


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _pct(v, nd=1):
    return "—" if v is None else ("%+.*f%%" % (nd, v))


class AuctionPatrolTab(QWidget):
    """竞价龙头巡诊（D+1~D+5 + 历史台账）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._build_ui()
        # 2026-12-22：本地台账 JSON，进入即显示；右上角「🔄 刷新」可重读。
        self.reload()

    # ── UI ──────────────────────────────────────────────────────────
    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(6)

        top = QHBoxLayout()
        title = QLabel("🎯 竞价龙头巡诊（D+1~D+5）")
        title.setStyleSheet("font-weight:bold; font-size:15px; color:#FF8A50;")
        top.addWidget(title)
        self.meta = QLabel("")
        self.meta.setStyleSheet("color:#8A8F98; font-size:15px;")
        top.addWidget(self.meta)
        top.addStretch(1)
        from PyQt5.QtWidgets import QCheckBox
        self.sort_cb = QCheckBox("排序（平铺）")
        self.sort_cb.setToolTip("勾选后取消日期分隔行并开启点表头数值排序（日期/执行主体/信号价/D+1~D+5）")
        self.sort_cb.stateChanged.connect(self.reload)
        top.addWidget(self.sort_cb)
        self.btn = QPushButton("🔄 刷新")
        self.btn.setMaximumHeight(26)
        self.btn.clicked.connect(self.reload)
        top.addWidget(self.btn)
        lay.addLayout(top)

        self.sum = QLabel("读取中…")
        self.sum.setWordWrap(True)
        self.sum.setStyleSheet("color:#FFD54F; font-size:15px; background:#141A24; padding:5px;")
        lay.addWidget(self.sum)

        self.status = QLabel("")
        self.status.setStyleSheet("color:#8A8F98; font-size:15px;")
        lay.addWidget(self.status)

        self.cur_host, self.cur = table(_HEAD_CUR, _W_CUR, DARK)
        # 2026-12-30：gui_kit.table 默认 ResizeToContents，日期分隔条 setSpan 会把第 1 列撑得很宽
        self.cur.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        lay.addWidget(self.cur_host, 3)

        self.his_title = QLabel("📚 历史台账（收盘口径 r1/r3/r5）")
        self.his_title.setStyleSheet("color:#64B5F6; font-size:15px;")
        lay.addWidget(self.his_title)
        self.his_host, self.his = table(_HEAD_HIS, _W_HIS, DARK)
        lay.addWidget(self.his_host, 2)

        self.note = QLabel(
            "口径：信号价=竞价价（缺失回退信号日收盘）；D+k=信号日后第 k 根日线的高/低，相对信号价；"
            "后续不足 5 根时只填有数据的档，期末收盘=最后一根。结论阈值与 APK 一致"
            "（最高≥5% 达标 / ≥1% 尚可 / 否则未保本）。历史台账为回测产出的收盘收益 r1/r3/r5，仅作长期参考。")
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color:#6E7683; font-size:15px;")
        lay.addWidget(self.note)

    # ── 数据 ────────────────────────────────────────────────────────
    def _load_doc(self):
        p = os.path.join(_data_dir(), "qmt_bridge", "auction_leaders.json")
        if not os.path.isfile(p):
            return None, p
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f) or {}, p
        except Exception:  # noqa: BLE001
            return {}, p

    def reload(self):
        self.btn.setEnabled(False)
        try:
            doc, path = self._load_doc()
            leaders = []
            if isinstance(doc, dict):
                leaders = list(doc.get("leaders") or doc.get("list") or [])
            asof = str((doc or {}).get("asof") or "")[:10]
            if not os.path.isfile(path):
                self.meta.setText("未找到 %s" % path)
                self.sum.setText("🕘 暂无竞价榜（09:25 由「交易与运维 → 竞价龙头」生成后自动出现）")
            else:
                # 2026-12-11：与 APK 下载同一份 fwd（PC 只算一次）
                try:
                    from push import push_bundle as _PB
                    doc = _PB._auction_fwd(doc)
                    leaders = list(doc.get("leaders") or doc.get("list") or [])
                except Exception as _e:  # noqa: BLE001
                    self.note.setText("巡诊字段计算失败（只显示榜单）：%s" % _e)
                self.meta.setText("asof %s · %s · %d 只"
                                  % (asof or "—", (doc or {}).get("source") or "—", len(leaders)))
                self.sum.setText(self._sum_text(leaders))
                self.status.setText("数据源 %s；巡诊 D+1~D+5 与 APK 下载同一份 fwd" % path)
            self._fill_cur(leaders)
            self._load_history()
        finally:
            self.btn.setEnabled(True)

    def _sum_text(self, leaders):
        try:
            from review import patrol_fwd as PF
            s = PF.summarize_fwd(leaders)
        except Exception:  # noqa: BLE001
            return "📈 榜单巡诊：计算失败"
        if not leaders:
            return "📈 榜单巡诊：竞价榜为空（09:25 未生成龙头，或全部被闸门过滤）"
        if not s.get("n"):
            return "📈 榜单巡诊：暂无后续 K 线（当日 9:25 榜单要等 D+1 收盘后才有巡诊结果）"
        return ("📈 榜单巡诊（D+1~D+5）：有后续 %d/%d 只｜最高价胜率 %.0f%%｜≥1%% %.0f%%｜≥3%% %.0f%%｜"
                "≥5%% %.0f%%｜均最高 %s｜均最低 %s｜期末收盘 %.0f%% / %s（满5日 %d）"
                % (s["n"], s.get("total") or len(leaders), s.get("high_win%") or 0,
                   s.get("ge1%") or 0, s.get("ge3%") or 0, s.get("ge5%") or 0,
                   _pct(s.get("high_avg%"), 2), _pct(s.get("low_avg%"), 2),
                   s.get("close_win%") or 0, _pct(s.get("close_avg%"), 2), s.get("full5") or 0))

    def _daily_docs(self, latest_doc, latest_asof):
        """合并每日台账 `auction_leaders/YYYY-MM-DD.jsonl` 与 `qmt_bridge/auction_leaders.json`，
        按日期倒序取最近 DATE_GROUPS 个交易日，每个日期一段。"""
        by_date = {}
        root = os.path.join(_data_dir(), "auction_leaders")
        if os.path.isdir(root):
            for fn in sorted(os.listdir(root), reverse=True):
                if len(fn) != 16 or not fn.endswith(".jsonl") or fn[:2] != "20":
                    continue
                day = fn[:10]
                arr = []
                try:
                    with open(os.path.join(root, fn), encoding="utf-8") as f:
                        for ln in f:
                            try:
                                obj = json.loads(ln)
                                if isinstance(obj, dict):
                                    arr.append(obj)
                            except ValueError:  # noqa: BLE001
                                continue
                except OSError:  # noqa: BLE001
                    continue
                if arr and day not in by_date:
                    by_date[day] = arr
        if latest_asof and latest_doc:
            arr = list(latest_doc.get("leaders") or latest_doc.get("list") or [])
            if arr:
                by_date.setdefault(latest_asof, arr)
        out = []
        for day in sorted(by_date, reverse=True)[:DATE_GROUPS]:
            arr = sorted(by_date[day],
                         key=lambda r: (float(r.get("score") or 0), float(r.get("gap_pct") or 0)),
                         reverse=True)
            out.append((day, arr))
        return out

    def _fill_cur(self, leaders):
        """按日期分隔渲染：每个交易日一行日期分隔条（合并整行），下跟该日 top5 及 D+1~D+5 巡诊。"""
        latest_doc, _ = self._load_doc()
        latest_asof = str((latest_doc or {}).get("asof") or "")[:10]
        daily = self._daily_docs(latest_doc, latest_asof)
        if not daily:
            self._render(self.cur, _W_CUR, [], day_col0=FWD0)
            return
        try:
            from push import push_bundle as _PB
        except Exception:  # noqa: BLE001
            _PB = None
        try:
            from screen import auction_leader as _AL
            _ref = _AL.reference()
        except Exception:  # noqa: BLE001
            _AL, _ref = None, {}
        rows = []
        for day, arr in daily:
            top = arr[:TOP_PER_DAY]
            doc = {"asof": day, "leaders": top}
            if _PB is not None:
                try:
                    doc = _PB._auction_fwd(doc)
                except Exception:  # noqa: BLE001
                    pass
            hm = [float((x.get("fwd") or {})["max_hi%"]) for x in (doc.get("leaders") or [])
                  if isinstance((x.get("fwd") or {}).get("max_hi%"), (int, float))]
            stat = ("｜已巡诊 %d 只 最高均%s" % (len(hm), _pct(sum(hm) / len(hm), 1))) if hm else "｜待 D+1 收盘"
            n_direct = sum(1 for x in (doc.get("leaders") or top)
                           if ((x.get("extra") or {}).get("auction_direct")
                               or "竞价低吸直达" in str(x.get("reason") or "")
                               or (_AL is not None and _AL.is_stable_entry(x, _ref))))
            rows.append({"sep": "📅 %s · 榜%d/前%d · 直达%d%s"
                         % (day[5:], len(arr), len(top), n_direct, stat)})
            leaders = doc.get("leaders") or top
            try:
                from review import patrol_pipelines as _PP
                _tags = _PP.snapshot_tags([str(x.get("code") or "")[-6:] for x in leaders])
            except Exception:  # noqa: BLE001
                _PP, _tags = None, {}
            for ld in leaders:
                fwd = ld.get("fwd") or {}
                code = _QMT._norm_kl_code(ld.get("code"))
                c6 = str(ld.get("code") or "")[-6:]
                base = _num(ld.get("auction_price")) or _num(fwd.get("base")) or 0.0
                # 与 paper / QMT 巡诊共用同一份前向统计（D+0~D+5 入选后最高涨跌%）
                stats = _QMT._forward_stats(code, base, str(day) + " 09:25") if base > 0 else ['—'] * 8
                tag_vals = (_PP.tags_for(c6, _tags) if _PP is not None else ['—'] * 5)
                vals = [
                    day, c6, resolve_name(ld.get("code"), fallback=ld.get("name")),
                    "竞价·" + str(ld.get("source") or "竞价榜"),
                    ("%.3f" % base if base and base < 1
                     else ("%.2f" % base if base else "—")),
                    "09:25",
                ] + tag_vals + stats
                vals.append(_pct(_num(ld.get("gap_pct"))))
                vals.append(ld.get("sector") or "—")
                _ex = ld.get("extra") or {}
                _direct = bool(_ex.get("auction_direct")) or ("竞价低吸直达" in str(ld.get("reason") or ""))
                if not _direct and _AL is not None and _AL.is_stable_entry(ld, _ref):
                    _direct = True
                _dragon = bool(_ex.get("auction_leader")) or ("竞价龙头" in str(ld.get("reason") or ""))
                if not _dragon and _AL is not None and _AL.is_true_dragon(ld, _ref):
                    _dragon = True
                vals.append("⏱低吸直达" if _direct else ("🐉龙头" if _dragon else "—"))
                rows.append(vals)
        self._render(self.cur, _W_CUR, rows, day_col0=FWD0)

    def _load_history(self):
        p = os.path.join(_data_dir(), "auction_leaders", "leaders_history.jsonl")
        if not os.path.isfile(p):
            self.his_title.setText("📚 历史台账：未找到 %s" % p)
            self.his.setRowCount(0)
            return
        try:
            from review import patrol_fwd as PF
            stats = PF.auction_history(p)
        except Exception as _e:  # noqa: BLE001
            self.his_title.setText("📚 历史台账读取失败：%s" % _e)
            self.his.setRowCount(0)
            return
        n_all = sum(int(r.get("n") or 0) for r in stats if r.get("bucket") != "合计")
        years = [r["bucket"] for r in stats if r.get("bucket") != "合计"]
        self.his_title.setText("📚 历史台账（收盘口径 r1/r3/r5）· 样本 %d · %s~%s"
                               % (n_all, min(years) if years else "—", max(years) if years else "—"))
        rows = []
        for s in stats:
            def _wr(k):
                v = s.get(k)
                return "—" if v is None else ("%.1f%%" % v)
            rows.append([
                s.get("bucket"), str(s.get("n") or 0),
                _wr("r1_win%"), _pct(s.get("r1_avg%"), 2),
                _wr("r3_win%"), _pct(s.get("r3_avg%"), 2),
                _wr("r5_win%"), _pct(s.get("r5_avg%"), 2),
            ])
        self._render(self.his, _W_HIS, rows, bold_last=True)

    # ── 渲染 ────────────────────────────────────────────────────────
    def _render(self, tbl, widths, rows, day_col0=-1, bold_last=False):
        from ui.gui.sort_item import NumItem, begin_fill, enable_sort
        flat_sort = (tbl is getattr(self, "cur", None) and getattr(self, "sort_cb", None) is not None
                     and self.sort_cb.isChecked())
        if flat_sort:
            rows = [v for v in rows if not (isinstance(v, dict) and v.get("sep"))]
            done = begin_fill(tbl)
        else:
            tbl.setSortingEnabled(False)
            done = lambda: None
        tbl.clearSpans()
        tbl.setRowCount(len(rows))
        sep_rows = []
        for r, vals in enumerate(rows):
            if isinstance(vals, dict) and vals.get("sep"):
                it = QTableWidgetItem(str(vals["sep"]))
                it.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                f = it.font(); f.setBold(True); it.setFont(f)
                it.setForeground(QColor("#FFB74D"))
                it.setBackground(QColor("#1B2430"))
                tbl.setItem(r, 0, it)
                tbl.setSpan(r, 0, 1, len(widths))
                sep_rows.append(r)
                continue
            for ci, val in enumerate(vals):
                it = (NumItem if flat_sort else QTableWidgetItem)(str(val))
                it.setTextAlignment(Qt.AlignCenter)
                col = None
                if day_col0 <= ci < day_col0 + 6:
                    v = str(val)
                    if v != "—":
                        try:
                            hi = float(v.rstrip("%"))
                            col = DARK.up if hi > 0 else (DARK.down if hi < 0 else DARK.subText)
                        except Exception:  # noqa: BLE001
                            col = DARK.subText
                    else:
                        col = DARK.tip
                elif 6 <= ci < day_col0 and str(val) != "—":
                    col = DARK.ok if any(k in str(val) for k in ("✓", "多头", "翻红", "买")) else DARK.subText
                elif ci in (day_col0 + 6, day_col0 + 7) and str(val) != "—":
                    v = str(val)
                    col = DARK.down if v.startswith("-") else DARK.up
                elif day_col0 >= 0 and ci == len(widths) - 1 and str(val) != "—":
                    col = DARK.ok if "直达" in str(val) else DARK.warn
                if col:
                    it.setForeground(QColor(col))
                if bold_last and r == len(rows) - 1:
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                tbl.setItem(r, ci, it)
        for i, w in enumerate(widths):
            tbl.setColumnWidth(i, w)
        tbl.resizeRowsToContents()
        for r in sep_rows:
            tbl.setRowHeight(r, 26)
        if flat_sort:
            enable_sort(tbl, 0, True)
            done()
