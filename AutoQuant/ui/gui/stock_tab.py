# -*- coding: utf-8 -*-
"""股票 Tab（参考 APK「股票」栏）：本地日K数据浏览器。

子页1「K线趋势」：扫描本地股票池(cache/ + 龙头csv)，按 MA5/10/20 多头排列分类，
  最右侧给出「上升趋势 / 震荡 / 下降趋势」标签（对应 APK 扫描行右侧标签），双击行开 K线图；
子页2「🏆 龙头自选」：列出 data/ 根目录的龙头/自选 csv（可直接双击看 K线）。

K线图 = 蜡烛 + MA5/10/20 叠加（matplotlib 自绘），X 轴做 ~6 个刻度的抽稀，
避免像 APK 截图那样日期挤成一团。
"""
import os
import re
import sys
import json

# 2026-11-05 启动提速：pandas/numpy/matplotlib 全部改成惰性 —— 本页只在主窗口出现后的
# phase2 才构造，但模块级 import 会连带 1.2s（pandas+numpy）+ matplotlib 一堆 .pyd。
from ui.lazyimports import pd, np

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QPushButton,
    QTableWidget, QTableWidgetItem, QTabWidget, QHeaderView, QDialog,
    QAbstractItemView, QApplication)
from PyQt5.QtCore import Qt, QThread, pyqtSignal, QTimer, QTime
from PyQt5.QtGui import QColor


def Figure(*args, **kwargs):          # noqa: N802  (保持与原 matplotlib 同名调用点)
    from matplotlib.figure import Figure as _F
    return _F(*args, **kwargs)


def FigureCanvas(fig, *args, **kwargs):   # noqa: N802
    from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg
    return FigureCanvasQTAgg(fig, *args, **kwargs)


def Rectangle(*args, **kwargs):       # noqa: N802
    from matplotlib.patches import Rectangle as _R
    return _R(*args, **kwargs)


from ui.technicals import analyze, make_tag, compute_series
from ui.gui.gui_kit import DARK, apk_pool_bar, main_board_only

_ROOT = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), '..', '..'))  # AutoQuant/
_DATA = os.path.join(_ROOT, 'data')
_CACHE = os.path.join(_DATA, 'cache')

_SYMBOL_RE = re.compile(r'^([A-Z0-9]+\.[A-Z]{2})_')


# ── 数据读取 ──────────────────────────────────────────────────────────
def _load_kline(path, tail: int = 250):
    """读取本地日K csv → DataFrame(date,open,high,low,close,volume)。"""
    df = pd.read_csv(path, on_bad_lines='skip', usecols=lambda c: c in (
        'date', 'open', 'high', 'low', 'close', 'volume'))
    df['date'] = df['date'].astype(str)
    df = df[['date', 'open', 'high', 'low', 'close', 'volume']].dropna()
    df['open'] = df['open'].astype(float)
    df['high'] = df['high'].astype(float)
    df['low'] = df['low'].astype(float)
    df['close'] = df['close'].astype(float)
    return df.tail(tail).reset_index(drop=True)


def _has_cjk(s):
    return bool(re.search(r'[\u4e00-\u9fff]', str(s or '')))


_ALIAS = {
    "INDEX.SH": "上证指数", "INDEX_CYB": "创业板指", "INDEX_KC50": "科创50",
    "INDEX_HS300": "沪深300", "INDEX_DIV": "红利指数",
    "macro_gold": "黄金", "macro_wti": "WTI原油", "macro_spx": "标普500",
    "macro_nasdaq": "纳指", "macro_kospi": "韩国KOSPI",
}


def _name_from_filename(fname: str) -> str:
    """600519.SH_贵州茅台-白酒龙头.csv → 贵州茅台。

    2026-12-08 修 bug：cache 下的文件叫 `600519_SH.csv`，旧逻辑取 `_` 后半段 → 名称变成 "SH"/"SZ"，
    所以「技术扫描 → 扫描股票池」整列没有股票名称。现在只接受含中文的名字，否则回退代码名表。
    """
    base = fname[:-4]
    if '_' in base:
        rest = base.split('_', 1)[1]
        cand = rest.split('-')[0]
        if _has_cjk(cand):
            return cand
        if _has_cjk(rest):                      # META_Meta-社交龙头(美股)
            return re.split(r'[（(]', rest)[0]
        return ''
    return base if _has_cjk(base) else ''


_NAME_MAP = None


def _code_names_paths():
    return [os.path.join(_DATA, 'code_names.json'),
            os.path.join(_ROOT, '..', 'data', 'code_names.json'),
            os.path.join(_ROOT, 'data', 'code_names.json')]


def _name_map():
    """代码 → 中文名（轻量表，由 smalltools/tools/code_names.py 从 kline_store 生成）。"""
    global _NAME_MAP
    if _NAME_MAP is not None:
        return _NAME_MAP
    _NAME_MAP = {}
    for p in _code_names_paths():
        try:
            with open(os.path.normpath(p), encoding='utf-8') as f:
                _NAME_MAP = json.load(f)
            break
        except (OSError, ValueError):
            continue
    return _NAME_MAP


def _name_of(sym: str, fname: str = '') -> str:
    """文件名优先（自建 csv 常带中文简称），否则查代码名表；再不行给指数/宏观别名。"""
    nm = _name_from_filename(fname) if fname else ''
    if nm:
        return nm
    if sym in _ALIAS:
        return _ALIAS[sym]
    m = re.match(r'^(\d{6})\.([A-Z]{2})$', str(sym or ''))
    if m:
        key = ('sh' if m.group(2) == 'SH' else 'sz') + m.group(1)
        got = _name_map().get(key) or _name_map().get(m.group(1))
        if got:
            return str(got)
    return ''


def _symbol_from_filename(fname: str) -> str:
    m = _SYMBOL_RE.match(fname)
    if m:
        return m.group(1)
    # cache 命名 600519_SH.csv → 600519.SH
    m2 = re.match(r'^([A-Z0-9]+)_([A-Z]{2})$', fname[:-4])
    return "%s.%s" % (m2.group(1), m2.group(2)) if m2 else fname[:-4]


def classify_trend(closes) -> str:
    """按 MA5/10/20 多空排列给标签（对应 APK 的 上升趋势/震荡/下降趋势）。"""
    n = len(closes)
    if n < 30:
        return "数据不足"
    c = np.asarray(closes, dtype=float)
    ma5, ma10, ma20 = c[-5:].mean(), c[-10:].mean(), c[-20:].mean()
    last = c[-1]
    if ma5 > ma10 > ma20 and last >= ma5:
        return "上升趋势"
    if ma5 < ma10 < ma20 and last <= ma5:
        return "下降趋势"
    return "震荡"


def _smalltools_path():
    p = os.path.abspath(os.path.join(_ROOT, "..", "smalltools"))
    if p not in sys.path:
        sys.path.insert(0, p)
    return p


