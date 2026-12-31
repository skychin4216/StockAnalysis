# -*- coding: utf-8 -*-
"""统一做T模式自动推断 / 记录 / 用户覆盖（2026-12-30 用户诉求）。

把「当日反T/正T」与「隔日反T/正T」放进同一状态机，默认自动推断并落盘留痕，
同时在持仓管理 UI 显示与允许用户显式选择（AUTO=恢复自动推断）：

  INTRADAY_REVERSE   当日反T（先卖底仓，日内低点回补，14:45 截止）
  INTRADAY_FORWARD   当日正T（先低吸，日内/次日卖底仓）
  OVERNIGHT_REVERSE  隔日反T（今日高抛不强平，次日低点才接回）
  OVERNIGHT_FORWARD  隔日正T（尾盘低吸过夜，次日冲高卖底仓）
  HOLD               只观察不做T

动态切换判据（参考网上「日内T ↔ 隔日T」框架，全因果无未来函数）：
  S_overnight = sign(近20根斜率) + (尾盘时段且未闭合) + (尾盘量能方向)
                - (周五/重大事件惩罚) - (|VWAP偏离|过大惩罚)
  S_overnight <= -1 → 隔日反T（弱势/缩量磨底，先卖不强平、次日低点接）
  S_overnight >= +2 → 隔日正T（趋势转强且非周五非板块下行）
  中间 → 当日T（VWAP上方反弹高抛=当日反T；VWAP下方缩量回踩=当日正T）

纪律：隔夜单只过一夜，隔日反T当日绝不强制买回，次日仅在价 ≤ 买回触发价时
按 20000 股/档分批接回（≤3档）；所有买单仍过 t_order_gate 与板块/统一限额池。
"""
from __future__ import annotations

import json
import os
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

PATH = os.path.join(ROOT, "data", "records", "t_mode.json")
MODES = ("AUTO", "INTRADAY_REVERSE", "INTRADAY_FORWARD",
         "OVERNIGHT_REVERSE", "OVERNIGHT_FORWARD", "HOLD")
LABEL = {
    "AUTO": "自动推断", "INTRADAY_REVERSE": "当日反T", "INTRADAY_FORWARD": "当日正T",
    "OVERNIGHT_REVERSE": "隔日反T", "OVERNIGHT_FORWARD": "隔日正T", "HOLD": "只观察",
}
DEFAULT_LOT = 20000


def _c6(raw):
    d = "".join(ch for ch in str(raw or "") if ch.isdigit())[-6:]
    return d if len(d) == 6 else ""


