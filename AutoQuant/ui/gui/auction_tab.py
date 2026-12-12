# -*- coding: utf-8 -*-
"""竞价龙头巡诊（2026-12-11，exe 新增）

用户口径：exe 要有「竞价龙头」的巡诊统计 UI。本页只做展示：

  ① 当前榜（`data/qmt_bridge/auction_leaders.json`，9:25 竞价榜）
     —— 复用 `push.push_bundle._auction_fwd()` 补 D+1~D+5（与 APK「远程→下载→竞价龙头」
     同一份 fwd，PC 只算一次，两边同口径），逐只显示当日高/低 + 后5最高/最低 + 结论。
  ② 汇总：最高价胜率 / ≥1% / ≥3% / ≥5% / 均最高 / 均最低 / 期末收盘。
  ③ 历史台账（`data/_auction_leaders/leaders_history.jsonl`）：按年份 r1/r3/r5 收盘口径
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
    QHBoxLayout, QLabel, QPushButton, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ui.gui import py_runner
from ui.gui.gui_kit import DARK, table
from util.code_name import resolve_name  # 2026-12-13 统一补名

_SMALLTOOLS = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "smalltools"))
if _SMALLTOOLS not in sys.path:
    sys.path.insert(0, _SMALLTOOLS)

_HEAD_CUR = ["#", "名称", "代码", "竞价%", "信号价", "板块", "来源", "D+1", "D+2", "D+3", "D+4", "D+5",
             "后5最高%", "后5最低%", "结论"]
_W_CUR = [34, 86, 72, 62, 64, 104, 58, 88, 88, 88, 88, 88, 76, 76, 72]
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
        # 2026-12-13：构造时同步 reload 会阻塞首次绘制（原来还触发全量 load_store +1.55GB）。
        # 改为先画页面、事件循环空闲时再加载（与 holdings_merged_tab._on_tab_changed 同口径）。
        QTimer.singleShot(0, self.reload)

    # ── UI ──────────────────────────────────────────────────────────
    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(6)

        top = QHBoxLayout()
        title = QLabel("🎯 竞价龙头巡诊（D+1~D+5）")
        title.setStyleSheet("font-weight:bold; font-size:13px; color:#FF8A50;")
        top.addWidget(title)
        self.meta = QLabel("")
        self.meta.setStyleSheet("color:#8A8F98; font-size:11px;")
        top.addWidget(self.meta)
        top.addStretch(1)
        self.btn = QPushButton("刷新")
        self.btn.setMaximumHeight(26)
        self.btn.clicked.connect(self.reload)
        top.addWidget(self.btn)
        lay.addLayout(top)

        self.sum = QLabel("读取中…")
        self.sum.setWordWrap(True)
        self.sum.setStyleSheet("color:#FFD54F; font-size:11px; background:#141A24; padding:5px;")
        lay.addWidget(self.sum)

        self.status = QLabel("")
        self.status.setStyleSheet("color:#8A8F98; font-size:10px;")
        lay.addWidget(self.status)

        self.cur_host, self.cur = table(_HEAD_CUR, _W_CUR, DARK)
        lay.addWidget(self.cur_host, 3)

        self.his_title = QLabel("📚 历史台账（收盘口径 r1/r3/r5）")
        self.his_title.setStyleSheet("color:#64B5F6; font-size:11px;")
        lay.addWidget(self.his_title)
        self.his_host, self.his = table(_HEAD_HIS, _W_HIS, DARK)
        lay.addWidget(self.his_host, 2)

        self.note = QLabel(
            "口径：信号价=竞价价（缺失回退信号日收盘）；D+k=信号日后第 k 根日线的高/低，相对信号价；"
            "后续不足 5 根时只填有数据的档，期末收盘=最后一根。结论阈值与 APK 一致"
            "（最高≥5% 达标 / ≥1% 尚可 / 否则未保本）。历史台账为回测产出的收盘收益 r1/r3/r5，仅作长期参考。")
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color:#6E7683; font-size:10px;")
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

    def _fill_cur(self, leaders):
        rows = []
        for i, ld in enumerate(leaders):
            fwd = ld.get("fwd") or {}
            days = [fwd.get("d%d" % k) or {} for k in range(1, 6)]
            vals = [
                str(i + 1), resolve_name(ld.get("code"), fallback=ld.get("name")), str(ld.get("code") or "")[-6:],
                _pct(_num(ld.get("gap_pct"))), ("%.2f" % _num(ld.get("auction_price"))
                                               if _num(ld.get("auction_price")) else "—"),
                ld.get("sector") or "—", ld.get("source") or "—",
            ]
            for d in days:
                if not d or d.get("hi%") is None:
                    vals.append("—")
                else:
                    vals.append("高%s 低%s" % (_pct(d.get("hi%")), _pct(d.get("lo%"), 1)))
            vals.append(_pct(_num(fwd.get("max_hi%"))))
            vals.append(_pct(min([x["lo%"] for x in days if x.get("lo%") is not None] or [None])))
            mx = _num(fwd.get("max_hi%"))
            vals.append("观察中" if mx is None else ("达标" if mx >= 5 else ("尚可" if mx >= 1 else "未保本")))
            rows.append(vals)
        self._render(self.cur, _W_CUR, rows, day_col0=7)

    def _load_history(self):
        p = os.path.join(_data_dir(), "_auction_leaders", "leaders_history.jsonl")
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
        tbl.setRowCount(len(rows))
        for r, vals in enumerate(rows):
            for ci, val in enumerate(vals):
                it = QTableWidgetItem(str(val))
                it.setTextAlignment(Qt.AlignCenter)
                col = None
                if day_col0 <= ci < day_col0 + 5:
                    v = str(val)
                    if v != "—":
                        try:
                            hi = float(v.split("高")[1].split("%")[0].replace("+", ""))
                            col = DARK.up if hi >= 5 else (DARK.warn if hi >= 1 else DARK.subText)
                        except Exception:  # noqa: BLE001
                            col = DARK.subText
                    else:
                        col = DARK.tip
                elif ci == day_col0 + 7:  # 结论
                    label = str(val)
                    col = DARK.ok if label == "达标" else (DARK.warn if label == "尚可"
                                                          else DARK.bad if label == "未保本" else DARK.tip)
                elif ci in (day_col0 + 5, day_col0 + 6) and str(val) != "—":
                    v = str(val)
                    col = DARK.down if v.startswith("-") else DARK.up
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