def _pool_from_store(tail: int = 250):
    """全池（与 APK 的 daily_snapshot 同口径）：从 data/kline_store.json 读 800+ 只。

    2026-12-08 用户口径「171 只太少，按 APK 改」：APK 的扫描股票池 = 本机完整日线库，
    exe 原来只扫 AutoQuant/data/cache 的 160 个 csv（还缺名称）。改为优先用 kline_store
    （带 pklcache，秒级），csv 只作兜底。
    """
    try:
        _smalltools_path()
        from kline.kline_store import load_store
        st = load_store() or {}
    except Exception:  # noqa: BLE001
        return []
    items = []
    for code, ent in st.items():
        if not isinstance(ent, dict) or code.startswith(("sh000", "sz399")):
            continue
        snaps = [x for x in (ent.get("snaps") or []) if float(x.get("close") or 0) > 0][-tail:]
        if len(snaps) < 30:
            continue
        try:
            df = pd.DataFrame({
                "date": [str(x.get("date") or "") for x in snaps],
                "open": [float(x.get("open") or x["close"]) for x in snaps],
                "high": [float(x.get("high") or x["close"]) for x in snaps],
                "low": [float(x.get("low") or x["close"]) for x in snaps],
                "close": [float(x["close"]) for x in snaps],
                "volume": [float(x.get("volume") or 0) for x in snaps],
            })
        except Exception:  # noqa: BLE001
            continue
        b6 = code[-6:]
        ex = "SH" if code.startswith("sh") else "SZ"
        items.append(("%s.%s" % (b6, ex), str(ent.get("name") or ""), df, "__store__"))
    items.sort(key=lambda x: x[0])
    return items


def scan_pool():
    """扫描本地池：优先 **kline_store 全池**（与 APK 同口径），回退 cache/ + 根目录 csv。
    返回 [(symbol, name, kline_df), ...]，单文件读取失败自动跳过。"""
    full = _pool_from_store()
    if len(full) >= 100:
        return full
    items = []
    seen = set()
    if os.path.isdir(_CACHE):
        for fn in sorted(os.listdir(_CACHE)):
            if not fn.lower().endswith('.csv'):
                continue
            p = os.path.join(_CACHE, fn)
            try:
                df = _load_kline(p)
                if len(df) < 30:
                    continue
            except Exception:  # noqa: BLE001
                continue
            sym = _symbol_from_filename(fn)
            seen.add(sym)
            items.append((sym, _name_of(sym, fn), df, p))
    # 龙头/自选根目录兜底（cache 未覆盖的）
    if os.path.isdir(_DATA):
        for fn in sorted(os.listdir(_DATA)):
            if not fn.lower().endswith('.csv'):
                continue
            sym = _symbol_from_filename(fn)
            if sym in seen:
                continue
            p = os.path.join(_DATA, fn)
            try:
                df = _load_kline(p)
                if len(df) < 30:
                    continue
            except Exception:  # noqa: BLE001
                continue
            items.append((sym, _name_of(sym, fn), df, p))
    return items


def _fmt_pct(v):
    if v is None or np.isnan(v):
        return "—"
    return ("%+.2f%%" % v)


# ── K线形态识别（形态图谱：基于本地日K的轻量检测） ─────────────────
CANDLE_PATTERNS = ["全部", "红三兵", "三只乌鸦", "早晨之星", "黄昏之星",
                   "看涨吞没", "看跌吞没", "锤子线", "射击之星",
                   "十字星(变盘)", "放量长阳"]


def _body(o, c, i):
    return abs(c[i] - o[i])


def _rng(h, l, i):
    return h[i] - l[i] if h[i] > l[i] else 1e-9


def detect_candle_patterns(o, h, l, c, v):
    """扫描日K数组，返回 [(bar_index, pattern_name), ...]。

    o/h/l/c/v 均为 numpy 数组；仅识别最近 90 根（含）以内的形态。
    """
    n = len(c)
    hits = []
    start = max(2, n - 90)
    for i in range(start, n):
        r = _rng(h, l, i)
        b = _body(o, c, i)
        if r <= 0:
            continue
        # 吞没
        if (c[i] > o[i] and c[i - 1] < o[i - 1] and o[i] <= c[i - 1]
                and c[i] >= o[i - 1] and b > 0.5 * _body(o, c, i - 1)):
            hits.append((i, "看涨吞没"))
        elif (c[i] < o[i] and c[i - 1] > o[i - 1] and o[i] >= c[i - 1]
              and c[i] <= o[i - 1] and b > 0.5 * _body(o, c, i - 1)):
            hits.append((i, "看跌吞没"))
        # 红三兵 / 三只乌鸦
        if i >= 3 and (c[i] > o[i] and c[i - 1] > o[i - 1] and c[i - 2] > o[i - 2]
                       and c[i] > c[i - 1] > c[i - 2]
                       and o[i - 1] >= o[i - 2] and o[i] >= o[i - 1]):
            hits.append((i, "红三兵"))
        if i >= 3 and (c[i] < o[i] and c[i - 1] < o[i - 1] and c[i - 2] < o[i - 2]
                       and c[i] < c[i - 1] < c[i - 2]
                       and o[i - 1] <= o[i - 2] and o[i] <= o[i - 1]):
            hits.append((i, "三只乌鸦"))
        # 早晨/黄昏之星（小实体十字星作中继）
        if i >= 3:
            mid_r = _rng(h, l, i - 1)
            if mid_r > 0 and _body(o, c, i - 1) / mid_r < 0.3:
                if (c[i] > o[i] and c[i - 2] < o[i - 2]
                        and c[i] > (o[i - 2] + c[i - 2]) / 2.0):
                    hits.append((i, "早晨之星"))
                if (c[i] < o[i] and c[i - 2] > o[i - 2]
                        and c[i] < (o[i - 2] + c[i - 2]) / 2.0):
                    hits.append((i, "黄昏之星"))
        # 锤子线 / 射击之星（下影/上影 >= 2×实体）
        low_sh = min(o[i], c[i]) - l[i]
        up_sh = h[i] - max(o[i], c[i])
        if b < r * 0.5 and low_sh >= 2 * b and up_sh < b:
            hits.append((i, "锤子线"))
        if b < r * 0.5 and up_sh >= 2 * b and low_sh < b:
            hits.append((i, "射击之星"))
        # 十字星（变盘预警）
        if b <= r * 0.1:
            hits.append((i, "十字星(变盘)"))
        # 放量长阳
        if (i >= 1 and v[i] >= 1.5 * v[i - 1] and c[i] > o[i]
                and (c[i] - o[i]) >= r * 0.5):
            hits.append((i, "放量长阳"))
    return hits


def market_breadth(items, lookback=90):
    """候选池市场宽度：按日期聚合 涨/跌 家数、强势占比。

    返回 (adv_series, dec_series, strong_series, dates) 或 (None, None, None, None)。
    说明：数据来自本地自选/龙头池，为“池内宽度”，非全市场。
    """
    frames = []
    for _s, _n, df, _p in items:
        sub = df[['date', 'close']].tail(lookback).copy()
        if len(sub) < 5:
            continue
        sub.columns = ['date', _s]
        frames.append(sub)
    if not frames:
        return None, None, None, None
    joined = frames[0]
    for f in frames[1:]:
        joined = joined.merge(f, on='date', how='outer')
    if len(joined.columns) < 3:
        return None, None, None, None
    joined = joined.set_index('date').sort_index()
    joined = joined.dropna(axis=0, thresh=max(3, int(joined.shape[1] * 0.3)))
    if len(joined) < 10:
        return None, None, None, None
    prev = joined.shift(1)
    pct = (joined - prev) / prev.replace(0, np.nan)  # 首日 NaN
    adv = (pct > 0).sum(axis=1)
    dec = (pct < 0).sum(axis=1)
    tot = adv + dec
    strong = adv / tot.replace(0, np.nan)
    dates = list(joined.index)
    return adv, dec, strong, dates


