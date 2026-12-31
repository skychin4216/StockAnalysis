# -*- coding: utf-8 -*-
"""做T / 解套 参数列计算（PC/exe 侧，2026-10-14）。

与 APK 端对齐（单一事实源，口径必须一致）：
  - 低吸/高抛 **区间**：**只认** `smalltools/_t_range.predict_range`（2026-10-29 起，
    不再本地自算「日均价 ± 振幅半幅」）。优先读 PC 落盘计划 data/t_plans/，
    否则本地直调 predict_range；APK 的 `UnwindWorkbenchFragment.localTRange` /
    抄底页已逐字镜像同一公式。
    口径：近20日振幅**中位数** + up_share=(high-open)/(high-low) 非对称分配 →
    [pred_low, pred_high] → 低吸档=下半部、高抛档=上半部（预测中枢分界）。
  - 参数补全：对应 APK `TradeTechExtras`（MACD/RSI6/WR10/BOLL下轨/风控、
    MA20/MA60/周线MACD/筹码峰/量比/成交额）。

数据源：持仓 data/holdings.json；K线 data/kline_store.json（_kline_store）；
        做T计划 data/t_plans/<date>.json（PC _t_range 产出，优先于本地推算）。

用法：
  python smalltools/trade/trade_params.py            # 自检：打印每只持仓的做T/解套行
"""
import json
import math
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
if os.path.isdir(TOOLS):
    sys.path.insert(0, TOOLS)

ROOT = os.path.normpath(os.path.join(HERE, ".."))
# 2026-12-12：冻结包里 HERE/ROOT 指向 _internal，不存在；且**不能**把仓库 smalltools
# 加进 sys.path（PYZ 已含全部模块，混载会导致 exe Qt5Core 0xc0000409）。
if not getattr(sys, 'frozen', False):
    for _p in (HERE, ROOT):
        if _p not in sys.path:
            sys.path.insert(0, _p)
from util import bootstrap as _bootstrap # noqa: E402
_bootstrap.ensure_path()  # 2026-12-02：QMT 子目录迁入 qmt/ 后仍需裸名可解析
# 2026-12-12：冻结 exe 的 __file__ 在 _internal 下，ROOT 会错指 _internal，
# 导致 data/holdings.json 读不到（exe 持仓页 0 行）。用 bootstrap 的真实仓库根覆盖。
ROOT = _bootstrap.repo_root()
HOLDINGS = os.path.join(ROOT, "data", "holdings.json")
TPLAN_DIR = os.path.join(ROOT, "data", "t_plans")


# ───────────────────────── 数据读取 ─────────────────────────
def load_holdings():
    """读取实仓（含 account 分组字段）。"""
    try:
        with open(HOLDINGS, encoding="utf-8") as f:
            return json.load(f) or []
    except Exception:
        return []


def load_store():
    try:
        from kline.kline_store import load_store  # type: ignore
        return load_store()
    except Exception:
        try:
            with open(os.path.join(ROOT, "data", "kline_store.json"), encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}


# 2026-12-12：合并持仓页/做T页只需要「持仓那几只票 + 指数」，
# 原本走 load_store() 要解析 400MB JSON（8.6s + 峰值 +1.5GB）。
# 改为按票分片读取（data/kline_shards/<code>.pkl）→ 毫秒级 + 几 MB。
INDEX_CODES = ("sh000001", "sz399001", "sz399006", "sh000688", "sh000300", "sh000905")
SHARD_BARS = 350      # 覆盖 250 日线 + 60 周线 + 120 筹码窗


def needed_codes(holdings=None) -> list:
    """本表需要的票码（持仓 + QMT 实盘 + 指数）。"""
    out = []
    try:
        hs = holdings if holdings is not None else load_holdings()
    except Exception:
        hs = []
    for h in hs or []:
        c = str(h.get("code") or "").strip()
        if c and c not in out:
            out.append(c)
    try:
        from qmt.qmt_live import load as _qmt_load
        for p in _qmt_load() or []:
            c = str(p.get("code") or "")[-6:]
            if c and c not in out:
                out.append(c)
    except Exception:
        pass
    return out