def _load():
    try:
        with open(PATH, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:  # noqa: BLE001
        return {}


def _save(doc):
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    os.replace(tmp, PATH)


def _index_day_chg():
    try:
        from t import combo_t_engine as CE
        return CE._index_day_chg()
    except Exception:  # noqa: BLE001
        return None


def _tail_vol_ratio(bars):
    """14:40 后量能相对前 20 根中位量；不足返回 0。"""
    import statistics
    if len(bars) < 25:
        return 0.0
    late = [float(b.get("v") or 0) for b in bars[-3:] if str(b.get("t") or "")[8:12] >= "1440"]
    if not late:
        return 0.0
    base = statistics.median([float(b.get("v") or 0) for b in bars[-23:-3]]) or 1
    return (sum(late) / len(late)) / base


def infer(c6, hms=None, bars=None, quote=None):
    """按当日 1m 因果数据自动推断模式与分数。"""
    from t import t_auto_params as AP
    from t import t_sector_gate as SG
    c6 = _c6(c6)
    hms = hms or time.strftime("%H%M")
    bars = bars if bars is not None else AP._qmt_minute_bars(c6)
    if not bars or len(bars) < 25:
        return {"mode": "HOLD", "score": 0, "reason": "当日1m不足，暂不推断"}
    cv = cpv = 0.0
    for b in bars:
        cv += float(b.get("v") or 0)
        cpv += float(b.get("c") or 0) * float(b.get("v") or 0)
    vwap = cpv / cv if cv > 0 else float(bars[-1].get("c") or 0)
    cur = float(bars[-1].get("c") or 0)
    dev = (cur / vwap - 1.0) if vwap > 0 else 0.0
    ref = float(bars[max(0, len(bars) - 21)].get("c") or 0)
    slope20 = (cur / ref - 1.0) if ref > 0 else 0.0
    idx_chg = _index_day_chg()
    sg = SG.gate(c6)
    vr = _tail_vol_ratio(bars)
    friday = time.localtime().tm_wday == 4
    trend_s = -1 if slope20 < -0.001 else (1 if slope20 > 0.002 else 0)
    time_s = 1 if hms >= "1430" else 0
    vol_s = 1 if vr > 1.2 else (-1 if 0 < vr < 0.8 else 0)
    penalty = (1 if friday else 0) + (1 if abs(dev) > 0.02 else 0)
    score = trend_s + time_s + vol_s - penalty
    if not sg.get("allow_buy", True) and score >= 2:
        score -= 2       # 板块下行不允许隔日正T留多
    # 2026-12-31 四模式回测（bt/t_modes_multiyear_bt.py，588170 248日1m）：
    # 当日反T 91.5%/+0.446%/PF4.23 > 隔日反T 42.9%/+0.215% > 当日正T 48.6%/-0.135% > 隔日正T 75.7%/-0.535%
    # 故弱势默认当日反T（高抛回落接回），仅 score<=-3 极端弱势用隔日反T不强平；隔日正T默认关闭。
    from t import t_mode_config as _CFG
    cfg = _CFG.effective(c6)
    if score <= float(cfg["overnight_reverse_score"]):
        mode = "OVERNIGHT_REVERSE"
        why = "极端弱势（斜率%+.2f%%，大盘%+.2f%%，板块%s）→ 隔日反T，当日不强平、次日低点接" % (
            slope20 * 100, idx_chg if idx_chg is not None else 0, sg.get("trend") or "-")
    elif score <= -1:
        mode = "INTRADAY_REVERSE"
        why = "弱势/磨底（斜率%+.2f%%，板块%s）→ 当日反T高抛回落接回（248日胜91.5%%/PF4.23）" % (
            slope20 * 100, sg.get("trend") or "-")
    elif score >= float(cfg["overnight_forward_score"]):
        mode = "OVERNIGHT_FORWARD"
        why = "趋势显著转强且非周五（斜率%+.2f%%，尾盘量比%.2f）→ 隔日正T" % (slope20 * 100, vr)
    elif dev > 0.002 or not sg.get("allow_buy", True):
        mode = "INTRADAY_REVERSE"
        why = "VWAP上方反弹/板块%s → 当日反T，日内回落接回，14:45截止" % (sg.get("trend") or "-")
    elif dev < -0.002 and sg.get("allow_buy", True):
        mode = "INTRADAY_FORWARD"
        why = "VWAP下方缩量回踩且板块非下行 → 当日正T低吸"
    else:
        mode = "HOLD"
        why = "偏离与趋势均不显著 → 只观察"
    try:
        from t import regime_t_signals as _RS
        _rj = _RS.judge(c6)
    except Exception:  # noqa: BLE001
        _rj = {}
    if _rj.get("regime") == "STOP":
        mode, why = "HOLD", _rj.get("reason") or why
    return {"mode": mode, "score": score, "vwap": round(vwap, 3), "cur_px": round(cur, 3),
            "dev_pct": round(dev * 100, 2), "slope20_pct": round(slope20 * 100, 2),
            "idx_chg_pct": round(idx_chg, 2) if idx_chg is not None else None,
            "tail_vr": round(vr, 2), "sector_trend": sg.get("trend"),
            "regime": _rj.get("regime"), "regime_signals": _rj.get("signals") or [],
            "reason": why}


def effective(c6, hms=None, bars=None, quote=None):
    """返回自动推断 + 用户覆盖后的最终模式，并落盘留痕。"""
    c6 = _c6(c6)
    inf = infer(c6, hms=hms, bars=bars, quote=quote)
    doc = _load()
    pos = doc.setdefault("positions", {})
    rec = dict(pos.get(c6) or {})
    choice = rec.get("user_choice") or "AUTO"
    if choice not in MODES:
        choice = "AUTO"
    eff = inf["mode"] if choice == "AUTO" else choice
    today = time.strftime("%Y-%m-%d")
    rec.update({"code": c6, "date": today, "auto_inferred": inf["mode"],
                "user_choice": choice, "effective": eff,
                "score_overnight": inf.get("score"), "reason": inf.get("reason"),
                "infer": inf,
                "updated": time.strftime("%Y-%m-%d %H:%M:%S")})
    hist = list(rec.get("history") or [])
    if not hist or hist[-1].get("date") != today or hist[-1].get("effective") != eff:
        hist.append({"ts": rec["updated"], "auto": inf["mode"], "choice": choice,
                     "effective": eff, "score": inf.get("score")})
        rec["history"] = hist[-100:]
    pos[c6] = rec
    doc["updated"] = rec["updated"]
    _save(doc)
    return dict(rec, infer=inf, status_line=status_line(c6, rec))


def set_user_choice(c6, mode, buyback_price=None, qty=None):
    """显式覆盖模式；AUTO 恢复自动推断。"""
    c6 = _c6(c6)
    if mode not in MODES:
        return None
    doc = _load()
    pos = doc.setdefault("positions", {})
    rec = dict(pos.get(c6) or {})
    rec["user_choice"] = mode
    if buyback_price is not None:
        rec["buyback_price"] = float(buyback_price) or None
    if qty is not None:
        rec["qty"] = int(qty) or DEFAULT_LOT
    rec["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    pos[c6] = rec
    doc["updated"] = rec["updated"]
    _save(doc)
    return effective(c6)


def status_line(c6, rec=None):
    rec = rec or (_load().get("positions") or {}).get(_c6(c6)) or {}
    inf = rec.get("infer") or {}
    eff = rec.get("effective") or "-"
    txt = "做T模式：%s（自动推断 %s / 用户 %s）" % (
        LABEL.get(eff, eff), LABEL.get(rec.get("auto_inferred"), "-"),
        LABEL.get(rec.get("user_choice", "AUTO"), "自动推断"))
    if rec.get("user_choice") and rec["user_choice"] != "AUTO":
        txt += " · 用户已锁定"
    if eff == "OVERNIGHT_REVERSE" and rec.get("buyback_price"):
        txt += " · 买回≤%.3f（次日低点，当日不强平）" % float(rec["buyback_price"])
    elif inf.get("reason"):
        txt += " · " + str(inf["reason"])[:70]
    return txt


def allows(c6, action, hms=None, bars=None):
    """按有效模式约束动作：sell(高抛) / buy_intraday(当日接回) / buy_overnight(次日低吸)。"""
    eff = (effective(c6, hms=hms, bars=bars) or {}).get("effective") or "HOLD"
    _SELL_OK = ("INTRADAY_REVERSE", "OVERNIGHT_REVERSE")
    _BUY_IN_OK = ("INTRADAY_REVERSE", "INTRADAY_FORWARD")
    _BUY_ON_OK = ("OVERNIGHT_REVERSE", "OVERNIGHT_FORWARD")
    ok = {"sell": eff in _SELL_OK,
          "buy_intraday": eff in _BUY_IN_OK,
          "buy_overnight": eff in _BUY_ON_OK}.get(action, False)
    return ok, eff


def sync_intent(c6):
    """隔日反T模式 → 同步登记次日低点买回意图（不覆盖用户显式意图）。"""
    from t import manual_intent as MI
    from t import overnight_reverse_t as ORT
    from t import t_lot as LOT
    c6 = _c6(c6)
    rec = effective(c6)
    if rec.get("effective") != "OVERNIGHT_REVERSE":
        return None
    cur = MI.active(c6)
    if cur and cur.get("source") == "user_ui":
        return cur                       # 用户显式设置的意图优先，不覆盖
    if cur and cur.get("mode") == "overnight_reverse_t" and cur.get("buyback_price"):
        return cur
    sug = ORT.suggest(c6)
    px = float(sug.get("buyback_price") or 0)
    if px <= 0:
        # 无人工卖出成交时，按当日分时低点下浮 2tick 给出次日触发价（仅记录，不下单）
        try:
            from t import t_auto_params as AP
            bars = AP._qmt_minute_bars(c6)
        except Exception:  # noqa: BLE001
            bars = []
        lows = [float(b.get("l") or 0) for b in bars if float(b.get("l") or 0) > 0]
        tick = 0.001
        px = round(min(lows) - 2 * tick, 3) if lows else 0.0
    if px < 0.05:
        return None       # 无有效触发价，绝不落 0.001 这种会「任何价都买回」的假触发
    qty = int((sug.get("buyback_qty") or 0) or LOT.decide(c6)["qty"])
    return MI.set_intent(c6, "overnight_reverse_t", px, qty,
                         note="自动推断隔日反T：当日不强平，次日价≤%.3f 才分档接回" % px,
                         source="auto_mode")


def main():
    import argparse
    ap = argparse.ArgumentParser(description="统一做T模式自动推断与用户选择")
    ap.add_argument("--code", default="588170")
    ap.add_argument("--set", choices=MODES, default=None)
    ap.add_argument("--price", type=float, default=0.0)
    ap.add_argument("--qty", type=int, default=0)
    a = ap.parse_args()
    if a.set:
        r = set_user_choice(a.code, a.set, a.price or None, a.qty or None)
    else:
        r = effective(a.code)
    print(json.dumps({k: v for k, v in r.items() if k != "history"}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