# ── K线对话框（多面板全景：K线+MA+量能+MACD+RSI+OBV）─────────────
class KlineDialog(QDialog):
    """蜡烛 + MA5/10/20 + SAR 点 + 量能 + MACD + RSI + OBV 全景图。
    标题自动附加 make_tag 指标摘要。对齐 smalltools/_technicals 口径。"""

    def __init__(self, df, title, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(1060, 860)
        lay = QVBoxLayout(self)

        # 构造技术指标（snaps 旧→新；series 与 df 对齐）
        self._snaps = [
            {"date": str(r.date), "open": float(r.open), "high": float(r.high),
             "low": float(r.low), "close": float(r.close), "volume": float(r.volume)}
            for r in df.itertuples()]
        tag = make_tag(analyze(self._snaps))
        full_title = "%s   %s" % (title, tag) if tag else title

        fig = Figure(figsize=(10.2, 8.0), facecolor='#1e1e1e')
        self.canvas = FigureCanvas(fig)
        gs = fig.add_gridspec(5, 1, height_ratios=[5, 1.5, 1.8, 1.3, 1.8], hspace=0.08)
        ax = fig.add_subplot(gs[0]); ax.set_facecolor('#161616')
        ax_vol = fig.add_subplot(gs[1], sharex=ax); ax_vol.set_facecolor('#161616')
        ax_macd = fig.add_subplot(gs[2], sharex=ax); ax_macd.set_facecolor('#161616')
        ax_rsi = fig.add_subplot(gs[3], sharex=ax); ax_rsi.set_facecolor('#161616')
        ax_obv = fig.add_subplot(gs[4], sharex=ax); ax_obv.set_facecolor('#161616')
        self._draw(fig, ax, ax_vol, ax_macd, ax_rsi, ax_obv, df, full_title)
        lay.addWidget(self.canvas)

        bar = QHBoxLayout()
        bar.addWidget(QLabel("红涨绿跌(收盘>开盘) · 最近 %d 根日K · 主图含MA5/10/20与SAR"
                             % len(df)))
        bar.addStretch()
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        bar.addWidget(close_btn)
        lay.addLayout(bar)

    def _candles(self, ax, df, x, pad, ymax):
        for i in range(len(df)):
            o, h, l, c = (float(df['open'][i]), float(df['high'][i]),
                          float(df['low'][i]), float(df['close'][i]))
            color = '#ef5350' if c >= o else '#26a69a'
            ax.plot([i, i], [l, h], color=color, lw=1.0, zorder=2)
            body_b, body_h = min(o, c), abs(c - o)
            if body_h < pad * 0.02:
                body_h = max(ymax * 0.002, 1e-6)
            ax.add_patch(Rectangle((i - 0.32, body_b), 0.64, body_h,
                                   facecolor=color, edgecolor=color, zorder=3))

    def _draw(self, fig, ax, ax_vol, ax_macd, ax_rsi, ax_obv, df, title):
        n = len(df)
        x = np.arange(n)
        closes = df['close'].astype(float).values
        opens = df['open'].astype(float).values
        vols = df['volume'].astype(float).values
        ymin, ymax = df['low'].min(), df['high'].max()
        pad = (ymax - ymin) * 0.05 or ymax * 0.005

        self._candles(ax, df, x, pad, ymax)
        # MA5/10/20
        ma_cfg = [(5, '#ff9800', 'MA5'), (10, '#42a5f5', 'MA10'), (20, '#ab47bc', 'MA20')]
        for win, color, label in ma_cfg:
            if n < win:
                continue
            ma = pd.Series(closes).rolling(win).mean()
            ax.plot(x, ma, color=color, lw=1.1, label=label, zorder=4)
        # SAR 点（红=价在上方/多头，绿=价在下方/空头）
        series = compute_series(self._snaps, max_bars=n)
        sar_arr = series.get('sar') or []
        if len(sar_arr) == n:
            sar_np = np.array([float(v) if v is not None else np.nan for v in sar_arr])
            valid = ~np.isnan(sar_np)
            up = valid & (sar_np < closes)
            dns = valid & (sar_np > closes)
            ax.plot(x[up], sar_np[up], '.', color='#ff8a65', ms=3.5, label='SAR', zorder=5)
            ax.plot(x[dns], sar_np[dns], '.', color='#80deea', ms=3.5, zorder=5)

        ax.set_ylim(ymin - pad, ymax + pad)
        ax.set_xlim(-1, n)
        ax.grid(axis='y', color='#333333', lw=0.6, alpha=0.5)
        ax.set_title(title, color='#d4d4d4', fontsize=11)
        ax.legend(loc='upper left', fontsize=8, facecolor='#222222',
                  edgecolor='#444444', labelcolor='#d4d4d4')

        # 量能（红涨绿跌 + 量MA5）
        colors = np.where(closes >= opens, '#ef5350', '#26a69a')
        ax_vol.bar(x, vols, color=colors, width=0.7, alpha=0.75)
        if n >= 5:
            vma = pd.Series(vols).rolling(5).mean()
            ax_vol.plot(x, vma, color='#ffca28', lw=0.9, label='量MA5')
        ax_vol.set_ylabel('量', fontsize=8, color='#b0b0b0')
        ax_vol.legend(loc='upper left', fontsize=7, facecolor='#222222',
                      edgecolor='#444444', labelcolor='#d4d4d4')

        # MACD（dif/dea + 柱）
        md = series.get('macd') or {}
        dif_a = np.asarray(md.get('dif') or [], dtype=float)
        dea_a = np.asarray(md.get('dea') or [], dtype=float)
        hist_a = np.asarray(md.get('hist') or [], dtype=float)
        if len(hist_a) == n:
            hc = np.where(hist_a >= 0, '#ef5350', '#26a69a')
            ax_macd.bar(x, hist_a, color=hc, width=0.7, alpha=0.6)
            ax_macd.plot(x, dif_a, color='#ffca28', lw=1.0, label='DIF')
            ax_macd.plot(x, dea_a, color='#42a5f5', lw=1.0, label='DEA')
        ax_macd.axhline(0, color='#666666', lw=0.6)
        ax_macd.set_ylabel('MACD', fontsize=8, color='#b0b0b0')
        ax_macd.legend(loc='upper left', fontsize=7, facecolor='#222222',
                       edgecolor='#444444', labelcolor='#d4d4d4')

        # RSI(14) + 30/70
        rsi_a = np.asarray(series.get('rsi') or [], dtype=float)
        if len(rsi_a) == n:
            ax_rsi.plot(x, rsi_a, color='#ce93d8', lw=1.1, label='RSI14')
        ax_rsi.axhline(70, color='#ef5350', lw=0.6, ls='--')
        ax_rsi.axhline(30, color='#26a69a', lw=0.6, ls='--')
        ax_rsi.set_ylim(0, 100)
        ax_rsi.set_ylabel('RSI', fontsize=8, color='#b0b0b0')
        ax_rsi.legend(loc='upper left', fontsize=7, facecolor='#222222',
                      edgecolor='#444444', labelcolor='#d4d4d4')

        # OBV
        obv_a = np.asarray(series.get('obv') or [], dtype=float)
        if len(obv_a) == n:
            ax_obv.plot(x, obv_a, color='#80cbc4', lw=1.0, label='OBV')
        ax_obv.set_ylabel('OBV', fontsize=8, color='#b0b0b0')
        ax_obv.legend(loc='upper left', fontsize=7, facecolor='#222222',
                      edgecolor='#444444', labelcolor='#d4d4d4')

        # X 轴（只留最底行）
        ticks = np.unique(np.linspace(0, n - 1, 6).astype(int))
        for a in (ax, ax_vol, ax_macd, ax_rsi):
            a.tick_params(axis='x', labelbottom=False, colors='#b0b0b0', labelsize=8)
            a.tick_params(axis='y', colors='#b0b0b0', labelsize=8)
        ax_obv.set_xticks(ticks)
        ax_obv.set_xticklabels([df['date'][i][5:] for i in ticks], fontsize=8)
        ax_obv.tick_params(colors='#b0b0b0', labelsize=8)
        ax_obv.set_xlim(-1, n)
        fig.tight_layout()
        self.canvas.draw()


# ── 主页面 ──────────────────────────────────────────────────────────────
class StockDetailDialog(QDialog):
    """个股详情（2026-12-08，参考 APK StockDetailFragment 的核心指标卡）。

    用户口径：exe「技术扫描 → 扫描股票池」点股票名称要能进详情页。exe 没有 APK 那套多卡页面，
    这里给同等信息的单页：现价/涨跌 + 均线 + 位置(距60日高/低) + 动量(5/20/60日) +
    振幅/量比 + 趋势标签，并可一键跳到 K线全景图。
    """

    def __init__(self, sym, name, df, parent=None):
        super().__init__(parent)
        self.sym, self.name, self.df = sym, name or '', df
        self.setWindowTitle("股票详情 · %s %s" % (sym, self.name))
        self.resize(520, 430)
        self._build()

    def _build(self):
        c = np.asarray(self.df['close'].values, dtype=float)
        h = np.asarray(self.df['high'].values, dtype=float)
        l = np.asarray(self.df['low'].values, dtype=float)
        v = np.asarray(self.df['volume'].values, dtype=float)
        px = float(c[-1])
        prev = float(c[-2]) if len(c) >= 2 else px
        chg = (px / prev - 1) * 100 if prev else 0.0

        def ret(n):
            return (px / float(c[-n]) - 1) * 100 if len(c) >= n else float('nan')

        def ma(n):
            return float(c[-n:].mean()) if len(c) >= n else float('nan')

        hi60 = float(h[-60:].max()) if len(h) >= 5 else float('nan')
        lo60 = float(l[-60:].min()) if len(l) >= 5 else float('nan')
        amp20 = float(np.mean((h[-20:] - l[-20:]) / np.maximum(c[-21:-1], 1e-9)) * 100) \
            if len(c) >= 22 else float('nan')
        vr = float(v[-1] / np.mean(v[-6:-1])) if len(v) >= 6 and np.mean(v[-6:-1]) > 0 else float('nan')

        lay = QVBoxLayout(self)
        head = QLabel("%s  %s" % (self.name or '（无名称）', self.sym))
        head.setStyleSheet("font-size:16px;font-weight:bold;")
        lay.addWidget(head)
        price = QLabel("现价 %.2f  (%+.2f%%)   %s" % (px, chg, classify_trend(c)))
        price.setStyleSheet(
            "font-size:15px;font-weight:bold;color:%s;"
            % ("#ef5350" if chg >= 0 else "#26a69a"))
        lay.addWidget(price)

        rows = [
            ("均线", "MA5 %.2f · MA10 %.2f · MA20 %.2f · MA60 %.2f"
             % (ma(5), ma(10), ma(20), ma(60))),
            ("位置", "距60日高 %.1f%% · 距60日低 +%.1f%%"
             % ((px / hi60 - 1) * 100 if hi60 else float('nan'),
                (px / lo60 - 1) * 100 if lo60 else float('nan'))),
            ("动量", "5日 %+.2f%% · 20日 %+.2f%% · 60日 %+.2f%%" % (ret(5), ret(20), ret(60))),
            ("波动", "20日均振幅 %.2f%% · 量比 %.2f" % (amp20, vr)),
            ("区间", "近60日 高 %.2f / 低 %.2f" % (hi60, lo60)),
            ("数据", "%d 根日K（本地）" % len(c)),
        ]
        grid = QTableWidget(len(rows), 2)
        grid.setHorizontalHeaderLabels(["维度", "数值"])
        grid.verticalHeader().setVisible(False)
        grid.setEditTriggers(QAbstractItemView.NoEditTriggers)
        grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        grid.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        for i, (k, val) in enumerate(rows):
            grid.setItem(i, 0, QTableWidgetItem(k))
            grid.setItem(i, 1, QTableWidgetItem(val))
        lay.addWidget(grid, 1)

        btns = QHBoxLayout()
        kbtn = QPushButton("📈 K线全景图")
        kbtn.clicked.connect(self._open_kline)
        btns.addWidget(kbtn)
        cbtn = QPushButton("📋 复制代码")
        cbtn.clicked.connect(
            lambda: QApplication.clipboard().setText(self.sym.split('.')[0]))
        btns.addWidget(cbtn)
        btns.addStretch()
        ok = QPushButton("关闭")
        ok.clicked.connect(self.accept)
        btns.addWidget(ok)
        lay.addLayout(btns)

        tip = QLabel("与 APK 详情页同口径的核心指标（本地日K，非实时行情）")
        tip.setStyleSheet("color:#888;")
        lay.addWidget(tip)

    def _open_kline(self):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            dlg = KlineDialog(self.df, "%s %s" % (self.sym, self.name), self)
        finally:
            QApplication.restoreOverrideCursor()
        dlg.exec_()


class _Worker(QThread):
    """通用后台执行器（2026-09-16 exe 卡顿修复）。

    之前 scan/形态识别/市场宽度等重操作在 UI 线程同步跑，exe 里点击按钮后
    界面冻结数秒且无任何反馈（用户不知道是否在运行）。现在耗时计算全部
    移到 QThread，主线程只做表格/画布更新，执行期间按钮置灰 + 状态标签
    打点动画（⏳ 扫描中…），完成/失败即时回显。
    """
    done = pyqtSignal(object)
    fail = pyqtSignal(str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self._fn = fn

    def run(self):
        try:
            self.done.emit(self._fn())
        except Exception as e:  # noqa: BLE001
            self.fail.emit("%s: %s" % (type(e).__name__, e))


class StockTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._items = []          # [(symbol, name, df, path)]
        self._worker = None       # 后台 Worker 引用（防 GC）
        self._busy_timer = QTimer(self)   # 状态标签打点动画
        self._busy_timer.timeout.connect(self._tick_busy)
        self._busy_label = None
        self._busy_text = ""
        self._build_ui()

    def _tick_busy(self):
        if self._busy_label is None:
            return
        self._dots = getattr(self, "_dots", 0) + 1
        self._busy_label.setText("⏳ %s%s" % (self._busy_text, "." * (self._dots % 4)))

    def _busy(self, btn, label, text):
        btn.setEnabled(False)
        self._busy_label, self._busy_text, self._dots = label, text, 0
        label.setText("⏳ %s" % text)
        self._busy_timer.start(400)

    def _idle(self, btn):
        self._busy_timer.stop()
        self._busy_label = None
        btn.setEnabled(True)

    def _start_bg(self, job, on_done, on_fail, btn, label, busy):
        """统一入口：转圈 → 后台跑 job → 主线程 on_done/on_fail。"""
        if self._worker is not None and self._worker.isRunning():
            return False
        self._busy(btn, label, busy)
        w = _Worker(job)
        w.done.connect(on_done)
        w.fail.connect(on_fail)
        self._worker = w
        w.start()
        return True

    def _build_ui(self):
        layout = QVBoxLayout(self)

        # 2026-12-27 用户口径：删除原第一行空白状态条，把「刷新 / 埋伏」并入 K 线趋势行
        self.refresh_status = QLabel("")
        self.refresh_status.setStyleSheet("color:#8A8F98;")
        self.btn_refresh = QPushButton("🔄 刷新")
        self.btn_refresh.setToolTip("重扫股票池（与 APK 下拉刷新同口径）")
        self.btn_refresh.clicked.connect(self._refresh_all)

        # 2026-12-31：股池→扫描 控制条对齐 APK（埋伏 | 持仓成分 | 仅主板 | pos120 | 🔍搜索）
        (bar, self.om_cb, self.p120_cb, _, self.search_row,
         self.search_et, self.toggles, _) = apk_pool_bar(
            p=DARK, toggles=[("持仓成分", False, lambda _s=0: self._apply_filter())],
            search_submit=self._on_search, search_text_cb=self._on_search)
        layout.addWidget(bar)
        self._query = ""

        inner = QTabWidget()
        inner.setCornerWidget(self.btn_refresh, Qt.TopRightCorner)
        inner.addTab(self._build_trend_tab(), "K线趋势（扫描+标签）")
        # 2026-12-17：镜像 APK 技术扫描（TrendChartTabFragment）——「指标」作为本页子页，
        # 不再单列一级 Tab（原「股池 → 指标」已并入本页）。
        try:
            from ui.gui.apk_layout import LazyTab
            from ui.gui.indicator_tab import IndicatorTab
            self.indicator_tab = LazyTab(lambda: IndicatorTab(), "指标")
            inner.addTab(self.indicator_tab, "指标")
        except Exception as _e:  # noqa: BLE001
            print("[stock_tab] 指标子页加载失败: %s" % _e)
        inner.addTab(self._build_pool_tab(), "🏆 龙头/自选")
        inner.addTab(self._build_pattern_tab(), "🧭 形态图谱")
        inner.addTab(self._build_market_tab(), "市场图")
        # 2026-10-25 用户需求：热力图与 K线趋势/趋势图并行（APK 同口径迁移）
        inner.addTab(self._build_heatmap_tab(), "热力图（板块活跃度）")
        layout.addWidget(inner, 1)

        hint = QLabel("双击任一行打开该股 K线全景图（蜡烛+MA5/10/20+量+MACD+RSI+OBV+SAR）。"
                      "「形态图谱」识别本地池近期K线形态；「市场图」为候选池涨跌家数宽度（本地池，非全市场）。"
                      "池 = 本地 kline_store 全池（与 APK daily_snapshot 同口径，800+ 只）；兜底 AutoQuant/data/cache + 根目录龙头csv。")
        hint.setStyleSheet("color:#888;")
        layout.addWidget(hint)

    def _refresh_all(self):
        """股池→扫描 页统一刷新：重扫股票池 + 重读龙头/自选列表。"""
        try:
            if hasattr(self, "_load_pool"):
                self._load_pool()
            self.scan()
            self.refresh_status.setText("已触发刷新 %s" % QTime.currentTime().toString("HH:mm:ss"))
        except Exception as e:  # noqa: BLE001
            self.refresh_status.setText("刷新失败: %s" % str(e)[:100])

    # ── 子页1：K线趋势扫描 ──
    def _build_trend_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        row = QHBoxLayout()
        self.scan_btn = QPushButton("扫描股票池")
        self.scan_btn.clicked.connect(self.scan)
        row.addWidget(self.scan_btn)
        row.addWidget(QLabel("标签筛选:"))
        self.trend_filter = QComboBox()
        self.trend_filter.addItems(["全部", "上升趋势", "震荡", "下降趋势"])
        self.trend_filter.currentTextChanged.connect(self._apply_filter)
        row.addWidget(self.trend_filter)
        self.trend_status = QLabel("未扫描")
        self.trend_status.setStyleSheet("color:#9aa0a6;")
        row.addWidget(self.trend_status)
        row.addStretch()
        row.addWidget(self.refresh_status)
        self.trend_row = row
        lay.addLayout(row)

        self.trend_table = QTableWidget(0, 8)
        self.trend_table.setHorizontalHeaderLabels(
            ["代码", "名称", "收盘", "5日涨幅", "20日涨幅", "MA排列", "近120日高点距", "标签"])
        hdr = self.trend_table.horizontalHeader()
        for _i in range(self.trend_table.columnCount()):
            hdr.setSectionResizeMode(_i, QHeaderView.Interactive)
        hdr.setStretchLastSection(True)
        hdr.setStyleSheet(
            "QHeaderView::section{background:#141A24;color:#CFE3F2;border:none;"
            "border-right:1px solid #3A4654;}"
            "QHeaderView::handle{background:#3A4654;width:5px;}")
        hdr.setCursor(Qt.SplitHCursor)
        self.trend_table.setColumnWidth(0, 110)
        self.trend_table.setColumnWidth(1, 110)
        self.trend_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.trend_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.trend_table.cellDoubleClicked.connect(
            lambda r, c: self._open_kline(self._shown[r]))
        # 2026-12-08 用户口径：点「名称」列进个股详情页（参考 APK）
        self.trend_table.cellClicked.connect(
            lambda r, c: self._open_detail(self._shown, r) if c == 1 else None)
        lay.addWidget(self.trend_table, 1)
        return w

    def scan(self, _chain=None):
        """扫描股票池（后台线程，2026-09-16 修复 UI 冻结）。

        _chain：扫描完成后自动续跑的回调（如 _load_pool/_scan_patterns），
        供「未扫描先点其它页」的链式加载。
        """
        def job():
            import time
            t0 = time.perf_counter()
            return scan_pool(), time.perf_counter() - t0

        def on_done(res):
            items, dt = res
            self._items = items
            self._idle(self.scan_btn)
            self.trend_status.setText(
                "扫描完成: 共 %d 只 (%.1fs)，双击行打开 K线图" % (len(items), dt))
            self._apply_filter()
            if _chain:
                QTimer.singleShot(0, _chain)

        def on_fail(msg):
            self._idle(self.scan_btn)
            self.trend_status.setText("扫描失败: " + msg)

        self._start_bg(job, on_done, on_fail,
                       self.scan_btn, self.trend_status, "扫描中")

    def _on_search(self, text=None):
        """APK 同口径搜索框：代码/名称即时过滤扫描表。"""
        self._query = str(text if text is not None else self.search_et.text()).strip()
        self._apply_filter()

    def _apply_filter(self):
        if not self._items:
            self.trend_table.setRowCount(0)
            return
        f = self.trend_filter.currentText()
        q = str(getattr(self, "_query", "") or "").lower()
        only_main = bool(getattr(self, "om_cb", None) and self.om_cb.isChecked()) or main_board_only()
        p120 = bool(getattr(self, "p120_cb", None) and self.p120_cb.isChecked())
        hold_only = bool(getattr(self, "toggles", {}).get("持仓成分") and
                         self.toggles["持仓成分"].isChecked())
        hold_codes = set()
        if hold_only:
            try:
                import json
                with open(os.path.join(_DATA, 'holdings.json'), encoding='utf-8') as fh:
                    hold_codes = {"".join(ch for ch in str(h.get("code") or "") if ch.isdigit())[-6:]
                                  for h in (json.load(fh) or []) if isinstance(h, dict)}
            except Exception:  # noqa: BLE001
                pass
        rows = []
        for sym, name, df, _p in self._items:
            closes = df['close'].values
            tag = classify_trend(closes)
            if f != "全部" and tag != f:
                continue
            c6 = "".join(ch for ch in str(sym) if ch.isdigit())[-6:]
            if only_main and c6[:3] not in ('600', '601', '603', '605', '000', '001', '002', '003'):
                continue
            if q and q not in str(sym).lower() and q not in str(name or "").lower():
                continue
            if hold_only and c6 not in hold_codes:
                continue
            c = float(closes[-1])
            p5 = float(closes[-1]) / float(closes[-6]) - 1 if len(closes) >= 6 else np.nan
            p20 = float(closes[-1]) / float(closes[-21]) - 1 if len(closes) >= 21 else np.nan
            ma5 = closes[-5:].mean()
            ma10 = closes[-10:].mean()
            ma20 = closes[-20:].mean()
            h120 = closes[-120:].max() if len(closes) >= 30 else np.nan
            dist = (c / h120 - 1) * 100 if h120 and h120 > 0 else np.nan
            if p120:
                w120 = closes[-120:]
                lo = float(np.min(w120))
                hi = float(np.max(w120))
                if hi > lo and (c - lo) / (hi - lo) >= 0.5:
                    continue
            rows.append((sym, name, c, p5, p20, ma5, ma10, ma20, dist, tag))
        rows.sort(key=lambda r: r[0] != "上升趋势")
        # 上升趋势在前，其余按20日涨幅
        self.trend_table.setRowCount(len(rows))
        for i, (sym, name, c, p5, p20, ma5, ma10, ma20, dist, tag) in enumerate(rows):
            vals = [sym, name or "—", "%.2f" % c, _fmt_pct(p5 * 100), _fmt_pct(p20 * 100),
                    "%.2f/%.2f/%.2f" % (ma5, ma10, ma20),
                    _fmt_pct(dist), tag]
            for col, v in enumerate(vals):
                item = QTableWidgetItem(str(v))
                if col == 7:
                    if tag == "上升趋势":
                        item.setForeground(QColor("#ef5350"))
                    elif tag == "下降趋势":
                        item.setForeground(QColor("#26a69a"))
                    else:
                        item.setForeground(QColor("#e0b94f"))
                self.trend_table.setItem(i, col, item)
        self._shown = [(r[0], r[1], None) for r in rows]

    # ── 子页2：龙头/自选 ──
    def _build_pool_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        row = QHBoxLayout()
        self.pool_btn = QPushButton("刷新龙头/自选列表")
        self.pool_btn.clicked.connect(self._load_pool)
        row.addWidget(self.pool_btn)
        self.pool_status = QLabel("未加载")
        self.pool_status.setStyleSheet("color:#9aa0a6;")
        row.addWidget(self.pool_status)
        row.addStretch()
        lay.addLayout(row)

        self.pool_table = QTableWidget(0, 6)
        self.pool_table.setHorizontalHeaderLabels(
            ["代码", "名称", "收盘", "5日涨幅", "20日涨幅", "标签"])
        hdr = self.pool_table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.Stretch)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.pool_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.pool_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.pool_table.cellDoubleClicked.connect(
            lambda r, c: self._open_kline(self._pool_shown[r]))
        self.pool_table.cellClicked.connect(
            lambda r, c: self._open_detail(self._pool_shown, r) if c == 1 else None)
        lay.addWidget(self.pool_table, 1)
        return w

    def _load_pool(self):
        if not self._items:
            # 未扫描：先后台扫描，完成后自动续跑本方法（链式加载）
            if self._worker is not None and self._worker.isRunning():
                self.pool_status.setText("⏳ 正在扫描股票池，完成后请再点一次刷新…")
                return
            self.pool_status.setText("先扫描股票池，完成后自动加载龙头…")
            self.scan(_chain=self._load_pool)
            return

        def job():
            items = [(sym, name, df, p) for sym, name, df, p in self._items
                     if os.path.dirname(p) == _DATA]
            rows = []
            for sym, name, df, _p in items:
                closes = df['close'].values
                c = float(closes[-1])
                p5 = float(closes[-1]) / float(closes[-6]) - 1 if len(closes) >= 6 else np.nan
                p20 = float(closes[-1]) / float(closes[-21]) - 1 if len(closes) >= 21 else np.nan
                tag = classify_trend(closes)
                rows.append((sym, name, c, p5, p20, tag))
            return items, rows

        def on_done(res):
            items, rows = res
            self._idle(self.pool_btn)
            self.pool_table.setRowCount(len(rows))
            self._pool_shown = []
            for i, (sym, name, c, p5, p20, tag) in enumerate(rows):
                vals = [sym, name or "—", "%.2f" % c, _fmt_pct(p5 * 100), _fmt_pct(p20 * 100), tag]
                for col, v in enumerate(vals):
                    item = QTableWidgetItem(str(v))
                    if col == 5:
                        if tag == "上升趋势":
                            item.setForeground(QColor("#ef5350"))
                        elif tag == "下降趋势":
                            item.setForeground(QColor("#26a69a"))
                        else:
                            item.setForeground(QColor("#e0b94f"))
                    self.pool_table.setItem(i, col, item)
                self._pool_shown.append((sym, name, None))
            self.pool_status.setText("共 %d 只龙头/自选（双击打开K线）" % len(items))

        def on_fail(msg):
            self._idle(self.pool_btn)
            self.pool_status.setText("加载失败: " + msg)

        self._start_bg(job, on_done, on_fail,
                       self.pool_btn, self.pool_status, "加载龙头/自选中")

    # ── 子页3：形态图谱（本地池近期K线形态识别） ──
    def _build_pattern_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        row = QHBoxLayout()
        self.pattern_btn = QPushButton("🔍 扫描形态")
        self.pattern_btn.clicked.connect(self._scan_patterns)
        row.addWidget(self.pattern_btn)
        row.addWidget(QLabel("形态:"))
        self.pattern_combo = QComboBox()
        self.pattern_combo.addItems(CANDLE_PATTERNS)
        self.pattern_combo.currentTextChanged.connect(self._apply_pattern)
        row.addWidget(self.pattern_combo)
        self.pattern_status = QLabel("未扫描")
        self.pattern_status.setStyleSheet("color:#9aa0a6;")
        row.addWidget(self.pattern_status)
        row.addStretch()
        lay.addLayout(row)

        self.pattern_table = QTableWidget(0, 7)
        self.pattern_table.setHorizontalHeaderLabels(
            ["代码", "名称", "形态", "出现日期", "距当前(日)", "5日涨幅", "当时趋势"])
        hdr = self.pattern_table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.Stretch)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.pattern_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.pattern_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.pattern_table.cellDoubleClicked.connect(
            lambda r, c: self._open_kline(self._pattern_shown[r]))
        lay.addWidget(self.pattern_table, 1)
        return w

    def _scan_patterns(self):
        if not self._items:
            if self._worker is not None and self._worker.isRunning():
                self.pattern_status.setText("⏳ 正在扫描股票池，完成后请再点一次扫描…")
                return
            self.pattern_status.setText("先扫描股票池，完成后自动识别形态…")
            self.scan(_chain=self._scan_patterns)
            return

        def job():
            import time
            t0 = time.perf_counter()
            rows = []
            for sym, name, df, _p in self._items:
                try:
                    o = df['open'].values.astype(float)
                    h = df['high'].values.astype(float)
                    l = df['low'].values.astype(float)
                    c = df['close'].values.astype(float)
                    v = df['volume'].values.astype(float)
                except Exception:  # noqa: BLE001
                    continue
                n = len(c)
                hits = detect_candle_patterns(o, h, l, c, v)
                # 同一形态只留最近一次出现
                latest = {}
                for idx, pname in hits:
                    latest[pname] = idx
                for pname, idx in latest.items():
                    p5 = (float(c[idx]) / float(c[idx - 5]) - 1) * 100 if idx >= 5 else float('nan')
                    tag = classify_trend(c[:idx + 1])
                    rows.append((sym, name, pname, str(df['date'][idx]),
                                 n - 1 - idx, p5, tag))
            return rows, time.perf_counter() - t0

        def on_done(res):
            rows, dt = res
            self._pattern_rows = rows
            self._idle(self.pattern_btn)
            self.pattern_status.setText(
                "共识别到 %d 条形态（%.1fs），可筛选或双击打开K线" % (len(rows), dt))
            self._apply_pattern()

        def on_fail(msg):
            self._idle(self.pattern_btn)
            self.pattern_status.setText("形态识别失败: " + msg)

        self._start_bg(job, on_done, on_fail,
                       self.pattern_btn, self.pattern_status, "识别中")

    def _apply_pattern(self):
        self.pattern_table.setRowCount(0)
        self._pattern_shown = []
        f = self.pattern_combo.currentText()
        rows = [r for r in getattr(self, '_pattern_rows', [])
                if f == "全部" or r[2] == f]
        rows.sort(key=lambda r: (r[4], r[0]))  # 距当前越近越靠前
        self.pattern_table.setRowCount(len(rows))
        for i, (sym, name, pname, date, dist, p5, tag) in enumerate(rows):
            vals = [sym, name, pname, date, str(dist), _fmt_pct(p5), tag]
            for col, val in enumerate(vals):
                item = QTableWidgetItem(val)
                if col == 2:
                    if pname in ("红三兵", "早晨之星", "看涨吞没", "锤子线", "放量长阳"):
                        item.setForeground(QColor("#ef5350"))
                    elif pname in ("三只乌鸦", "黄昏之星", "看跌吞没", "射击之星"):
                        item.setForeground(QColor("#26a69a"))
                    else:
                        item.setForeground(QColor("#e0b94f"))
                if col == 6:
                    if tag == "上升趋势":
                        item.setForeground(QColor("#ef5350"))
                    elif tag == "下降趋势":
                        item.setForeground(QColor("#26a69a"))
                    else:
                        item.setForeground(QColor("#9aa0a6"))
                self.pattern_table.setItem(i, col, item)
            self._pattern_shown.append((sym, name, None))

    # ── 子页5：板块资金活跃度热力图（2026-10-25，与 APK 热力图同口径） ──
    def _build_heatmap_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        self.heat_fig = Figure(figsize=(9.5, 5.6), facecolor="#1e1e1e")
        self.heat_canvas = FigureCanvas(self.heat_fig)

        row = QHBoxLayout()
        self.heat_btn = QPushButton("刷新热力图")
        self.heat_btn.clicked.connect(self._refresh_heatmap)
        row.addWidget(self.heat_btn)
        row.addWidget(QLabel("回看天数:"))
        self.heat_days = QComboBox()
        self.heat_days.addItems(["10", "20", "30"])
        self.heat_days.currentTextChanged.connect(lambda _t: self._refresh_heatmap())
        row.addWidget(self.heat_days)
        self.heat_status = QLabel("未加载")
        self.heat_status.setStyleSheet("color:#9aa0a6;")
        row.addWidget(self.heat_status)
        row.addStretch()
        lay.addLayout(row)
        lay.addWidget(self.heat_canvas, 1)
        return w

    def _refresh_heatmap(self):
        days = int(self.heat_days.currentText())

        def job():
            from sector import sector_heatmap as SH # noqa: PLC0415
            members = SH.sector_members()
            out = []
            for sec, m in members.items():
                ds, chg, amt = SH.board_daily(sec, m, days)
                if len(chg) < max(5, days // 2):
                    continue
                out.append((sec, ds, SH.activity(chg, amt)))
            if not out:
                return None
            n = min(len(x[2]) for x in out)
            out = [(s, d[-n:], a[-n:]) for s, d, a in out]
            out.sort(key=lambda x: x[2][-1], reverse=True)
            return out, days

        def on_done(res):
            self._idle(self.heat_btn)
            if not res:
                self.heat_status.setText("板块数据不足（需 kline_store 有成分股日K）")
                return
            rows, ds = res
            try:
                self._draw_heatmap(rows)          # 绘图留主线程
                self.heat_status.setText(
                    "%d 个板块 · 最近 %d 日（红=资金活跃 / 绿=冷清）" % (len(rows), ds))
            except Exception as e:                # noqa: BLE001
                self.heat_status.setText("绘图失败: %s" % e)

        def on_fail(msg):
            self._idle(self.heat_btn)
            self.heat_status.setText("热力图失败: " + msg)

        self._start_bg(job, on_done, on_fail,
                       self.heat_btn, self.heat_status, "计算板块活跃度中")

    def _draw_heatmap(self, rows):
        import numpy as np                        # noqa: PLC0415
        fig = self.heat_fig
        fig.clear()
        ax = fig.add_subplot(111)
        ax.set_facecolor("#1e1e1e")
        names = [r[0] for r in rows]
        dates = rows[0][1]
        mat = np.array([r[2] for r in rows], dtype=float)
        im = ax.imshow(mat, aspect="auto", cmap="RdBu_r", vmin=-60, vmax=60)
        ax.set_yticks(range(len(names)))
        ax.set_yticklabels(names, fontsize=7, color="#dddddd")
        step = max(1, len(dates) // 8)
        ax.set_xticks(range(0, len(dates), step))
        ax.set_xticklabels([dates[i][5:] for i in range(0, len(dates), step)],
                           rotation=45, fontsize=7, color="#dddddd")
        ax.set_title("板块资金活跃度（0.6×量能偏离 + 0.4×涨幅强度，0 轴=常态）",
                     fontsize=9, color="#ffffff")
        cb = fig.colorbar(im, ax=ax, fraction=0.03, pad=0.01)
        cb.ax.tick_params(labelsize=7, colors="#dddddd")
        fig.tight_layout()
        self.heat_canvas.draw_idle()

    # ── 子页4：市场图（候选池涨跌家数宽度 + 强势占比） ──
    def _build_market_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)

        self.market_fig = Figure(figsize=(9.5, 5.2), facecolor='#1e1e1e')
        self.market_canvas = FigureCanvas(self.market_fig)

        row = QHBoxLayout()
        self.market_btn = QPushButton("刷新市场图")
        self.market_btn.clicked.connect(self._refresh_market)
        row.addWidget(self.market_btn)
        row.addWidget(QLabel("回看窗口:"))
        self.market_look = QComboBox()
        self.market_look.addItems(["40", "60", "90", "120"])
        self.market_look.currentTextChanged.connect(lambda _t: self._refresh_market())
        row.addWidget(self.market_look)
        self.market_status = QLabel("未加载")
        self.market_status.setStyleSheet("color:#9aa0a6;")
        row.addWidget(self.market_status)
        row.addStretch()
        lay.addLayout(row)

        lay.addWidget(self.market_canvas, 1)
        self.market_look.blockSignals(True)
        self.market_look.setCurrentText("90")
        self.market_look.blockSignals(False)
        return w

    def _refresh_market(self):
        if not self._items:
            if self._worker is not None and self._worker.isRunning():
                self.market_status.setText("⏳ 正在扫描股票池，完成后请再点刷新…")
                return
            self.market_status.setText("先扫描股票池，完成后自动刷新市场图…")
            self.scan(_chain=self._refresh_market)
            return
        if len(self._items) < 3:
            self.market_status.setText("候选池股票不足（<3只），请先确保 data/cache 有日K数据")
            return
        look = int(self.market_look.currentText())

        def job():
            return market_breadth(self._items, look)   # 耗时计算放后台

        def on_done(res):
            adv, dec, strong, dates = res
            self._idle(self.market_btn)
            if adv is None:
                self.market_status.setText("数据不足，无法计算宽度（请检查候选池日K数量）")
                return
            self.market_status.setText(
                "候选池 %d 只 · 共 %d 个交易日 · 红涨/绿跌家数 + 强势占比"
                % (len(self._items), len(adv)))
            self._draw_market(adv, dec, strong, dates)  # 绘图留主线程

        def on_fail(msg):
            self._idle(self.market_btn)
            self.market_status.setText("市场图刷新失败: " + msg)

        self._start_bg(job, on_done, on_fail,
                       self.market_btn, self.market_status, "计算市场宽度中")

    def _draw_market(self, adv, dec, strong, dates):
        """主线程绘图（2026-09-16 从 _refresh_market 拆出，matplotlib 不可跨线程）。"""
        fig = self.market_fig
        fig.clf()
        ax1 = fig.add_subplot(211)
        ax2 = fig.add_subplot(212, sharex=ax1)
        for a in (ax1, ax2):
            a.set_facecolor('#161616')
            a.tick_params(colors='#b0b0b0', labelsize=8)
            a.grid(axis='y', color='#333333', lw=0.6, alpha=0.5)
        x = np.arange(len(adv))
        ax1.bar(x - 0.2, adv.values, width=0.4, color='#ef5350', alpha=0.85, label='上涨家数')
        ax1.bar(x + 0.2, dec.values, width=0.4, color='#26a69a', alpha=0.85, label='下跌家数')
        net = adv.values - dec.values
        ax1.plot(x, net, color='#ffca28', lw=1.0, label='净上涨(涨-跌)')
        ax1.legend(loc='upper left', fontsize=8, facecolor='#222222',
                   edgecolor='#444444', labelcolor='#d4d4d4')
        ax1.set_ylabel('家数', fontsize=8, color='#b0b0b0')

        str_v = strong.values * 100
        ax2.plot(x, str_v, color='#80cbc4', lw=1.2, label='强势占比%')
        if len(str_v) >= 10:
            sma = pd.Series(str_v).rolling(10).mean()
            ax2.plot(x, sma, color='#ffca28', lw=1.0, label='占比MA10')
        ax2.axhline(50, color='#888888', lw=0.6, ls='--')
        ax2.set_ylim(0, 100)
        ax2.set_ylabel('强势占比%', fontsize=8, color='#b0b0b0')
        ax2.legend(loc='upper left', fontsize=8, facecolor='#222222',
                   edgecolor='#444444', labelcolor='#d4d4d4')

        ticks = np.unique(np.linspace(0, len(dates) - 1, 8).astype(int))
        ax2.set_xticks(ticks)
        ax2.set_xticklabels([str(dates[i])[5:] for i in ticks], fontsize=8)
        ax1.tick_params(axis='x', labelbottom=False)
        fig.suptitle("候选池市场宽度（红=上涨家数/绿=下跌家数）与强势占比（本地候选池，非全市场）",
                     color='#cccccc', fontsize=10)
        fig.tight_layout(rect=(0, 0, 1, 0.96))
        self.market_canvas.draw()

    def _ensure_scanned(self):
        """供同步路径取已扫描 items（未扫描时触发后台扫描并返回空）。"""
        if not self._items:
            self.scan()
        return self._items

    def _open_detail(self, shown, row):
        """点「名称」列 → 个股详情页（2026-12-08 用户要求，参考 APK 详情页）。"""
        try:
            sym, name, _ = shown[row]
        except (IndexError, TypeError, ValueError):
            return
        for s, n, df, _p in self._items:
            if s == sym:
                StockDetailDialog(sym, name or n, df, self).exec_()
                return

    def _open_kline(self, entry):
        if not entry:
            return
        sym, name, _ = entry
        for s, n, df, p in self._items:
            if s == sym:
                QApplication.setOverrideCursor(Qt.WaitCursor)  # 绘图期间转圈
                try:
                    dlg = KlineDialog(df, "%s %s" % (sym, name), self)
                finally:
                    QApplication.restoreOverrideCursor()
                dlg.exec_()
                return