def load_store_slim(codes=None, bars: int = SHARD_BARS) -> dict:
    """按票读取（分片优先）——只需持仓那几只票 + 指数。

    ⚠ 2026-12-12：原来这里是 `except Exception: return load_store()`，
    即**任何异常都会退化成解析 413MB 全库**（26~39s + 峰值 +1.5~2GB）。
    实测 exe 启动 7 秒后自动加载账户概览 → 分片目录缺失 → import/读文件异常
    → 走这条兜底 → 事件循环阻塞 26~59 秒、工作集 1.1GB。
    现在：**失败就返回空/部分**，绝不静默拖全库进内存；
    真需要全库的调用方请显式调 `load_store()`。
    """
    want = list(codes or []) + [c for c in INDEX_CODES if c not in (codes or [])]
    out = {}
    try:
        from kline.kline_store import load_store_for  # type: ignore
        out = load_store_for(want, bars=bars) or {}
    except Exception as _e:
        try:
            print("[trade] 按票分片读取失败(不回落全量，避免 400MB 全库): %s" % _e)
        except Exception:
            pass
        out = {}
    # 2026-12-23：主库分片未覆盖的持仓（如 002172/603319）回落短线库（备选池补拉写入，
    # 只读该小 JSON，不解析 400MB 全库）→ 持仓/做T/波段/解套也能出振幅/低吸高抛。
    _by6 = {str(k)[-6:]: k for k in out}
    try:
        _sp = os.path.join(ROOT, "data", "kline_store_short.json")
        if os.path.isfile(_sp):
            with open(_sp, encoding="utf-8") as f:
                _short = json.load(f) or {}
            if isinstance(_short, dict):
                for c in (codes or []):
                    c6 = str(c)[-6:]
                    if c6 in _by6:
                        continue
                    k = next((kk for kk in _short
                              if str(kk)[-6:] == c6), None)
                    if k and (_short[k] or {}).get("snaps"):
                        out[c] = _short[k]
    except Exception:  # noqa: BLE001
        pass
    return out


def full_code(code):
    """裸代码 → sh/sz/bj 前缀（与 APK toPrefixedCode 同口径）。"""
    c = str(code).strip()
    if c[:2].lower() in ("sh", "sz", "bj"):
        return c
    if c.startswith("6"):
        return "sh" + c
    if c.startswith(("0", "3")):
        return "sz" + c
    if c.startswith(("4", "8", "9")):
        return "bj" + c
    return "sh" + c


def _bars_of(v):
    """store 的值是 {name, industry, snaps, src}，取其中的 snaps 列表。"""
    if isinstance(v, dict):
        return v.get("snaps") or []
    return v or []


def snaps_of(store, code, limit=250):
    """取某票日线（升序），字段 date/open/high/low/close/volume。"""
    for key in (code, full_code(code)):
        v = store.get(key)
        bars = _bars_of(v)
        if bars:
            return list(bars)[-limit:]
    # 兜底：遍历匹配末6位
    tail = str(code)[-6:]
    for k, v in store.items():
        if str(k)[-6:] == tail:
            bars = _bars_of(v)
            if bars:
                return list(bars)[-limit:]
    return []


def _f(d, *keys, default=0.0):
    for k in keys:
        if isinstance(d, dict) and d.get(k) is not None:
            try:
                return float(d[k])
            except Exception:
                pass
    return default


# ───────────────────────── 低吸/高抛 区间 ─────────────────────────
def predict_avg_price(store, code, lookback=10):
    """预测本交易日「日线均价」（VWAP 口径）。

    用户口径（2026-10-14）：低吸=预测日均价**下方**，高抛=预测日均价**上方**，
    中枢是**日均价**，不是昨收、也不是主力成本。
    日线均价 ≈ (最高+最低+收盘)/3 的近期均值，再用最近一日实际典型价锚定。
    """
    snaps = snaps_of(store, code, lookback + 2)
    if not snaps:
        return None
    tp = []
    for s in snaps:
        h = _f(s, "high"); l = _f(s, "low"); c = _f(s, "close")
        if h > 0 and l > 0 and c > 0:
            tp.append((h + l + c) / 3.0)
    if not tp:
        return None
    pred = sum(tp[-lookback:]) / len(tp[-lookback:])          # 近期典型价均值
    last = tp[-1]                                            # 最近一日实际典型价
    # 以最近一日为主锚(0.7)、近期均值为辅(0.3)，避免滞后
    return 0.7 * last + 0.3 * pred


