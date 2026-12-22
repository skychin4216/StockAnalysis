# -*- coding: utf-8 -*-
"""复盘工具台 CLI（2026-09-18 转正；AutoQuant GUI「📝 复盘」页与命令行同一入口）。

来源：2026-09-17 深夜临时脚本转正；2026-09-18 收盘复盘三需求升级：
  · 信号票巡诊 signal（近N日逐票 1~5日/至今涨跌 + 统一表基本面8列 + 主力成本，涨红跌绿）
  · 实仓/埋伏/巡诊统一口径：名称 代码 主力成本 PE静 PB 营收% 净利% ROE% PEG 距60日高
  · 埋伏扫描补 KDJ/BOLL/均线粘合/换手/量比/VOL 技术列

    python review_tools.py pick  [--days 6] [--push]   # 选股复盘：T+1/T+3胜率/超额 + 高PE占比
    python review_tools.py signal [--days 5] [--push]  # 信号票巡诊：近N日逐票明细
    python review_tools.py holdings [--push]           # 实仓风险扫描（A2闸口径）
    python review_tools.py fedhike [--push]            # 美联储加息影响表
    python review_tools.py ambush [--universe etf]     # 埋伏扫描：ETF全景(默认)/热门板块

数据：picks = records/pick_ledger.jsonl；行情 = data/kline_store.json +
新浪日K兜底合并（_Bars 新鲜度检查）；PE静/PB/换手/量比 = _sector_quote（腾讯）；
营收/净利/ROE = 东财 em_perf_map（当日缓存）；主力成本 = _chip_dist 移动筹码。
表格 PNG 落 data/review_tables/（涨红 #C62828 / 跌绿 #1B7A3D）。
"""
import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time
from datetime import datetime

import requests

ROOT = os.path.dirname(HERE)
try:
    from util import bootstrap as _bootstrap
    ROOT = _bootstrap.repo_root()
except Exception:  # noqa: BLE001
    pass
DATA = os.path.join(ROOT, "data")
LEDGER = os.path.join(HERE, "..", "data", "selection_records", "engine_live", "pick_ledger.jsonl")
HOLDINGS = os.path.join(DATA, "holdings.json")

sys.path.insert(0, HERE)
from util.prod_paths import review_dir  # noqa: E402
TABLE_DIR = review_dir()
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)          # 2026-11-19：core.trading.instrument 单一事实源
from util import bootstrap as _bs_path 
_bs_path.ensure_path()
from report.table_img import render_table  # noqa: E402
from util.code_name import resolve_name  # 2026-12-13 统一补名
try:
    from core.trading.instrument import to_secid as _to_secid  # noqa: E402
except ImportError:  # noqa: BLE001
    _to_secid = None

_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
UP_RED, DN_GREEN = "#C62828", "#1B7A3D"


# ─────────────────────────── 周期归一（2026-12-12） ───────────────────────────

def period_label(raw):
    """各种周期写法 → 统一中文（短线/中线/长线/基金）。

    PC 各表的「周期」列来源不统一：
      · 选股台账 picks[].period  → 已是中文「短线/中线/长线」
      · APK 台账 order_type      → 英文「ShortTermQuant/MidTermQuant/LongTermQuant」
      · PC 推送主表「周期」列      → 英文「short/mid/long」
    双端（APK `PickSignalReview.periodOf`）用同一套规则，保证导出/截图口径一致。
    """
    s = str(raw or "").strip()
    if not s:
        return "—"
    exact = {
        "短线": "短线", "中线": "中线", "长线": "长线", "基金": "基金",
        "short": "短线", "mid": "中线", "long": "长线", "fund": "基金",
        "shortterm": "短线", "midterm": "中线", "long_term": "长线",
        "etf_five_condition": "基金",
        "ShortTermQuant": "短线", "MidTermQuant": "中线",
        "LongTermQuant": "长线", "FundQuant": "基金",
        "UltraShortQuant": "短线",
    }
    if s in exact:
        return exact[s]
    low = s.lower()
    if "short" in low:
        return "短线"
    if "mid" in low:
        return "中线"
    if "long" in low:
        return "长线"
    if "fund" in low or "etf" in low:
        return "基金"
    return s


# ─────────────────────────── 行情/基本面取数 ───────────────────────────

def _tx_quotes(codes):
    """腾讯实时批量行情：{code: {name, price, pe, pb, turn, vr, amount_yi}}。"""
    out = {}
    bare2full = {c[2:]: c for c in codes if len(c) > 2}
    for i in range(0, len(codes), 50):
        batch = codes[i:i + 50]
        url = "https://qt.gtimg.cn/q=" + ",".join(batch)
        try:
            r = requests.get(url, headers=_UA, timeout=8)
            for line in r.content.decode("gbk", "ignore").split(";"):
                line = line.strip()
                if "=" not in line:
                    continue
                v = line.split("=", 1)[1].strip('"').split("~")
                if len(v) < 50 or not v[2]:
                    continue
                key = bare2full.get(v[2]) or v[2]   # 键 = 完整代码(sh600519)
                out[key] = {"name": v[1], "price": _f(v[3]), "pe": _f(v[39]),
                            "pb": _f(v[46]), "turn": _f(v[38]),
                            "vr": _f(v[49]), "amount_yi": _f(v[37]) and _f(v[37]) / 1e4}
        except Exception as e:  # noqa: BLE001
            print("腾讯行情失败: %r" % e, file=sys.stderr)
    return out


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _tx_code(x):
    """任意代码格式 → 腾讯格式 sh600519。支持 em(1.600141)/裸码(600141)/前缀(sh600519)。

    2026-11-19：收敛到 core.trading.instrument 单一事实源（与 QMT/APK 同口径），
    旧版按首位猜(569→sh)与 instrument 规则有细节差异；instrument 不可用时回退原逻辑。
    """
    c = str(x or "")
    if _to_secid is not None:
        try:
            return _to_secid(c)
        except Exception:  # noqa: BLE001
            pass
    if "." in c:
        return ("sh" if c.startswith("1.") else "sz") + c.split(".", 1)[1]
    if c[:2] in ("sh", "sz", "bj"):
        return c
    if not c:
        return c
    return ("sh" if c[0] in "569" else "sz") + c


def _sina_snaps(code, lmt=130):
    """新浪日K兜底（kline_store 缺票/落后期）：全字段 snaps（volume 统一为手）。"""
    try:
        url = ("https://quotes.sina.cn/cn/api/jsonp_v2.php/=/CN_MarketDataService."
               "getKLineData?symbol=%s&scale=240&ma=no&datalen=%d"
               % (code.lower(), lmt))
        t = requests.get(url, headers=dict(_UA, Referer="https://finance.sina.com.cn"),
                         timeout=8).text
        i = t.find("=(")               # 响应形如 "=([...])"
        j = t.rfind("]")
        if i < 0 or j < 0:
            return []
        arr = json.loads(t[i + 2:j + 1])
        snaps, prev = [], None
        for x in arr:
            c = _f(x.get("close"))
            snaps.append({
                "date": str(x.get("day") or "")[:10],
                "open": _f(x.get("open")), "high": _f(x.get("high")),
                "low": _f(x.get("low")), "close": c,
                "volume": (_f(x.get("volume")) or 0) / 100.0,   # 股 → 手（store 量纲）
                "changePct": ((c / prev - 1) * 100) if (c and prev) else 0.0,
            })
            prev = c
        return [s for s in snaps if s["close"]]
    except Exception:  # noqa: BLE001
        return []


class _Bars:
    """K线统一视图：kline_store 优先，新浪兜底合并（新鲜度检查 + 量纲统一）。"""

    def __init__(self):
        self._store = None
        self._miss = {}

    def _load(self):
        if self._store is None:
            try:
                # 2026-11-19：用消毒入口——平安银行 11-13 串码(3634)等脏点若不消毒，
                # 选股复盘「短5高」/信号巡诊会把脏 high 当 N日最高，算出 +30000% 假收益。
                from kline.kline_store import load_store_sanitized
                self._store = load_store_sanitized()[0]   # 返回 (store, fixed_count)
            except Exception as e:  # noqa: BLE001
                print("kline_store 加载失败: %r" % e, file=sys.stderr)
                self._store = {}
        return self._store

    def snaps(self, code):
        """完整 snaps（date/open/high/low/close/volume/changePct），升序。"""
        if code in self._miss:
            return self._miss[code]
        src = (self._load().get(code) or {}).get("snaps") or []
        snaps = [s for s in src if s.get("date") and s.get("close")]
        fb = _sina_snaps(code, 130)
        if fb and (not snaps or fb[-1]["date"] > snaps[-1]["date"]):
            fd = {s["date"] for s in fb}
            snaps = [s for s in snaps if s["date"] not in fd] + fb
        elif not snaps:
            snaps = fb
        self._miss[code] = snaps
        return snaps

    def series(self, code):
        return [(s["date"], s["close"]) for s in self.snaps(code)]

    def range_fwd(self, code, d0, n):
        """d0 之后第 n 个交易日的 (最低价, 最高价)；不存在返回 None。

        2026-09-19 用户需求：巡诊记录「当日最低~最高价区间」而非收盘价。
        """
        snaps = self.snaps(code)
        ds = [s.get("date") for s in snaps]
        if d0 not in ds:
            return None
        j = ds.index(d0) + n
        if j >= len(snaps):
            return None
        s = snaps[j]
        lo = s.get("low") or s.get("close")
        hi = s.get("high") or s.get("close")
        if not lo or not hi:
            return None
        return (float(lo), float(hi))

    def ret_fwd(self, code, d0, n):
        """d0 收盘 → n 个交易日后收盘的涨跌%；d0 不在序列返回 None。"""
        bars = self.series(code)
        ds = [d for d, _c in bars]
        if d0 not in ds:
            return None
        i = ds.index(d0)
        if i >= len(bars) - 1 or not bars[i][1]:
            return None
        k = min(n, len(bars) - 1 - i)
        if not bars[i + k][1]:
            return None
        return (bars[i + k][1] / bars[i][1] - 1) * 100


# ─────────────────────────── 技术指标（轻量，同统一表口径） ───────────────────────────

def _kdj_str(snaps, n=9):
    """KDJ(9,3,3)：返回 'J=72↑' / 'J=-5↓'（J>100 短期见顶 / <0 见底）。"""
    if len(snaps) < n + 2:
        return "—"
    k = d = 50.0
    j_hist = []
    for i in range(len(snaps)):
        win = snaps[max(0, i - n + 1):i + 1]
        hh = max(s["high"] or 0 for s in win)
        ll = min(s["low"] or 1e9 for s in win)
        c = snaps[i]["close"]
        rsv = 50.0 if hh <= ll or not c else (c - ll) / (hh - ll) * 100
        k = k * 2 / 3 + rsv / 3
        d = d * 2 / 3 + k / 3
        j_hist.append(3 * k - 2 * d)
    j, j_prev = j_hist[-1], j_hist[-2]
    if j != j:
        return "—"
    arrow = "↑" if j >= j_prev else "↓"
    return "J=%.0f%s" % (j, arrow)


def _boll_str(snaps, n=20, k=2.0):
    """BOLL(20,2) 位置：破上轨/上沿/中上/中下/下沿/破下轨。"""
    if len(snaps) < n:
        return "—"
    cs = [s["close"] for s in snaps[-n:]]
    mid = sum(cs) / n
    sd = (sum((c - mid) ** 2 for c in cs) / n) ** 0.5
    up, dn = mid + k * sd, mid - k * sd
    c = snaps[-1]["close"]
    if up <= dn:
        return "—"
    p = (c - dn) / (up - dn)
    if p > 1:
        return "↑破上轨"
    if p > 0.75:
        return "上轨下沿"
    if p > 0.5:
        return "中上"
    if p > 0.25:
        return "中下"
    if p > 0:
        return "下轨上沿"
    return "↓破下轨"


def _ma_str(snaps):
    """MA5/10/20 形态：多头排列 / 粘合 / 发散。"""
    cs = [s["close"] for s in snaps]
    if len(cs) < 20:
        return "—"
    ma5 = sum(cs[-5:]) / 5
    ma10 = sum(cs[-10:]) / 10
    ma20 = sum(cs[-20:]) / 20
    if ma5 > ma10 > ma20:
        return "多头"
    if ma20 and (max(ma5, ma10, ma20) - min(ma5, ma10, ma20)) / ma20 < 0.02:
        return "粘合"
    return "发散"