def _center_of_range(lo, hi, base=None, shift=0.0, amp=0.0):
    """预测中枢：按 _t_range.predict_range 的 base*(1+shift*amp/100) 反算。

    保证「低吸档在均价下方、高抛档在上方」；参数缺失时退回区间中点。
    """
    c = 0.0
    try:
        b = float(base or 0)
        if b > 0:
            c = b * (1 + float(shift or 0.0) * float(amp or 0.0) / 100.0)
    except (TypeError, ValueError):
        c = 0.0
    if c <= 0:
        c = (lo + hi) / 2.0
    return min(max(c, lo), hi)


def t_range(store, code, lookback=20):
    """返回 dict(low=(lo,mid), high=(mid,hi), amp=%) —— 低吸档/高抛档各是一段范围。

    2026-10-29：**统一口径** —— 低吸/高抛只认 `_t_range.predict_range`
    （与做T操作表、解套分析同一个事实源），不再本地自算「均价 ± 振幅半幅」：
      ① 优先用 PC 落盘的做T计划 data/t_plans/*.json（本身就是 predict_range 产出）；
      ② 无计划则本地直接调 predict_range 现算（同口径，不重写算法）；
      ③ 仅在 predict_range 不可用（K线不足/导入失败）时按老口径兜底。
    """
    plan = _tplan_for(code)
    if plan:
        lo = float(plan.get("pred_low") or plan.get("low") or plan.get("buy"))
        hi = float(plan.get("pred_high") or plan.get("high") or plan.get("sell"))
        amp = plan.get("amp_pct")
        if amp is None:
            _sn = snaps_of(store, code, 2)
            _cur = _f(_sn[-1], "close") if _sn else 0.0
            amp = ((hi - lo) / _cur * 100) if _cur > 0 else 0.0
        mid = _center_of_range(lo, hi, plan.get("base"), plan.get("market_shift"), amp)
        return {"low": (lo, mid), "high": (mid, hi), "amp": float(amp or 0.0), "src": "PC计划"}

    snaps = snaps_of(store, code, lookback + 2)
    if len(snaps) < 5:
        return None
    # ② 本地直接调 _t_range.predict_range（与 PC 计划同一算法）
    try:
        from t.t_range import predict_range
        pr = predict_range(snaps, lookback)
    except Exception:
        pr = None
    if pr and pr.get("pred_low") and pr.get("pred_high"):
        lo2, hi2 = float(pr["pred_low"]), float(pr["pred_high"])
        if hi2 > lo2:
            amp2 = float(pr.get("amp_pct") or 0.0)
            mid2 = _center_of_range(lo2, hi2, pr.get("base"), pr.get("market_shift"), amp2)
            return {"low": (lo2, mid2), "high": (mid2, hi2), "amp": amp2,
                    "src": "本地推算(_t_range)"}
    # ── ③ 兜底：predict_range 不可用（K线不足/导入失败）时按老口径 ──
    amps, ups = [], []
    for i in range(1, len(snaps)):
        prev = _f(snaps[i - 1], "close")
        h = _f(snaps[i], "high"); l = _f(snaps[i], "low"); o = _f(snaps[i], "open")
        if prev <= 0 or h <= 0 or l <= 0:
            continue
        amps.append((h - l) / prev * 100)
        if h > l:
            ups.append((h - o) / (h - l))
    if not amps:
        return None
    amps.sort()
    amp = amps[len(amps) // 2]
    up = min(max(sum(ups) / len(ups), 0.15), 0.85) if ups else 0.5
    # 2026-10-14：中枢改为**预测日线均价**（低吸在其下方、高抛在其上方）
    center = predict_avg_price(store, code)
    if center is None or center <= 0:
        center = _f(snaps[-1], "close")
    if center <= 0:
        return None
    # 大盘支撑位偏向：贴近强支撑→重心上移（有大盘托）；破位→重心下移（谨慎）
    try:
        from market import market_support as _ms 
        mb = _ms.market_bias(store)
        center = _ms.apply_bias_to_center(center, mb.get("bias", 0.0), amp)
        mkt_note = "大盘%.0f 支撑%.0f(%s) 距%.1f%% 偏向%+.2f" % (
            mb.get("cur", 0), mb.get("nearest_support") or 0,
            mb.get("support_type", ""), mb.get("dist_pct") or 0, mb.get("bias", 0.0))
    except Exception:
        mkt_note = ""
    # 以日均价为中枢、按振幅与上行占比非对称展开
    p_low = center * (1 - amp * (1 - up) / 100)
    p_high = center * (1 + amp * up / 100)
    # 约束在近20日实际高低点附近（±5%）
    w = snaps[-lookback:]
    hs = [_f(x, "high") for x in w if _f(x, "high") > 0]
    ls = [_f(x, "low") for x in w if _f(x, "low") > 0]
    if hs and ls:
        floor, ceil_ = min(ls) * 0.95, max(hs) * 1.05
        p_low = min(max(p_low, floor), ceil_)
        p_high = min(max(p_high, floor), ceil_)
        if p_high <= p_low:
            p_low, p_high = center * 0.98, center * 1.02
    mid = (p_low + p_high) / 2
    return {"low": (p_low, mid), "high": (mid, p_high), "amp": amp, "src": "本地推算",
            "market": mkt_note}


def _tplan_for(code):
    """读最近一份 data/t_plans/*.json 里该票的计划 dict（含 pred_low/pred_high/base）。

    2026-10-29 修：落盘格式是 {"date":..., "plans": {code: plan}}，
    旧实现直接遍历顶层 j.items() 永远匹配不到代码 → PC 计划分支形同废弃，
    做T页一直退回本地自算口径（这正是区间口径分裂的根源之一）。
    """
    try:
        if not os.path.isdir(TPLAN_DIR):
            return None
        days = sorted(d for d in os.listdir(TPLAN_DIR) if d.endswith(".json"))
        tail = str(code)[-6:]
        for d in reversed(days[-7:]):
            try:
                with open(os.path.join(TPLAN_DIR, d), encoding="utf-8") as f:
                    j = json.load(f)
            except Exception:
                continue
            if not isinstance(j, dict):
                continue
            plans = j.get("plans")
            if not isinstance(plans, dict):
                plans = j
            for k, v in plans.items():
                if str(k)[-6:] != tail or not isinstance(v, dict):
                    continue
                lo = v.get("pred_low") or v.get("low") or v.get("buy")
                hi = v.get("pred_high") or v.get("high") or v.get("sell")
                if lo and hi and float(hi) > float(lo):
                    return v
    except Exception:
        pass
    return None


# ───────────────────────── 参数补全（对齐 APK TradeTechExtras）─────────────────────────
def _ema(vals, k):
    if len(vals) < k:
        return float("nan")
    a = 2.0 / (k + 1)
    e = sum(vals[:k]) / k
    for v in vals[k:]:
        e = a * v + (1 - a) * e
    return e


def macd_text(closes):
    if len(closes) < 27:
        return "—（数据不足）"
    a12, a26 = 2.0 / 13.0, 2.0 / 27.0
    x12 = sum(closes[:12]) / 12
    x26 = sum(closes[:26]) / 26
    difs = []
    for c in closes[26:]:
        x12 = a12 * c + (1 - a12) * x12
        x26 = a26 * c + (1 - a26) * x26
        difs.append(x12 - x26)
    if not difs:
        return "—"
    a9 = 2.0 / 10.0
    dea = difs[0]
    for d in difs[1:]:
        dea = a9 * d + (1 - a9) * dea
    dif = difs[-1]
    if dif > dea and dif > 0:
        return "零轴上金叉"
    if dif > dea:
        return "金叉(零轴下)"
    if dif < dea and dif < 0:
        return "零轴下死叉"
    return "死叉"


def weekly_macd(snaps):
    """日K聚合到周（每周最后一根收盘）后算 MACD 文本。"""
    if len(snaps) < 30:
        return "—（周线不足）"
    by_week = {}
    for s in snaps:
        d = s.get("date") or ""
        by_week[d[:10]] = _f(s, "close")   # 用日期本身做键，按周聚合见下
    # 按 7 天分桶近似周（与 APK weekKey 同思路）
    buckets = {}
    for s in snaps:
        d = str(s.get("date") or "")
        try:
            y, m, dd = int(d[0:4]), int(d[5:7]), int(d[8:10])
            k = (y * 372 + m * 31 + dd) // 7
        except Exception:
            k = d
        buckets[k] = _f(s, "close")
    closes = list(buckets.values())
    if len(closes) < 27:
        return "—（周线不足）"
    t = macd_text(closes)
    return ("周线" + t) if t and not t.startswith("—") else "—（周线不足）"


def tech_extras(store, code):
    """对齐 APK TradeTechExtras.compute：返回 dict。"""
    snaps = snaps_of(store, code, 250)
    if not snaps:
        return {}
    closes = [_f(s, "close") for s in snaps]
    highs = [_f(s, "high") for s in snaps]
    lows = [_f(s, "low") for s in snaps]
    vols = [_f(s, "volume") for s in snaps]
    n = len(closes)

    def ma(k):
        return sum(closes[-k:]) / k if n >= k else float("nan")

    m20, m60 = ma(20), ma(60)
    boll_low = float("nan")
    if n >= 20 and not math.isnan(m20):
        sd = math.sqrt(sum((c - m20) ** 2 for c in closes[-20:]) / 20)
        boll_low = m20 - 2 * sd

    rsi = float("nan")
    if n >= 7:
        up = dn = 0.0
        for i in range(n - 6, n):
            d = closes[i] - closes[i - 1]
            if d > 0:
                up += d
            else:
                dn -= d
        rsi = (up / (up + dn) * 100) if (up + dn) > 0 else 50.0

    wr = float("nan")
    if n >= 10:
        hh, ll = max(highs[-10:]), min(lows[-10:])
        if hh > ll:
            wr = (hh - closes[-1]) / (hh - ll) * 100

    vr = float("nan")
    if n >= 6:
        base = sum(vols[-6:-1]) / 5
        if base > 0:
            vr = vols[-1] / base

    w = snaps[-120:]
    sv = sum(_f(s, "volume") for s in w)
    chip = float("nan")
    if sv > 0:
        chip = sum(_f(s, "close") * _f(s, "volume") for s in w) / sv

    amt = vols[-1] * closes[-1] * 100.0 if n else float("nan")  # volume 按手 → ×100

    return {
        "ma20": m20, "ma60": m60, "boll_low": boll_low,
        "macd": macd_text(closes), "rsi6": rsi, "wr10": wr,
        "vol_ratio": vr, "chip": chip, "weekly": weekly_macd(snaps),
        "amount": amt,
    }


def fmt(v, nd=2, dash="—"):
    try:
        if v is None or (isinstance(v, float) and (math.isnan(v) or math.isinf(v))):
            return dash
        return ("%.*f" % (nd, v))
    except Exception:
        return dash


def params_text(store, code, is_tt, turnover=None):
    """组装「参数」列文本（对齐 APK TradeTechExtras.formatFor）。"""
    e = tech_extras(store, code)
    if not e:
        return "—"
    if is_tt:
        # 用拼接而非 % 格式化：文案里的「30%」含字面 %，会破坏格式化
        return ("MACD=" + str(e["macd"])
                + " RSI6=" + fmt(e["rsi6"], 1)
                + " WR10=" + fmt(e["wr10"], 1)
                + " BOLL下=" + fmt(e["boll_low"])
                + " 量比=" + fmt(e["vol_ratio"])
                + " 风控:仓位≤30%/跌破买回点止损/震荡市不过夜")
    amt = e["amount"]
    amt_s = "—"
    if amt and not math.isnan(amt) and amt > 0:
        amt_s = "%.2f亿" % (amt / 1e8) if amt >= 1e8 else ("%.0f万" % (amt / 1e4) if amt >= 1e4 else "%.0f" % amt)
    # 同样用拼接：文案含「3%~8%」等字面 %
    return ("MA20=" + fmt(e["ma20"])
            + " MA60=" + fmt(e["ma60"])
            + " " + str(e["weekly"])
            + " 筹码峰≈" + fmt(e["chip"])
            + " 换手=" + (("%.2f%%" % turnover) if turnover else "—")
            + " 量比=" + fmt(e["vol_ratio"])
            + " 成交额=" + amt_s
            + " 资金连续性=—(需资金流数据)")


def note_text(params):
    """「备注」列：把参数翻译成大白话（对齐 APK paramNote）。"""
    if not params or params == "—":
        return "—"
    out = []
    if "MACD=" in params:
        out.append("MACD：" + params.split("MACD=")[1].split(" ")[0])
    if "RSI6=" in params:
        v = params.split("RSI6=")[1].split(" ")[0]
        try:
            r = float(v)
            out.append("RSI6=%s %s" % (v, "超买" if r > 80 else ("超卖" if r < 20 else "中性")))
        except Exception:
            pass
    if "WR10=" in params:
        v = params.split("WR10=")[1].split(" ")[0]
        try:
            w = float(v)
            out.append("威廉WR10=%s %s" % (v, "超卖（与KDJ同超卖更强）" if w > 80 else ("超买" if w < 20 else "中性")))
        except Exception:
            pass
    if "BOLL下=" in params:
        out.append("布林下轨" + params.split("BOLL下=")[1].split(" ")[0] + "（正T低吸参考）")
    if "MA20=" in params:
        out.append("20日线" + params.split("MA20=")[1].split(" ")[0])
    if "MA60=" in params:
        out.append("60日线" + params.split("MA60=")[1].split(" ")[0])
    if "筹码峰≈" in params:
        out.append("筹码密集区约" + params.split("筹码峰≈")[1].split(" ")[0] + "（上方套牢压力参考）")
    if "周线" in params and "周线不足" not in params:
        out.append("周线MACD：" + params.split("周线")[1].split(" ")[0])
    if "换手=" in params:
        out.append("换手率" + params.split("换手=")[1].split(" ")[0] + "（3%~8%较活跃）")
    if "成交额=" in params:
        out.append("成交额" + params.split("成交额=")[1].split(" ")[0])
    if "风控:" in params:
        out.append("风控：" + params.split("风控:")[1])
    if "资金连续性=—" in params:
        out.append("资金连续性需资金流数据，本机日K算不出")
    return "；".join(out) if out else "—"


def trade_records(code, limit=200):
    """某只票的历史做T记录（已配对/未配对都返回，供成功率明细弹窗用）。"""
    out = []
    for p in (os.path.join(ROOT, "data", "_quant_winrate.jsonl"),
              os.path.join(ROOT, "data", "t_ledger", "trades.jsonl"),
              os.path.join(ROOT, "data", "apk_picks", "t_trades.jsonl")):
        if not os.path.isfile(p):
            continue
        try:
            for line in open(p, encoding="utf-8"):
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                c = str(r.get("code") or r.get("stockCode") or r.get("stock_code") or "")
                if c[-6:] != str(code)[-6:]:
                    continue
                # 2026-11-15：apk_picks 台账是 snake_case，补齐 camelCase 供「成功率明细」弹窗读取
                row = dict(r)
                for sn, cm in (("stock_code", "stockCode"), ("stock_name", "stockName"),
                               ("trade_date", "tradeDate"), ("trade_type", "tradeType"),
                               ("paired_price", "pairedPrice"), ("profit_pct", "profitPct")):
                    if cm not in row and sn in r:
                        row[cm] = r[sn]
                out.append(row)
                if len(out) >= limit:
                    return out
        except Exception:
            return out
    return out


def win_rate(codes):
    """成功率（做T已配对记录里盈利占比）。来源依次：_quant_winrate / t_ledger / apk_picks(t_trades)。"""
    for p in (os.path.join(ROOT, "data", "_quant_winrate.jsonl"),
              os.path.join(ROOT, "data", "t_ledger", "trades.jsonl"),
              os.path.join(ROOT, "data", "apk_picks", "t_trades.jsonl")):
        if not os.path.isfile(p):
            continue
        win = tot = 0
        try:
            for line in open(p, encoding="utf-8"):
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                code = str(r.get("code") or r.get("stockCode") or r.get("stock_code") or "")
                if codes and code[-6:] not in {str(c)[-6:] for c in codes}:
                    continue
                st = str(r.get("status") or "")
                if st != "CLOSED":
                    continue
                pf = r.get("profit") or r.get("pnl") or 0
                if pf == 0 and ("profitPct" in r or "profit_pct" in r):
                    pf = r.get("profitPct") or r.get("profit_pct")
                tot += 1
                if (pf or 0) > 0:
                    win += 1
        except Exception:
            return None
        if tot:
            return (win, tot)
    return None


# 2026-11-18 冗余清理：账户标签统一走 _account_labels（读 data/holdings_accounts.json），
# 不再写死 main/quant_auto —— PC 新增账户也能同步显示。
def account_label(acc):
    try:
        from util import account_labels as _AL 
        return _AL.label(acc or "main")
    except Exception:  # noqa: BLE001
        return acc or "apk 精选"


def build_rows(is_tt=True, store=None, only_mode=None, include_paper=False):
    """生成做T/解套表全部行（供 GUI 与自检共用）。

    返回 list[dict]：kind=account/row；account 行带 success_rate。

    2026-12-19：逐票操作方式 mode=tt(做T)/un(解套)/swing(波段)，only_mode 可只取一种；
    做T/解套/波段页各自只列对应模式的持仓（模式在「持仓 → 编辑持仓/操作方式」里设置）。

    2026-12-12：store 为空时改为**按票分片读取**（持仓票 + 指数），
    不再解析 400MB 全库（8.6s/+1.5GB → 毫秒级/几 MB）。
    """
    if store is None:
        store = load_store_slim(needed_codes())
    holdings = load_holdings()

    def _hm(h):
        m = str(h.get("mode") or "").strip().lower()
        return m if m in ("manual", "tt", "un", "swing") else "manual"

    by_acc = {}
    for h in holdings:
        if not h.get("code"):
            continue
        by_acc.setdefault(h.get("account") or "main", []).append(h)
    # 2026-11-20：并入 QMT 实盘账户（独立事实源 _qmt_live_positions.json，不在 _holdings.json）
    try:
        from qmt.qmt_live import load as _qmt_load
        _qp = _qmt_load()
        if _qp:
            _qmt_old = {str(h.get("code") or "")[-6:]: h
                        for h in by_acc.get("qmt_live", [])}
            _rows = []
            for p in _qp:
                _c6 = str(p.get("code") or "")[-6:]
                if not _c6.isdigit():
                    continue
                _row = {"code": _c6, "name": p.get("name") or "",
                        "qty": int(p.get("qty") or 0), "avg": float(p.get("avg") or 0.0),
                        "account": "qmt_live"}
                for _k in ("mode", "locked", "core", "live"):
                    if _k in p:
                        _row[_k] = p[_k]
                _old = _qmt_old.get(_c6) or {}
                for _k in ("mode", "locked", "core", "live"):
                    if _k in _old:
                        _row[_k] = _old[_k]
                _rows.append(_row)
            by_acc["qmt_live"] = _rows
    except Exception:  # noqa: BLE001
        pass
    # 2026-12-30 统一账户口径：持仓/账户页同时展示 QMT实盘 + paper模拟盘。
    # paper 持仓取与推送 APK / holdings_accounts.json 同一事实源 paper_holdings_section()，
    # 只读纸面信号，不写 holdings.json，不参与做T信号/真实下单。
    if include_paper:
        try:
            from push.push_bundle import paper_holdings_section as _paper_section
            _prows = []
            for r in (_paper_section().get("rows") or []):
                _c6 = str(r[0] or "")[-6:]
                if len(_c6) != 6:
                    continue
                _prows.append({"code": _c6, "name": r[1] or _c6,
                               "qty": int(r[2] or 0), "avg": float(r[3] or 0.0),
                               "account": "paper", "mode": "manual",
                               "note": "paper模拟账户·选股信号"})
            if _prows:
                by_acc["paper"] = _prows
        except Exception:  # noqa: BLE001
            pass
    # 2026-12-11：本机 kline_store 未收录的票（如 ETF/新股）不要显示现价 0 / 盈亏 -100%，
    # 用 TENcent/实时批量兜底；仍取不到则现价为空、盈亏 0，绝不伪造 -100%。
    # 2026-12-16：原只对缺 K 线票联网，避免拖慢 GUI（已改后台线程 + 3~5s timeout）。
    # 2026-12-23 用户反馈「QMT 实盘 588170 实际亏、PC 显示盈」：根因此前只在无分片时取实时价，
    # 有旧分片（588170 停在 12-21 收 0.798）就用陈旧收盘价 → 盈亏反号。现在**所有持仓票**
    # 统一批量取实时价（QMT tick 优先→腾讯，TTL 缓存），取到就覆盖旧 K 线收盘价。
    rt = {}
    try:
        from market.rt_quote import rt_quote
        _all = []
        for _hs in by_acc.values():
            for _h in _hs:
                _c = str(_h.get("code") or "")
                if _c and _c not in _all:
                    _all.append(_c)
        if _all:
            rt = rt_quote(_all) or {}
    except Exception:
        rt = {}

    def _realtime(code):
        c = full_code(code)
        for key in (code, c):
            d = rt.get(key) or {}
            px = float(d.get("price") or 0)
            if px > 0:
                return px
        bare = str(code)[-6:]
        for key, d in rt.items():
            if str(key)[-6:] == bare:
                px = float((d or {}).get("price") or 0)
                if px > 0:
                    return px
        return 0.0

    rows = []
    for acc, hs in by_acc.items():
        if only_mode:
            hs = [h for h in hs if _hm(h) == only_mode]
            if not hs:
                continue
        wr = win_rate([h["code"] for h in hs])
        # 2026-11-15 对齐 APK：样本量过小（n<3）时 100% 是统计假象（全库仅 1 笔 CLOSED 也显示 100%），故 n<3 显示「样本不足」
        rate = ("%.0f%%(n=%d)" % (wr[0] * 100.0 / wr[1], wr[1])) if (wr and wr[1] >= 3) else ("样本不足(n=%d)" % wr[1]) if wr else "—"
        rows.append({"kind": "account", "label": account_label(acc), "count": len(hs),
                     "rate": rate,
                     "codes": [h.get("code") for h in hs if h.get("code")]})
        for h in hs:
            code = h["code"]
            snaps = snaps_of(store, code, 250)
            # 2026-12-23 用户强制口径：现价**必须实时**（QMT 优先→实时行情），
            # 取不到就明确报错标记 rt_error，**绝不回落旧 K 线收盘**（避免 588170 盈亏反号）。
            cur = _realtime(code)
            rt_error = (cur <= 0)
            if rt_error:
                cur = 0.0
            avg = _f(h, "avg", "avg_buy_price", "avgBuyPrice")
            qty = int(_f(h, "qty", "quantity"))
            pnl = ((cur - avg) / avg * 100) if (avg > 0 and cur > 0) else 0.0
            _nbars = len(snaps or [])
            _no_kline = (_nbars == 0)
            rg = t_range(store, code)
            if rg:
                low_s = "%.2f~%.2f" % rg["low"]
                high_s = "%.2f~%.2f" % rg["high"]
                amp_s = "%.1f" % rg["amp"]
            else:
                low_s = high_s = "—"
                amp_s = "无K线" if _no_kline else ("K线不足(%d)" % _nbars if _nbars < 22 else "—")
            _mode = _hm(h)
            if _no_kline:
                params = "无K线数据（QMT/本地库未覆盖，需补日线）"
            else:
                params = params_text(store, code, _mode == "tt", h.get("turnover"))
            # 2026-11-11：解套页里 T+0 新仓 / 浅亏不输出「加仓摊低·反弹减仓」
            gate_note = ""
            if _mode == "un":
                try:
                    from screen import hold_age as HA 
                    _ok, _gw, _age = HA.unwind_eligible(h, pnl)
                    if not _ok:
                        gate_note = "🆕 " + _gw
                except ImportError:
                    pass
            # 「操作」列：做T=低吸/高抛；解套=滚动T→回本清；波段=趋势持有/见顶分批清
            if _mode == "manual":
                action_text = "手动：不自动交易（仍可人工操作）"
            elif _mode == "swing":
                action_text = "波段：趋势持有（见顶减半/破位清仓）" if not gate_note else gate_note
            elif _mode == "un" and gate_note:
                action_text = gate_note + "（先观察，不做解套）"
            elif not rg:
                action_text = gate_note or ("无K线数据（补日线后计算）" if _no_kline else "—")
            elif _mode == "un":
                if avg > 0 and cur >= avg:
                    action_text = "回本清理（现价%.2f≥成本%.2f）" % (cur, avg)
                else:
                    action_text = "解套滚动T 低吸 %s｜高抛 %s｜回本%.2f清" % (low_s, high_s, avg)
            else:
                action_text = "低吸 %s｜高抛 %s" % (low_s, high_s)
            rows.append({
                "kind": "row", "name": h.get("name") or code, "code": code,
                "account": acc,
                "qty": qty, "cost": avg, "cur": cur, "pnl": pnl, "rt_error": rt_error,
                "low": low_s, "high": high_s, "amp": amp_s,
                "mode": _mode,
                "mode_cn": {"manual": "手动", "un": "解套", "swing": "波段"}.get(_mode, "做T"),
                "live": bool(h.get("live")),
                "action": action_text,
                "params": params,
                "note": (gate_note + "｜" if gate_note else "") + note_text(params),
            })
    return rows


def _selftest():
    store = load_store()
    for is_tt in (True, False):
        print("\n===== %s =====" % ("做T" if is_tt else "解套"))
        for r in build_rows(is_tt, store):
            if r["kind"] == "account":
                print("[%s] (%d只) 成功率 %s" % (r["label"], r["count"], r["rate"]))
            else:
                print("  %s(%s) 持仓%d 成本%.2f 现价%.2f 盈亏%.2f%% 低吸%s 高抛%s 振幅%s"
                      % (r["name"], r["code"], r["qty"], r["cost"], r["cur"], r["pnl"],
                         r["low"], r["high"], r["amp"]))
                print("     参数: %s" % r["params"])
                print("     备注: %s" % r["note"])


if __name__ == "__main__":
    _selftest()