def _vol_str(snaps, amount_yi=None, vr=None):
    """VOL：当日成交额（亿）+ 放/缩量标注（量比口径）。"""
    amt = amount_yi
    if amt is None and len(snaps) >= 2:
        s = snaps[-1]
        amt = (s["close"] or 0) * (s["volume"] or 0) * 100 / 1e8   # 手→股→元
    if amt is None or amt <= 0:
        return "—"
    tag = ""
    if vr is not None:
        tag = "↑放" if vr >= 1.2 else ("↓缩" if vr <= 0.8 else "")
    return ("%.1f亿%s" % (amt, tag)) if amt >= 1 else ("%.0f万%s" % (amt * 1e4, tag))


def _dd60(snaps):
    """距 60 日最高收盘 %。"""
    cs = [s["close"] for s in snaps[-60:] if s["close"]]
    if not cs:
        return None
    return (cs[-1] / max(cs) - 1) * 100


def _fund_map(codes_full):
    """统一表基本面 + 换手/量比：{full_code: {pe_static,pb,ystz,sjltz,roe,peg,turn,vr}}。

    PE静/PB/换手/量比 ← _sector_quote.quotes（腾讯批量）；
    营收%/净利%/ROE% ← _board_peg_report.em_perf_map（东财，当日缓存）；
    PEG = PE静 ÷ 营收增速（同统一表口径，PE≤0/增速≤0/>50 → None）。
    """
    out = {c: {} for c in codes_full}
    if not codes_full:
        return out
    q = {}
    try:
        from sector.sector_quote import quotes
        q = quotes([(c, c[2:], "") for c in codes_full]) or {}
    except Exception as e:  # noqa: BLE001
        print("基本面行情失败: %r" % e, file=sys.stderr)
    perf = {}
    try:
        from market.board_peg_report import em_perf_map
        perf = em_perf_map([c[2:] for c in codes_full]) or {}
    except Exception as e:  # noqa: BLE001
        print("业绩取数失败: %r" % e, file=sys.stderr)
    for c in codes_full:
        qq, pf = q.get(c) or {}, perf.get(c[2:]) or {}
        pe = qq.get("pe_static")
        if not pe or pe <= 0:
            pe = None
        pb = qq.get("pb")
        if not pb or pb <= 0:
            pb = None
        ystz = pf.get("ystz")
        peg = None
        if pe and ystz and ystz > 0:
            peg = pe / ystz if pe / ystz <= 50 else None
        out[c] = {"pe_static": pe, "pb": pb, "ystz": ystz,
                  "sjltz": pf.get("sjltz"), "roe": pf.get("roe"), "peg": peg,
                  "turn": qq.get("turn"), "vr": qq.get("vr")}
    return out


def _main_cost(snaps):
    """主力成本（移动筹码：前30%大成交日按量加权典型价）。"""
    try:
        from signals.chip_dist import compute
        r = compute(snaps[-120:])
        return r.get("main_cost") if r and "error" not in r else None
    except Exception:  # noqa: BLE001
        return None


def _trapped_cost(snaps):
    """套牢盘成本（高位成交密集被套均价）。"""
    try:
        from signals.chip_dist import compute
        r = compute(snaps[-120:])
        return r.get("trapped_cost") if r and "error" not in r else None
    except Exception:  # noqa: BLE001
        return None


def _floor_str(snaps):
    """被守护底线（阶梯式）+ 守/破状态。"""
    try:
        from signals.chip_dist import compute, _floor_cost
        r = compute(snaps[-120:])
        if not r or "error" in r:
            return "—"
        sub = snaps[-120:]
        lows = [float(s["low"]) for s in sub]
        fc, held, _ = _floor_cost(lows, 0.015)
        return "%.1f(%s)" % (fc, "守" if held else "破")
    except Exception:  # noqa: BLE001
        return "—"


def _risk_level(pe):
    if pe is None:
        return "—", ""
    if pe < 0:
        return "高风险", "亏损"
    if pe > 50:
        return "高风险", "高估值PE%g" % pe
    if pe > 30:
        return "中风险", "PE%g偏高" % pe
    return "低风险", "PE合理"


def _f1(v):
    return "%.1f" % v if isinstance(v, (int, float)) and v == v else "—"


def _f2(v):
    return "%.2f" % v if isinstance(v, (int, float)) and v == v else "—"


def _pct(v):
    if not isinstance(v, (int, float)) or v != v:
        return "—"
    return "%+.0f%%" % v


def _pct1(v):
    if not isinstance(v, (int, float)) or v != v:
        return "—"
    return "%+.1f%%" % v


# ─────────────────────────── 输出/推送 ───────────────────────────

def _emit(title, header, rows, png_name, note="", push=False, log=print,
          cell_colors=None, color_cols=None):
    os.makedirs(TABLE_DIR, exist_ok=True)
    png = os.path.join(TABLE_DIR, png_name)
    try:
        render_table(title, header, rows, png, note=note or None,
                     cell_colors=cell_colors)
    except Exception as e:  # noqa: BLE001
        png = ""
        log("PNG 渲染失败: %r" % e)
    pushed = False
    if push:
        try:
            from push import push_channel 
            cfg = push_channel.load_notify_cfg()
            if png:
                pushed = bool(push_channel.send_image(png, cfg))
            pushed = bool(push_channel.push(
                title, "\n".join(" | ".join(map(str, r)) for r in rows[:12]),
                cfg)) or pushed
        except Exception as e:  # noqa: BLE001
            log("推送失败: %r" % e)
    out = {"ok": True, "title": title, "header": header, "rows": rows,
           "png": png, "note": note, "pushed": pushed,
           "color_cols": color_cols or []}
    # 2026-11-07 用户口径：推送/持仓/巡诊/埋伏等所有股票表附一份 19 列统一视图。
    # 只**附加字段**（unified_header / unified_rows），不替换原表：
    # 原表 header/rows 与 color_cols 是按下标绑定的，直接改列会打断配色与 GUI。
    # 19 列之外的特有列由 extra_to_note 并进「备注」，信息不丢。
    try:
        from util import useful_cols as uc 
        hs = {str(h).strip() for h in header}
        if hs & {"代码", "股票名称", "名称"}:
            uh, ur = uc.from_table(header, rows, section=title, extra_to_note=True)
            out["unified_header"] = uh
            out["unified_rows"] = ur
    except Exception:  # noqa: BLE001
        pass
    return out


def _pct_color(val):
    """数值 → PNG 前景色（涨红/跌绿/None 默认）。"""
    if not isinstance(val, (int, float)) or val != val:
        return None
    return UP_RED if val > 0 else (DN_GREEN if val < 0 else None)


# ─────────────────────────── ① 选股复盘（每日汇总） ───────────────────────────

def cmd_pick(days=6, push=False):
    """近 N 日选股复盘：每日 T+1/T+3 胜率/均收益/超额 vs 上证 + 高PE/亏损占比。"""
    if not os.path.isfile(LEDGER):
        return {"ok": False, "error": "无推送台账 pick_ledger.jsonl"}
    recs = []
    with open(LEDGER, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                recs.append(json.loads(line))
            except ValueError:
                pass
    by_day = {}
    for r in recs:
        d = str(r.get("asof") or "")[:10]
        if d:
            by_day[d] = r.get("picks") or []      # 同日多条取最后一条
    days_list = sorted(by_day)[-days:]
    if not days_list:
        return {"ok": False, "error": "台账无选股记录"}

    bars = _Bars()
    from pick.pick_eval import max_high_window as _maxhi, reached_breakeven as _rb
    quotes = _tx_quotes(sorted({p.get("secid") for d in days_list
                                for p in by_day[d] if p.get("secid")}))
    # 2026-10-30 用户口径：
    #  · 短线：只统计「入选后 5 个交易日内最高点」与买入价的差值（× 股数，缺股数按 1 手=100 股）
    #  · 中线/长线：仍按原算法（T+1/T+3/至今 收盘口径）
    #  · 所有周期（含基金）：5 日内最高价从未高于买入价 → 判「选股失败」
    header = ["日期", "只数", "短5高胜%", "短5高均%", "短￥/手",
              "T+1胜%", "T+1均%", "T+1超额%", "T+3胜%", "T+3均%", "T+3超额%",
              "至今均%", "5日未保本%", "高PE/亏损%", "最差票",
              # 2026-12-12 用户口径：历史选股表要能看到**股票名称**与**周期**
              # （原表只有「最差票」一个名字，导出/截图后完全看不出选了什么）。
              "周期分布", "选股名称"]
    rows = []
    all_short, all_short_amt, all_fail = [], [], [0, 0]
    for d in days_list:
        picks = {p["secid"]: p for p in by_day[d] if p.get("secid")}
        t1, t3, to_now, hi_pe = [], [], [], 0
        shr, sam = [], []                   # 短线：5 日内最高点收益% / 差值金额
        n_fail = n_base = 0                 # 5 日未保本（=选股失败）计数
        worst = ("—", 0.0)
        for sid, p in picks.items():
            r1 = bars.ret_fwd(sid, d, 1)
            r3 = bars.ret_fwd(sid, d, 3)
            rn = bars.ret_fwd(sid, d, 999)
            if r1 is not None:
                t1.append(r1)
            if r3 is not None:
                t3.append(r3)
            if rn is not None:
                to_now.append(rn)
                if rn < worst[1]:
                    worst = (resolve_name(sid, fallback=p.get("name")), rn)
            # ── 5 日窗口：最高点（短线口径） + 保本判定（全周期判失败）──
            snaps = bars.snaps(sid)
            ds = [s.get("date") for s in snaps]
            idx = ds.index(d) if d in ds else -1
            entry = p.get("close") or (snaps[idx].get("close") if idx >= 0 else None)
            if idx >= 0 and entry:
                qty = int(p.get("qty") or p.get("quantity") or 100)
                if p.get("period") == "短线":
                    hs = _maxhi(snaps, idx, 5)
                    if hs:
                        hi = max(hs)
                        shr.append((hi / entry - 1) * 100)
                        sam.append((hi - entry) * qty)
                flag = _rb(snaps, idx, entry, 5)
                if flag is not None:
                    n_base += 1
                    if not flag:
                        n_fail += 1
            pe = (quotes.get(sid) or {}).get("pe")
            if pe is None or pe < 0 or pe > 50:
                hi_pe += 1
        i1 = bars.ret_fwd("sh000001", d, 1) or 0.0
        i3 = bars.ret_fwd("sh000001", d, 3) or 0.0

        def _avg(xs):
            return sum(xs) / len(xs) if xs else None

        def _win(xs):
            return (len([x for x in xs if x > 0]) / len(xs) * 100) if xs else None

        all_short += shr
        all_short_amt += sam
        all_fail[0] += n_fail
        all_fail[1] += n_base
        # 2026-12-12：补「周期分布」与「选股名称」两列
        # （原表只有「最差票」一个名字，导出/截图后看不出当日到底选了什么票）。
        per_cnt = {}
        for _p in picks.values():
            _k = period_label(_p.get("period"))
            per_cnt[_k] = per_cnt.get(_k, 0) + 1
        per_txt = "/".join("%s%d" % (k, v) for k, v in
                           sorted(per_cnt.items(), key=lambda kv: kv[0]))
        name_txt = "、".join("%s(%s)" % (resolve_name(p.get("secid"), fallback=p.get("name")),
                                       period_label(p.get("period")))
                             for p in picks.values())
        rows.append([
            d[5:], len(picks),
            _fmt(_win(shr), 0), _fmt(_avg(shr)),
            ("%+.0f" % _avg(sam)) if sam else "—",
            _fmt(_win(t1), 0), _fmt(_avg(t1)), _sub(_avg(t1), i1),
            _fmt(_win(t3), 0), _fmt(_avg(t3)), _sub(_avg(t3), i3),
            _fmt(_avg(to_now)),
            ("%.0f%%" % (n_fail / n_base * 100)) if n_base else "—",
            "%.0f%%" % (hi_pe / len(picks) * 100) if picks else "—",
            "%s %.1f%%" % worst if worst[1] < 0 else worst[0],
            per_txt, name_txt,
        ])
    all_t1 = [x for d in days_list for x in _day_list(bars, by_day[d], d, 1)]
    all_t3 = [x for d in days_list for x in _day_list(bars, by_day[d], d, 3)]
    # 合计行的「周期分布」= 跨日聚合（各周期入选总次数），「选股名称」留空（跨日重复多）。
    agg_per = {}
    for d in days_list:
        for p in by_day[d]:
            k = period_label(p.get("period"))
            agg_per[k] = agg_per.get(k, 0) + 1
    agg_per_txt = "/".join("%s%d" % (k, v) for k, v in sorted(agg_per.items()))
    rows.append(["合计%d日" % len(days_list), "",
                 _fmt(_win(all_short), 0), _fmt(_avg(all_short)),
                 ("%+.0f" % _avg(all_short_amt)) if all_short_amt else "—",
                 _fmt(_win(all_t1), 0), _fmt(_avg(all_t1)), "",
                 _fmt(_win(all_t3), 0), _fmt(_avg(all_t3)), "",
                 "", ("%.0f%%" % (all_fail[0] / all_fail[1] * 100)) if all_fail[1] else "—",
                 "", "", agg_per_txt, ""])
    note = ("口径（2026-10-30 改）：短线=入选后 5 个交易日内**最高价** vs 入选价的收益，"
            "「短￥/手」=(最高价−入选价)×股数（台账无股数按 1 手=100 股）；"
            "中线/长线仍为 T+n 收盘口径；「5日未保本%」=入选后 5 日内最高价从未超过入选价×1.001 的占比"
            "（所有周期含基金 → 即选股失败）；高PE/亏损=当前PE>50或<0。数据=kline_store+新浪兜底。")
    return _emit("选股复盘（近%d日 短线5日最高点 / 中长线收盘）" % len(days_list), header, rows,
                 "选股复盘_%s.png" % datetime.now().strftime("%Y%m%d_%H%M%S"),
                 note, push=push)


def _day_list(bars, picks, d, n):
    out = []
    for p in picks:
        r = bars.ret_fwd(p.get("secid"), d, n)
        if r is not None:
            out.append(r)
    return out


def _fmt(x, nd=1):
    return ("%%.%df" % nd) % x if x is not None else "—"


def _sub(a, b):
    return a - b if a is not None and b is not None else None


# ─────────────────────────── ② 信号票巡诊（近N日逐票明细） ───────────────────────────

def _ledger_days(days):
    """{asof: {secid: pick}}（同日多条取最后一条；picks 带 secid）。"""
    by_day = {}
    if os.path.isfile(LEDGER):
        with open(LEDGER, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                d = str(r.get("asof") or "")[:10]
                if d:
                    # 2026-11-06：把行级 recorded_at 的 HH:mm 带给每个 pick，
                    # 供信号巡诊「入选时分」列（PC 侧入选时刻 = 当日选股账本记录时刻）。
                    hhmm = str(r.get("recorded_at") or "")[11:16]
                    picks = {}
                    for p in (r.get("picks") or []):
                        if not p.get("secid"):
                            continue
                        q = dict(p)
                        q["_time"] = hhmm
                        picks[p["secid"]] = q
                    by_day[d] = picks
    return {d: by_day[d] for d in sorted(by_day)[-days:] if by_day[d]}


def cmd_signal(days=5, push=False, xlsx=False):
    """近 N 日信号票巡诊：逐票统一表基本面 + 主力成本 + 入选后 1~5日/至今涨跌（涨红跌绿）。"""
    sel = _ledger_days(days)
    if not sel:
        return {"ok": False, "error": "台账无近%d日选股记录" % days}
    bars = _Bars()
    # 同一票多日入选 → 保留最早入选日（巡诊看全程）
    first = {}
    for d in sorted(sel):
        for sid, p in sel[d].items():
            first.setdefault(sid, (d, p))
    fund = _fund_map(list(first))
    header = ["名称", "代码", "主力成本", "PE静", "PB", "营收%", "净利%", "ROE%",
              "PEG", "距60高", "周期", "入选日", "入选时分", "入选价",
              "1日低~高", "2日低~高", "3日低~高", "4日低~高", "5日低~高",
              "至今", "来源"]
    rows, colors = [], []
    # 2026-11-06：加「入选时分」列 → 上色列与 None 前缀整体右移一位
    color_cols = list(range(14, 20))            # 1日 ~ 至今：涨红跌绿
    # ⚠ 2026-09-19 用户明确：**巡诊不过滤 ST**（它是选股漏检的证据）。
    # 这里只统计 ST 数量用于提示，不做剔除。
    _st_drop = 0
    try:
        from tools import name_filter as _nf 
        _st_list = [k for k, v in first.items() if _nf.is_excluded((v[1] or {}).get("name"))]
        _st_drop = len(_st_list)
    except Exception:  # noqa: BLE001
        _st_drop = 0
    for sid, (d, p) in sorted(first.items(), key=lambda kv: kv[1][0], reverse=True):
        snaps = bars.snaps(sid)
        fu = fund.get(sid) or {}
        dd = _dd60(snaps)
        ser = dict(bars.series(sid))
        base = ser.get(d)                        # 入选日收盘价
        # 2026-09-19 用户需求：1~5日记录「当日最低~最高价区间」，末列保留至今涨跌
        rngs = [bars.range_fwd(sid, d, n) for n in (1, 2, 3, 4, 5)]
        rt_now = bars.ret_fwd(sid, d, 999)
        row = [resolve_name(sid, fallback=p.get("name")), sid[2:], _f2(_main_cost(snaps)),
               _f1(fu.get("pe_static")), _f2(fu.get("pb")),
               _pct(fu.get("ystz")), _pct(fu.get("sjltz")), _f1(fu.get("roe")),
               _f2(fu.get("peg")), _pct1(dd), period_label(p.get("period")),
               d[5:], str(p.get("_time") or "—"), _f2(base)]
        row += [("%s~%s" % (_f2(r[0]), _f2(r[1]))) if r else "·" for r in rngs]
        row.append(_pct1(rt_now))
        row.append(str(p.get("src") or "—"))
        rows.append(row)
        # 区间列按「最高价 vs 入选价」上色（涨红跌绿），至今列按涨跌上色
        _cc = []
        for r in rngs:
            if r and base:
                _cc.append(_pct_color((r[1] / base - 1) * 100))
            else:
                _cc.append(None)
        colors.append([None] * 14 + _cc + [_pct_color(rt_now), None])
    note = ("近%d日信号票 %d 只（同票取最早入选日，已剔除 ST/退市%s）。"
            "主力成本=移动筹码(前30%%大成交日量加权)；PE静/PB/换手=腾讯；"
            "营收/净利/ROE=东财最新报告期；1~5日=该交易日最低~最高价区间（非收盘价）；"
            "至今=最新收盘相对入选价；红=涨 绿=跌。"
            % (days, len(rows), (" %d 只" % _st_drop) if _st_drop else ""))
    _title = "信号票巡诊（近%d日 %d 只）" % (days, len(rows))
    if xlsx:
        try:
            from report import table_xlsx as _txl 
            _xp = os.path.join(TABLE_DIR,
                               "近五日巡诊_%s.xlsx" % datetime.now().strftime("%Y%m%d_%H%M%S"))
            _txl.write_xlsx(_xp, [{"title": _title, "header": header, "rows": rows}],
                            default_head=header, sheet_name="近五日巡诊")
            print("巡诊 XLSX 已生成:", _xp)
        except Exception as _e:  # noqa: BLE001
            log("巡诊 XLSX 生成失败: %r" % _e)
    return _emit(_title, header, rows,
                 "信号票巡诊_%s.png" % datetime.now().strftime("%Y%m%d_%H%M%S"),
                 note, push=push, cell_colors=colors, color_cols=color_cols)


# ─────────────────────────── ③ 实仓风险扫描 ───────────────────────────

def cmd_holdings(push=False):
    """实仓：统一表基本面8列 + 主力成本 + 距60高 + 浮盈 + 风险级（A2 杀估值口径）。"""
    if not os.path.isfile(HOLDINGS):
        return {"ok": False, "error": "无 data/holdings.json"}
    with open(HOLDINGS, encoding="utf-8") as f:
        hs = json.load(f)
    _LP = {}
    try:
        with open(os.path.join(HERE, "..", "data", "selection_records", "engine_live", "pick_ledger.jsonl"), encoding="utf-8") as _lf:
            for _line in _lf:
                _line = _line.strip()
                if not _line: continue
                try: _r = json.loads(_line)
                except Exception: continue
                _pc = str(_r.get("code") or _r.get("secid") or "")
                _pc = _pc.split(".")[-1].replace("sh","").replace("sz","")
                _pr = _r.get("period")
                if _pc and _pr: _LP[_pc] = _pr
    except Exception: pass
    bars = _Bars()
    codes = [_tx_code(h.get("secid") or h.get("code")) for h in hs]
    quotes = _tx_quotes(codes)
    fund = _fund_map(codes)
    header = ["持仓", "代码", "周期", "主力成本", "套牢盘", "底线", "PE静", "PB", "营收%", "净利%", "ROE%",
              "PEG", "距60高", "现价", "持仓成本", "浮盈%", "风险级", "提示"]
    rows, colors, n_hi = [], [], 0
    unwind_lines = []   # 2026-10-10：被套持仓解套方案
    # 2026-11-11：T+0 新仓 / 浅亏不产出「解套·摊薄」文案（用户「刚买入就说怎么解套」）
    try:
        from screen import hold_age as HA 
    except ImportError:
        HA = None
    excluded_unwind = []
    for h, c in zip(hs, codes):
        snaps = bars.snaps(c)
        q = quotes.get(c) or {}
        fu = fund.get(c) or {}
        avg = h.get("avg") or 0
        pnl = (q.get("price") / avg - 1) * 100 if q.get("price") and avg else None
        lvl, why = _risk_level(fu.get("pe_static") or q.get("pe"))
        if lvl == "高风险":
            n_hi += 1
            why += " · A2杀估值窗口(T+10~60)优先处理"
        _per = period_label(h.get("period") or h.get("period_type") or _LP.get(c[2:]))
        if HA is not None:
            _ok, _gw, _age = HA.unwind_eligible(h, pnl)
            why += (" ｜ 🆕 " + _gw) if not _ok else (
                " ｜ 持有%d日" % _age if _age is not None else "")
        rows.append([h.get("name", ""), c[2:], _per, _f2(_main_cost(snaps)),
                     _f2(_trapped_cost(snaps)), _floor_str(snaps),
                     _f1(fu.get("pe_static")), _f2(fu.get("pb")),
                     _pct(fu.get("ystz")), _pct(fu.get("sjltz")), _f1(fu.get("roe")),
                     _f2(fu.get("peg")), _pct1(_dd60(snaps)),
                     _f2(q.get("price")), _f2(avg), _pct1(pnl), lvl, why])
        colors.append([None] * 15 + [_pct_color(pnl), None, None])
        # 2026-10-10：被套持仓解套分析（跌不动了才设计）
        # 2026-11-11：先过持仓年龄闸门 —— 今天刚买的票一律不进解套方案
        if pnl is not None and pnl < 0 and snaps:
            if HA is not None:
                _ok, _gw, _age = HA.unwind_eligible(h, pnl)
                if not _ok:
                    excluded_unwind.append((h.get("name", ""), _gw))
                    continue
            try:
                from unwind.unwind import unwind as uw 
                uv = uw.analyze_snaps(snaps, q.get("price"), avg,
                                      int(h.get("qty") or 0),
                                      vol=(snaps[-1].get("volume") if snaps else None))
                if uv:
                    unwind_lines.append("🔓 解套[%s] %s: %s" % (
                        uv["state"], h.get("name", ""), uv["summary"]))
            except Exception as e:
                print("解套分析失败 %s: %s" % (c, e))
    note = ("实仓 %d 只，高风险 %d 只。风险级：亏损/PE静>50=高，30~50=中，其余低；"
            "主力成本=移动筹码；套牢盘=高位成交密集被套均价；底线=阶梯式被守护支撑(守/破)；"
            "PE静/PB=腾讯，业绩=东财最新报告期。"
            % (len(hs), n_hi))
    if unwind_lines:
        note += "\n\n解套方案（跌不动了才设计，禁止下跌中补仓）:\n" + "\n".join(unwind_lines)
    if excluded_unwind:
        note += "\n\n🆕 新仓/浅亏不出解套建议（%d 只，闸门 UNWIND_MIN_HOLD_DAYS / "
        note += "UNWIND_LOSS_GATE）: " + "；".join(
            "%s %s" % (n, w) for n, w in excluded_unwind[:8])
    return _emit("实仓风险扫描（A2 杀估值口径）", header, rows,
                 "实仓风险扫描_%s.png" % datetime.now().strftime("%Y%m%d_%H%M%S"),
                 note, push=push, cell_colors=colors, color_cols=[15])


# ─────────────────────────── ④ 加息影响表 ───────────────────────────

_FED_TIMELINE = [
    ["黄金/贵金属", "中性", "利空", "利空最深(实际利率升)", "末加确认后转最强"],
    ["铜/铝/稀有金属", "中性偏空", "利空", "利空(美元走强)", "看国内需求对冲"],
    ["煤炭", "中性", "抗跌", "C2实证领涨", "跟煤价，与美联储关系弱"],
    ["银行/红利/公用", "微利好", "抗跌", "抗跌(C2绝对收益正)", "稳，回撤最小"],
    ["高PE成长(半导体/军工/创新药)", "波动大无方向", "利空", "利空最深(C1创业板-55%)", "修复1.8~2.3年"],
    ["出口链(纺服/家电/航运)", "中性", "微利好", "微利好(人民币贬)", "后期看海外需求"],
    ["北向重仓白马/港股", "偏空", "利空", "利空(外资回流)", "末加后修复较快"],
]

_FED_CONCL = [
    ["第一周", "利空已被抢跑定价(C1/C2实证T+5全指数±1.1%内) → 不操作"],
    ["T+10~60", "真正杀估值期，杀序：高PE成长 > 金铜 > 白马 > 煤炭银行"],
    ["关键变量", "国内货币方向：宽松(本轮C2型)=只有成长跌，红利煤炭领涨"],
    ["一年内", "低点在末加前1~3月；先买黄金/铜，成长等国内政策反转"],
    ["本轮定位", "C3(2026-09-17首加)对标C2：沪强成长弱"],
]


def cmd_fedhike(push=False):
    """美联储加息对A股影响表：核心结论 + 时间轴板块矩阵 + 实仓动态扫描。"""
    header = ["项目", "第一周(T+5)", "一个月(T+20)", "前半年(T+60~120)", "一年内"]
    rows = [["【核心结论】", "", "", "", ""]]
    for k, v in _FED_CONCL:
        rows.append([k, v, "", "", ""])
    rows.append(["【时间轴板块矩阵】", "", "", "", ""])
    for r in _FED_TIMELINE:
        rows.append(r)
    if os.path.isfile(HOLDINGS):
        with open(HOLDINGS, encoding="utf-8") as f:
            hs = json.load(f)
        codes = [_tx_code(h.get("secid") or h.get("code")) for h in hs]
        quotes = _tx_quotes(codes)
        fund = _fund_map(codes)
        rows.append(["【实仓扫描】持仓", "PE静", "PB", "风险级", "提示"])
        for h, c in zip(hs, codes):
            q = quotes.get(c) or {}
            fu = fund.get(c) or {}
            lvl, why = _risk_level(fu.get("pe_static") or q.get("pe"))
            if lvl == "低风险":
                why = "抗跌列，持有逻辑不受本次加息直接冲击"
            elif lvl == "高风险":
                why = "利空最重列，T+10起杀估值窗口优先处理"
            rows.append([h.get("name", ""), _f1(fu.get("pe_static")),
                         _f2(fu.get("pb")), lvl, why])
    note = "C1=2004-06 / C2=2022-03 实证；C3=2026-09-17 首加。实仓 PE静/PB 为腾讯实时值。"
    return _emit("美联储加息对A股影响（复盘工具台）", header, rows,
                 "美联储加息对A股影响_%s.png" % datetime.now().strftime("%Y%m%d_%H%M%S"),
                 note, push=push)


# ─────────────────────────── ⑤ 埋伏扫描 ───────────────────────────

def cmd_ambush(universe="etf", push=False):
    """读 etf_dip pipeline 的埋伏 stage 输出（热门板块/ETF/周期股）；命中票补全技术列+基本面列。
    2026-10-11：独立埋伏 usecase 已删除，埋伏扫描并入 etf_dip 的 n_sector_ambush / n_etf_ambush / n_cyclical_ambush。"""
    uc = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")
    aq = os.path.join(ROOT, "AutoQuant")
    for p in (uc, aq, HERE):
        if p not in sys.path:
            sys.path.insert(0, p)
    stage = {"etf": "n_etf_ambush", "cyclical": "n_cyclical_ambush"}.get(universe, "n_sector_ambush")
    try:
        import usecase_pipeline as up
        from bt.regime.full_cycle_backtest import load_cache
        r = up.UseCaseRunner("etf_dip", cache=load_cache())
        r.run()
        sig = r.ctx.stage_outputs.get(stage) or {}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "埋伏引擎执行失败: %r" % e}
    rows_in = sig.get("rows") or []
    bars = _Bars()
    fund = _fund_map([_tx_code(r2.get("code")) for r2 in rows_in if r2.get("code")])
    header = ["名称", "代码", "主题/板块", "信号日", "连阳", "KDJ", "BOLL", "均线",
              "换手", "量比", "VOL", "距60高", "OBV", "洗盘", "评分", "收盘",
              "PE静", "PB"]
    rows = []
    for r2 in rows_in:
        c = _tx_code(r2.get("code"))
        snaps = bars.snaps(c)
        fu = fund.get(c) or {}
        vr = fu.get("vr") or r2.get("vr")
        rows.append([
            r2.get("name", ""), c[2:], r2.get("sector", ""), r2.get("date", ""),
            r2.get("bull", ""), _kdj_str(snaps), _boll_str(snaps), _ma_str(snaps),
            (_f1(fu.get("turn")) + "%") if fu.get("turn") is not None else "—",
            _f1(vr), _vol_str(snaps, None, vr), _pct1(_dd60(snaps)),
            "↑" if r2.get("obvUp") else "↓",
            "✓" if r2.get("wash") else "—", _fmt(r2.get("score")),
            _f2(r2.get("close")), _f1(fu.get("pe_static")), _f2(fu.get("pb")),
        ])
    hot = "、".join(sig.get("hotSectors") or []) or "—"
    note = ("候选{u}只/扫描{s}只/命中{n}只 | 热门主题：{h} | "
            "规则：2~3连阳+多头排列+梯量(1.2~3倍)+OBV上行+洗盘不破MA20+距60高-25%~-1%"
            " | KDJ/BOLL/均线/VOL=日K现算；换手/量比/PE静/PB=腾讯实时"
            ).format(u=sig.get("universe", len(rows)), s=sig.get("scanned", 0),
                     n=len(rows), h=hot)
    title = "埋伏扫描·%s（%s）" % ("ETF全景" if universe == "etf" else "热门板块",
                                 str(sig.get("as_of") or ""))
    return _emit(title, header, rows,
                 "埋伏扫描_%s_%s.png" % (universe, datetime.now().strftime("%Y%m%d_%H%M%S")),
                 note, push=push)


# ─────────────────────────── main ───────────────────────────

def _archive_review(cmd, res):
    """把本次复盘（任一子命令）追加到 docs/复盘记录.md，按时间倒序，便于回看历史复盘。

    与 macro_oil_gold_review.py 的 archive() 同款格式（'## 标题' + '---' 分隔 + 倒序 + 上限40），
    两处写入互不冲突、可共存于同一文件。失败仅留痕，不影响主流程。
    """
    try:
        import datetime as dt
        ts = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
        skip = {"ok", "elapsed_s", "table", "rows", "data", "img", "png", "csv",
                "xlsx", "json", "html", "fig", "plots", "pairs"}
        kv = []
        for k, v in res.items():
            if k in skip or isinstance(v, bool):
                continue
            if isinstance(v, (int, float, str)):
                s = str(v)
                if len(s) > 60:
                    continue
                kv.append("%s=%s" % (k, s))
            elif isinstance(v, list) and len(v) <= 8:
                kv.append("%s[%d]" % (k, len(v)))
            elif isinstance(v, dict) and len(v) <= 8:
                kv.append("%s{%d}" % (k, len(v)))
        summary = "  ".join(kv) if kv else ("OK" if res.get("ok") else "FAIL")
        head = "## %s ｜ %s" % (ts, cmd)
        body = "\n\n> 复盘归档：%s\n" % summary
        ARCHIVE = os.path.join(ROOT, "docs", "复盘记录.md")
        header = "# 复盘记录（按时间倒序，最新在最前）\n"
        old = ""
        if os.path.exists(ARCHIVE):
            try:
                old = open(ARCHIVE, encoding="utf-8").read()
            except Exception:
                old = ""
        if old.startswith(header):
            old = old[len(header):]
        parts = [p for p in old.split("\n---\n") if p.strip()]
        parts = [head + body] + parts
        parts = parts[:40]
        os.makedirs(os.path.dirname(ARCHIVE), exist_ok=True)
        with open(ARCHIVE, "w", encoding="utf-8") as f:
            f.write(header + "\n---\n".join(parts))
    except Exception as e:  # noqa: BLE001
        print("复盘归档失败(不影响主流程): %s" % e)


def main():
    ap = argparse.ArgumentParser(description="复盘工具台（GUI/CLI 共用）")
    ap.add_argument("cmd", choices=["pick", "signal", "holdings", "fedhike", "ambush"])
    ap.add_argument("--days", type=int, default=None,
                    help="pick=6 signal=5")
    ap.add_argument("--universe", default="etf", choices=["etf", "hot_sector"])
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--xlsx", action="store_true", help="巡诊额外导出独立 sheet 的 XLSX")
    ap.add_argument("--no-json", action="store_true", help="人类可读输出")
    ap.add_argument("--no-archive", action="store_true",
                    help="不写入 docs/复盘记录.md（默认每次复盘都归档）")
    a = ap.parse_args()
    if a.days is None:
        a.days = 5 if a.cmd == "signal" else 6
    t0 = time.time()
    if a.cmd == "pick":
        res = cmd_pick(days=a.days, push=a.push)
    elif a.cmd == "signal":
        res = cmd_signal(days=a.days, push=a.push, xlsx=a.xlsx)
    elif a.cmd == "holdings":
        res = cmd_holdings(push=a.push)
    elif a.cmd == "fedhike":
        res = cmd_fedhike(push=a.push)
    else:
        res = cmd_ambush(universe=a.universe, push=a.push)
    res["elapsed_s"] = round(time.time() - t0, 1)
    _sh = _streak_note(res)
    if _sh:
        res["streak_hint"] = _sh
        res["note"] = ("%s ｜ %s" % (res.get("note") or "", _sh)).strip(" ｜")
    if not a.no_archive:
        _archive_review(a.cmd, res)
    if a.no_json or not res.get("ok", True):
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        print("__JSON__" + json.dumps(res, ensure_ascii=False))
    return 0 if res.get("ok") else 1


def _streak_note(res):
    """§37 A 软标注：扫描复盘结果里的股票代码，汇总连板提示（只展示、不改动表格数据）。

    输出 `streak_hint` 给 APK 复盘页读取，同时追加到 `note` 供 PC 复盘页直接显示。
    池外票/取数失败返回空串，绝不阻断复盘。
    """
    try:
        import re
        from first_limit.limit_streak_hint import hints_for
        txt = json.dumps(res, ensure_ascii=False)
        codes = set(re.findall(r"(?<![0-9])(?:sh|sz|bj)?[0-9]{6}(?![0-9])", txt))
        hm = hints_for(sorted(codes))
        if not hm:
            return ""
        return "连板提示(§37)：" + "、".join(
            "%s %s" % (c, h) for c, h in sorted(hm.items())[:12])
    except Exception:  # noqa: BLE001
        return ""


if __name__ == "__main__":
    sys.exit(main())
