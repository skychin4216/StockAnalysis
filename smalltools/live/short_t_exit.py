# -*- coding: utf-8 -*-
"""短线分批兑现 + 浮动止盈 + 硬止损（2026-12-07 用户口径，真正执行层）。

## 规则（用户原话）
「到 +1% 没卖、跌 3% 没止损」是收益被吃掉的主因 → 对短线持仓：
  1. 浮盈 ≥ +1%  → 卖 1/3
  2. 浮盈 ≥ +3%  → 再卖 1/3
  3. 浮亏 ≤ -3%  → 清仓（硬止损）
  4. 已卖过之后，自持有期高点回撤 ≥ 1.5% → 清剩余
豁免：龙头（`LEADER_L3`）与锁仓个股（`note` 含「锁仓/核心」或 `core=True`）不动。
防误卖（2026-12-08，`T_EXIT_GUARD=report|on|off`，默认 report）：命中「强趋势(MA20 多头排列且站上 MA60)/
龙头代理(近10日涨停或近20日涨幅>15%且贴60日高)」时**不做分档兑现**，改为浮盈≥5% 才启动 3% 回撤清，
硬止损 -3% 保留。依据 `smalltools/bt/t_exit_guard_bt.py` 两窗口 A/B（见手册 §156）。

出场模式（2026-12-08，`T_EXIT_MODE=hold5|partial|off`，默认 hold5，见手册 §156.1）：
  hold5   = 持满 5 个交易日到点清仓 + -6% 灾难止损（两窗口 PF 1.25/1.57，优于分档的 0.98/1.21）
  partial = 旧规则（+1%/+3% 分档 + -3% 止损 + 1.5% 回撤），保留作对照
ETF/LOF/可转债（代码 5/1/9 开头）一律跳过：不做短T分档与止损，趋势持有。

## 状态
复用 `_holdings.json` 的 `wave_sold_ratio`（0 / 0.333 / 0.667）与 `wave_peak`，
`qmt_live.merge_into_view` 会保留这两个字段，所以 QMT 回写持仓时不会把状态抹掉。
qty 不在本地改动——卖出成交后由 QMT `positions_export` 回写。

## 用法
  python smalltools/live/short_t_exit.py                 # 只算计划（dry，不下单）
  python smalltools/live/short_t_exit.py --apply         # 走 trade_gateway（默认 dry_run）
  python smalltools/live/short_t_exit.py --apply --live  # TRADE_LIVE=1 才真正卖出
"""
from __future__ import print_function

import json
import os
import re
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

HOLDINGS = os.path.join(ROOT, "data", "holdings.json")
try:
    from core.trading.instrument import to_secid as _to_secid
except Exception:  # noqa: BLE001
    _to_secid = None


def _secid_of(c6, given=""):
    if given:
        return given
    if _to_secid:
        try:
            return _to_secid(c6)
        except Exception:  # noqa: BLE001
            pass
    return ("sh" if c6[0] in "569" else "sz") + c6
PLAN = os.path.join(ROOT, "data", "_short_t_plan.json")
# 逐票清仓上限：目标价/比例由持仓编辑弹窗写入 holdings.json（不硬编码具体价格）
EXIT_CAP = os.path.join(ROOT, "data", "t_exit_cap.json")


def exit_cap_of(code, holding=None):
    """读逐票清仓上限：优先 holdings.json 的 UI 字段，回落可选 t_exit_cap.json。"""
    h = holding or {}
    try:
        price = float(h.get("exit_cap_price") or 0)
        ratio = float(h.get("exit_cap_ratio") or 0)
    except (TypeError, ValueError):
        price, ratio = 0.0, 0.0
    if ratio > 1.0:
        ratio /= 100.0
    if price > 0 and 0 < ratio <= 1.0:
        return {"price": price, "ratio": ratio, "note": ""}
    try:
        doc = json.load(open(EXIT_CAP, encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return None
    c6 = str(code or "")[-6:]
    e = doc.get(c6) or doc.get(str(code or "")) or {}
    if not isinstance(e, dict) or not e.get("enabled", False):
        return None
    try:
        price, ratio = float(e.get("price") or 0), float(e.get("ratio") or 0)
    except (TypeError, ValueError):
        return None
    if price <= 0 or not (0 < ratio <= 1):
        return None
    return {"price": price, "ratio": ratio, "note": str(e.get("note") or "")}


def exit_cap_check(code, px, qty, can_use=0, done_date="", keep=0, holding=None):
    """命中清仓上限 → (sell_qty, why, keep)；未命中/当日已执行 → (0, '', keep)。

    优先于止损/移动止盈/趋势减仓/小仓位滚动反T：显式逐票上限是用户硬指令。
    keep = 目标最终剩余股数（首次触发 = qty×(1-ratio) 取整到 100）；若 T+1 可卖
    不足当日卖不满，次日按 `qty - keep` 补足，不会「每天再卖 90%」越卖越多。
    数量受可卖数量（T+1）限制，至少 100 股才下；当日只触发一次。
    """
    e = exit_cap_of(code, holding)
    if not e or float(px or 0) < e["price"]:
        return 0, "", keep
    today = time.strftime("%Y-%m-%d")
    if str(done_date or "") == today:
        return 0, "", keep
    qty = int(qty or 0)
    keep = int(keep or 0) or int(qty * (1.0 - e["ratio"]) / 100) * 100
    q = int((qty - keep) / 100) * 100
    cu = int(can_use or 0)
    if cu > 0:
        q = min(q, cu)
    if q < 100:
        return 0, "", keep
    why = ("逐票清仓上限：现价%.3f≥目标%.3f → 卖%d股(目标留%d股/%.0f%%%s)%s"
           % (float(px), e["price"], q, keep, e["ratio"] * 100,
              "，受可卖%d股限制" % cu if cu > 0 and q == cu else "",
              "｜" + e["note"] if e["note"] else ""))
    return q, why, keep
# 2026-12-16：PC 直连不可用时的待补单落盘位置（卖单不许静默消失）
PENDING_ORDERS = os.path.join(ROOT, "data", "qmt_bridge", "short_t_exit_pending.json")

TAKE1 = 0.01      # 第一档兑现
TAKE2 = 0.03      # 第二档兑现
STOP = -0.03      # 硬止损
TRAIL = 0.015     # 自高点回撤清剩余
STEP = 1.0 / 3.0
# 2026-12-08 「防误卖」豁免（回测见 smalltools/bt/t_exit_guard_bt.py）
#   命中「强趋势 / 龙头代理」时不分档兑现，改为浮盈≥GUARD_ACT 才启动 GUARD_TRAIL 回撤清。
#   两窗口（2024-11~2026-12 与 2022-10~2024-11）一致正增量，命中率 8~12%。
GUARD_ACT = 0.05
GUARD_TRAIL = 0.03


def _guard_mode():
    """T_EXIT_GUARD：report=只标注（默认，不动实际卖出）/ on=真正豁免 / off=关。"""
    return str(os.environ.get("T_EXIT_GUARD", "report")).strip().lower()


def _exit_mode():
    """T_EXIT_MODE：hold5=持满 5 交易日到点卖 + -6% 灾难止损（2026-12-08 回测最优，默认）/
    partial=旧的 +1%/+3% 分档 + -3% 止损 + 1.5% 回撤 / off=只算不动。

    依据 smalltools/bt/t_exit_guard_bt.py 两窗口 A/B（见手册 §156）：
    分档臂 -0.020%/PF0.98，「持有到 5 日」+0.627%/PF1.25，「持有到 10 日」+0.676%/PF1.19。
    """
    return str(os.environ.get("T_EXIT_MODE", "hold5")).strip().lower()


HOLD_STOP = -0.06      # hold 模式只保留灾难止损（-3% 会把正常波动打掉）
# 2026-12-16 §193 P5 守护臂：信号日命中「强趋势/龙头」→ 止损放宽 -9% + 持有 15 日。
#   回测（smalltools/bt/t_exit_portfolio_bt.py，手册 §193）：两窗口 417/309 笔，
#   受约束口径样本外组合收益最高（+43.70%）、拿太久率仅 4.6%（vs P2_hold10 的 12.9%）。
#   ⚠ 默认 report：只标注不改卖出动作（照 §156 纪律先积累前向样本，不直接切 on）。
HOLD_STOP_GUARD = -0.09
HOLD_TARGET_GUARD = 15


SHADOW = os.path.join(ROOT, "data", "records", "short_t_shadow.jsonl")


def _shadow_append(rows):
    """双轨决策台账：hold5 与 partial 对同一持仓的决策并排落盘（模拟期比优劣用）。

    只追加、不去重；每 10 分钟一轮时同一天会有多行，`--shadow` 用「每个代码每天最后一行」。
    """
    if not rows:
        return
    try:
        os.makedirs(os.path.dirname(SHADOW), exist_ok=True)
        with open(SHADOW, "a", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _sim_breaks(snaps, start_idx, mode, target=5):
    """从 start_idx 起按日收盘模拟一条臂 → (ret, days, kind)。

    与实盘同规则（daily close 近似）：
      hold5    ：-6% 灾难止损；持满 target 日收盘卖
      partial  ：+1% 卖⅓ → +3% 再卖⅓ → -3% 清 → 卖过之后自高点回撤 1.5% 清
    """
    c = [float(x["close"]) for x in snaps]
    if start_idx >= len(c) or c[start_idx] <= 0:
        return None
    cost = c[start_idx]
    last = min(len(c) - 1, start_idx + max(10, target))
    if mode == "hold5":
        stop = cost * (1 + HOLD_STOP)
        for k in range(start_idx, last + 1):
            if c[k] <= stop:
                return (c[k] / cost - 1, k - start_idx, "stop")
            if k - start_idx >= target:
                return (c[k] / cost - 1, k - start_idx, "expire")
        return (c[last] / cost - 1, last - start_idx, "open")
    # partial
    stage, left, realized = 0, 1.0, 0.0
    peak = cost
    for k in range(start_idx, last + 1):
        px = c[k]
        chg = px / cost - 1
        if chg <= STOP:
            realized += left * px
            return (realized / cost - 1, k - start_idx, "stop")
        peak = max(peak, px)
        if stage >= 1 and peak and px / peak - 1 <= -TRAIL:
            realized += left * px
            return (realized / cost - 1, k - start_idx, "trail")
        if chg >= TAKE2 and stage < 2:
            realized += left * STEP * px
            left -= left * STEP
            stage = 2
        elif chg >= TAKE1 and stage < 1:
            realized += left * STEP * px
            left -= left * STEP
            stage = 1
    realized += left * c[last]
    return (realized / cost - 1, last - start_idx, "open")


def shadow_report(days=10, log=print):
    """模拟期对比：hold5 vs partial 在同一持仓上的纸面收益（用本地日K复算）。"""
    if not os.path.isfile(SHADOW):
        log("暂无影子台账（%s）；先让守护跑几轮" % SHADOW)
        return {}
    rows = []
    for ln in open(SHADOW, encoding="utf-8"):
        ln = ln.strip()
        if ln:
            try:
                rows.append(json.loads(ln))
            except ValueError:
                pass
    # 每个代码取最早一次观察作为起点（cost 不变）
    first = {}
    for r in rows:
        c = r.get("code")
        if c and c not in first:
            first[c] = r
    try:
        from kline.kline_store import load_store
        store = load_store() or {}
    except Exception:  # noqa: BLE001
        store = {}
    out = {"n": 0, "hold5": [], "partial": []}
    for code, r in first.items():
        sec = _secid_of(code)
        snaps = [x for x in ((store.get(sec) or {}).get("snaps") or [])
                 if float(x.get("close") or 0) > 0]
        if len(snaps) < 20:
            continue
        # 起点 = 台账里该代码最早出现日（按日期匹配）
        d0 = str(r.get("ts") or "")[:10]
        idx = None
        for i, x in enumerate(snaps):
            if str(x.get("date")) >= d0:
                idx = i
                break
        if idx is None or idx >= len(snaps) - 1:
            continue
        h = _sim_breaks(snaps, idx, "hold5", 5)
        p = _sim_breaks(snaps, idx, "partial", 5)
        if not h or not p:
            continue
        out["n"] += 1
        out["hold5"].append(h[0])
        out["partial"].append(p[0])
    for k in ("hold5", "partial"):
        v = out[k]
        if v:
            out[k + "_avg"] = round(sum(v) / len(v) * 100, 3)
            out[k + "_win"] = round(len([x for x in v if x > 0]) / len(v) * 100, 1)
            out.pop(k)
    log("=== 短T双轨模拟对比（n=%d，按本地日K复算，均持<=%d日）===" % (out.get("n", 0), days))
    if out.get("hold5_avg") is not None:
        log("  hold5   : 均值 %+.3f%%  胜率 %.1f%%" % (out["hold5_avg"], out["hold5_win"]))
        log("  partial : 均值 %+.3f%%  胜率 %.1f%%" % (out["partial_avg"], out["partial_win"]))
        log("  结论：%s" % ("hold5 更好" if out["hold5_avg"] > out["partial_avg"] else "partial 更好"))
    return out


def _entered_days(note, entered):
    """持有交易日数（优先显式 entered_date，其次 note 里的日期）。"""
    d1 = entered or ''
    if not d1:
        m = re.search(r'(\d{4})-(\d{2})-(\d{2})', str(note or ''))
        if m:
            d1 = m.group(0)
    if not d1:
        return None
    try:
        from holding import holdings_mgmt as _HM
        return int(_HM._trading_days_between(str(d1), time.strftime('%Y-%m-%d')))
    except Exception:  # noqa: BLE001
        return None


def decide_hold(px, cost, days, target, guard=False, stop=None):
    """持满 N 交易日到点卖 + 灾难止损（hold5 模式）。days/target 缺省时退回分档。

    stop：可覆盖灾难止损阈值（P5 守护臂用 -9% 取代 -6%，给强趋势票波动空间）。
    """
    if not px or not cost:
        return "HOLD", 0.0, "缺价或缺成本"
    chg = px / cost - 1
    stop = HOLD_STOP if stop is None else stop
    if chg <= stop:
        return "SELL_ALL", 1.0, "灾难止损 %.1f%%≤%.0f%%" % (chg * 100, stop * 100)
    if days is not None and target and days >= target:
        return "SELL_ALL", 1.0, "持满%d日到期(第%d日, %+.2f%%)" % (target, days, chg * 100)
    tag = "豁免仓→目标%d日" % target if guard else ""
    return "HOLD", 0.0, "持有第%s日/%s日 %+.2f%% %s" % (
        "?" if days is None else days, target or "?", chg * 100, tag)


def trend_break_reduce(px, cost, snaps, peak_px=0.0, min_peak_profit=0.05):
    """趋势走坏·浮盈提前减仓（2026-12-24 用户口径，PC/APK 同口径）。

    买卖评估已判「走势走坏」（收盘/现价 < MA20 且 MA20 < MA60 或 MA20 下行）时，
    若持仓仍有浮盈且此前峰值浮盈 ≥5%，不等 5 日到期/不靠小仓位滚动T，
    按 MACD/KDJ/OBV/BOLL/BBI 五指标确认（≥2 项偏空）提前卖出大部分（峰值≥10% 卖 80%，否则 70%）。
    返回 (hit, sell_ratio, why)。
    """
    try:
        bars = [s for s in (snaps or []) if float(s.get("close") or 0) > 0]
        if len(bars) < 60 or not px or not cost or float(cost) <= 0:
            return False, 0.0, ""
        px = float(px)
        cost = float(cost)
        cl = [float(s["close"]) for s in bars]
        hi = [float(s.get("high") or s["close"]) for s in bars]
        v = [float(s.get("volume") or 0) for s in bars]
        ma20 = sum(cl[-20:]) / 20.0
        ma60 = sum(cl[-60:]) / 60.0
        ma20_prev = sum(cl[-25:-5]) / 20.0
        broken = px < ma20 and (ma20 < ma60 or ma20 < ma20_prev)
        if not broken:
            return False, 0.0, ""
        chg = px / cost - 1.0
        pk = max(float(peak_px or 0), max(hi[-15:]), px)
        peak_chg = pk / cost - 1.0
        if chg <= 0 or peak_chg < float(min_peak_profit):
            return False, 0.0, ""
        votes = {}
        # MACD 12/26/9
        def _ema(xs, n):
            a, e, out = 2.0 / (n + 1), xs[0], []
            for x in xs:
                e = x * a + e * (1 - a)
                out.append(e)
            return out
        dif = [a - b for a, b in zip(_ema(cl, 12), _ema(cl, 26))]
        dea = _ema(dif, 9)
        hist = [(a - b) * 2 for a, b in zip(dif, dea)]
        votes["MACD"] = (dif[-1] < dea[-1]) or (hist[-1] < hist[-2])
        # KDJ 9,3,3
        k = d = 50.0
        for i in range(max(8, len(cl) - 30), len(cl)):
            hh = max(hi[i - 8:i + 1])
            ll = min(float(bars[j].get("low") or bars[j]["close"]) for j in range(i - 8, i + 1))
            rsv = (cl[i] - ll) / (hh - ll) * 100.0 if hh > ll else 50.0
            k = 2.0 / 3.0 * k + rsv / 3.0
            d = 2.0 / 3.0 * d + k / 3.0
        jv = 3 * k - 2 * d
        votes["KDJ"] = (k < d) or (jv < 20)
        # OBV 跌破10日均量线或低于5日前
        obv = [0.0] * len(cl)
        for i in range(1, len(cl)):
            obv[i] = obv[i - 1] + (v[i] if cl[i] > cl[i - 1] else (-v[i] if cl[i] < cl[i - 1] else 0.0))
        votes["OBV"] = obv[-1] < sum(obv[-10:]) / 10.0 or obv[-1] < obv[-6]
        # BOLL 中轨下行
        votes["BOLL"] = ma20 < ma20_prev
        # BBI 多空指标
        bbi = (sum(cl[-3:]) / 3.0 + sum(cl[-6:]) / 6.0 + sum(cl[-12:]) / 12.0 + sum(cl[-24:]) / 24.0) / 4.0
        votes["BBI"] = px < bbi
        bear = sum(1 for x in votes.values() if x)
        if bear < 2:
            return False, 0.0, ""
        ratio = 0.8 if peak_chg >= 0.10 else 0.7
        on = ",".join(k2 for k2, ok in votes.items() if ok)
        why = ("趋势走坏·浮盈提前减仓：现价%.2f<MA20 %.2f 且MA20<MA60 %.2f/下行，"
               "峰值浮盈%.1f%% 现浮盈%+.1f%% → 卖%.0f%%（%s 确认%d/5）"
               % (px, ma20, ma60, peak_chg * 100, chg * 100, ratio * 100, on, bear))
        return True, ratio, why
    except Exception:  # noqa: BLE001
        return False, 0.0, ""


def _hold_guard_mode():
    """T_EXIT_HOLD_GUARD：report=只标注（默认，不改卖出动作）/ on=真应用 P5 守护臂 / off=关。

    P5 守护臂（手册 §193.6）：信号日命中「强趋势/龙头」的票 → 止损放宽 -9% + 持有 15 日。
    两窗口证据：受约束口径样本外组合收益最高（+43.70% vs P1_hold5 的 +38.42%），
    逐票 OOS 均值 +1.487%（最高）、拿太久率仅 4.6%（vs P2_hold10 的 12.9%）。
    ⚠ 样本量比 §156 旧口径少一个量级，先 report 观察态积累前向样本。
    """
    return str(os.environ.get("T_EXIT_HOLD_GUARD", "report")).strip().lower()


def _load(p, default):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _dump(p, obj):
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def _locked(h):
    note = str(h.get("note") or "")
    return bool(h.get("core")) or ("锁仓" in note) or ("核心" in note)


def _stage(h):
    try:
        r = float(h.get("wave_sold_ratio") or 0)
    except (TypeError, ValueError):
        r = 0.0
    if r >= 0.6:
        return 2
    if r >= 0.3:
        return 1
    return 0


def _price_map(secids):
    try:
        from market.rt_quote import rt_quote
        q = rt_quote(list(secids)) or {}
        return {k: float(v.get("price") or 0) for k, v in q.items()
                if isinstance(v, dict) and float(v.get("price") or 0) > 0}
    except Exception:  # noqa: BLE001
        return {}


def _last_close(secids):
    """实时接口不可用（深夜/断网）时回落 K 线最后一根收盘，并标注来源。"""
    try:
        from kline.kline_store import load_store
        st = load_store() or {}
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for s in secids:
        snaps = [x for x in ((st.get(s) or {}).get("snaps") or [])
                 if isinstance(x, dict) and float(x.get("close") or 0) > 0]
        if snaps:
            out[s] = float(snaps[-1]["close"])
    return out


def decide(px, cost, stage, peak, guard=False):
    """→ (action, ratio, why)。action ∈ HOLD / SELL_PARTIAL / SELL_ALL。

    guard=True（防误卖豁免）：不做 +1%/+3% 分档，改成浮盈≥5% 后 3% 回撤清；
    硬止损 -3% 一律保留（豁免 ≠ 不设止损）。
    """
    if not px or not cost:
        return "HOLD", 0.0, "缺价或缺成本"
    chg = px / cost - 1
    if chg <= STOP:
        return "SELL_ALL", 1.0, "硬止损 %.1f%%≤%.1f%%" % (chg * 100, STOP * 100)
    if guard:
        if chg >= GUARD_ACT and peak and px / peak - 1 <= -GUARD_TRAIL:
            return "SELL_ALL", 1.0, "回撤 %.2f%%≥%.1f%%（豁免仓）" % (
                (px / peak - 1) * 100, GUARD_TRAIL * 100)
        return "HOLD", 0.0, "豁免卖(强趋势/龙头) 持有 %.2f%%" % (chg * 100)
    if stage >= 1 and peak and px / peak - 1 <= -TRAIL:
        return "SELL_ALL", 1.0, "回撤 %.2f%%≥%.1f%%" % ((px / peak - 1) * 100, TRAIL * 100)
    if chg >= TAKE2 and stage < 2:
        return "SELL_PARTIAL", STEP, "第二档兑现 %.2f%%≥%.0f%%" % (chg * 100, TAKE2 * 100)
    if chg >= TAKE1 and stage < 1:
        return "SELL_PARTIAL", STEP, "第一档兑现 %.2f%%≥%.0f%%" % (chg * 100, TAKE1 * 100)
    return "HOLD", 0.0, "持有 %.2f%%" % (chg * 100)


def _ma(vals, n):
    return (sum(vals[-n:]) / float(n)) if len(vals) >= n else None


def guard_of(store, secid, px):
    """防误卖判据（与 smalltools/bt/t_exit_guard_bt.py 同式，因果）：

    - trend_up：收盘>MA20 且 MA20>MA60 且 MA20 高于 5 日前
    - leader  ：近10日曾涨停，或近20日涨幅>15% 且距 60 日高 ≤5%
    """
    snaps = [s for s in ((store.get(secid) or {}).get("snaps") or [])
             if float(s.get("close") or 0) > 0]
    if len(snaps) < 65:
        return {"hit": False, "tag": "", "why": "K线不足"}
    closes = [float(s["close"]) for s in snaps]
    highs = [float(s.get("high") or s["close"]) for s in snaps]
    if px and px > 0:
        closes = closes + [float(px)]      # 盘中现价视为今日收盘
        highs = highs + [max(highs[-1], float(px))]
    ma20, ma60 = _ma(closes, 20), _ma(closes, 60)
    ma20_prev = _ma(closes[:-5], 20) if len(closes) > 25 else None
    trend = bool(ma20 and ma60 and ma20_prev and closes[-1] > ma20 > ma60 > ma20_prev)
    lim = any(closes[i - 1] > 0 and closes[i] / closes[i - 1] - 1 >= 0.095
              for i in range(max(1, len(closes) - 10), len(closes)))
    ret20 = (closes[-1] / closes[-21] - 1) if len(closes) > 21 else 0.0
    hi60 = max(highs[-60:]) if highs else 0.0
    pos60 = (closes[-1] / hi60 - 1) if hi60 else 0.0
    leader = bool(lim or (ret20 > 0.15 and pos60 >= -0.05))
    tags = []
    if trend:
        tags.append("强趋势")
    if leader:
        tags.append("龙头")
    whys = []
    if trend:
        whys.append("MA20多头排列且在MA60上方")
    if leader:
        whys.append("近10日涨停/20日强于15%贴60日高")
    return {"hit": bool(trend or leader), "tag": "+".join(tags),
            "why": "；".join(whys)}


def guard_at_date(store, secid, date):
    """在**指定日期**（信号日/入场日）切片判定「强趋势 or 龙头」，与回测同式且因果。

    回测（smalltools/bt/t_exit_portfolio_bt.py §193）用的是**信号日**快照判 guard，
    生产无法回溯信号日，故退用最近的因果锚点 = 持仓入场日（entered_date）。
    K线不足 → 保守判不命中（不豁免）。
    """
    if not date or not store:
        return {"hit": False, "tag": "", "why": "无入场日/无行情"}
    snaps = [s for s in ((store.get(secid) or {}).get("snaps") or [])
             if float(s.get("close") or 0) > 0 and str(s.get("date") or "") <= str(date)]
    if len(snaps) < 65:
        return {"hit": False, "tag": "", "why": "入场日前K线不足"}
    closes = [float(s["close"]) for s in snaps]
    highs = [float(s.get("high") or s["close"]) for s in snaps]
    ma20, ma60 = _ma(closes, 20), _ma(closes, 60)
    ma20_prev = _ma(closes[:-5], 20) if len(closes) > 25 else None
    trend = bool(ma20 and ma60 and ma20_prev and closes[-1] > ma20 > ma60 > ma20_prev)
    lim = any(closes[i - 1] > 0 and closes[i] / closes[i - 1] - 1 >= 0.095
              for i in range(max(1, len(closes) - 10), len(closes)))
    ret20 = (closes[-1] / closes[-21] - 1) if len(closes) > 21 else 0.0
    hi60 = max(highs[-60:]) if highs else 0.0
    pos60 = (closes[-1] / hi60 - 1) if hi60 else 0.0
    leader = bool(lim or (ret20 > 0.15 and pos60 >= -0.05))
    tags = []
    if trend:
        tags.append("强趋势")
    if leader:
        tags.append("龙头")
    whys = []
    if trend:
        whys.append("入场日MA20多头排列")
    if leader:
        whys.append("入场日近10日涨停/20日强于15%贴60日高")
    return {"hit": bool(trend or leader), "tag": "+".join(tags),
            "why": "；".join(whys)}


def _limit_guard_mode():
    """T_EXIT_LIMIT_GUARD：涨停/强趋势豁免（2026-12-21 用户确认落地，默认 on）。"""
    return str(os.environ.get("T_EXIT_LIMIT_GUARD", "on")).strip().lower()


def limit_strong_info(store, secid, px=0.0):
    """涨停/强趋势豁免（2026-12-21）：近 5~10 交易日有涨停 + 趋势向上 + 未破 MA10。

    2026-12-21 升级：接 limit_guard 共享层——加四大指数闸门 + 同票豁免次数递减
    （第1次卖1/3、第2次卖1/2、第3次起关闭豁免）。返回 dict 含 hit/base_hit/
    market_ok/market_up/market_note/use_count/level/cap_sell_pct/ma*/lu_low/lu_date/why。
    """
    snaps = [s for s in ((store.get(secid) or {}).get("snaps") or [])
             if float(s.get("close") or 0) > 0]
    try:
        from live import limit_guard as LG
        return LG.evaluate(snaps=snaps, code=secid, px=px, store=store,
                           name=(store.get(secid) or {}).get("name") or "")
    except Exception:
        return {"hit": False, "why": "limit_guard 不可用"}


BRIDGE_MAX_ORDER_AMOUNT = 30000.0   # 与 core/qmt/WBO.py::MAX_ORDER_AMOUNT 同值


def _build_bridge_order(r):
    """计划行 → QMT 文件桥接卖单列表（空列表表示该行不可下单）。

    2026-12-24：WBO 侧有单笔金额上限（默认 3 万），588170 0.92 清仓上限
    246300×0.92≈22.7 万会被 WBO REJECTED；这里按 100 股整数倍拆单，
    每笔金额 ≤ 上限，ID 带 #i/N 后缀保证唯一且不重复报单。
    """
    try:
        if r.get("action") == "ETF_FWD":
            # 低开正T当前仅产出计划/信号；买单→同日卖单闭环执行链路未接前严禁按卖单发出
            return []
        from live import qmt_bridge_order as _QBO
        _kind = "ETF反T" if float(r.get("cur_price") or r.get("price") or 1) < 1 else "个股滚动T"
        qty = int(r.get("sell_qty") or 0)
        price = float(r.get("price") or 0)
        reason = ((("%s|%s|低吸%.3f:" % (_kind, r.get("tag") or "REVT", r.get("buy_price") or 0))
                   if r.get("action") == "ETF_REV" else
                   ("EXIT_CAP|清仓上限:" if r.get("tag") == "EXIT_CAP" else "短T:"))
                  + str(r.get("why") or "")[:20])
        sim = not bool(r.get("live"))
        one = _QBO.build_order(r.get("code"), r.get("name"), "sell", qty, price,
                               reason=reason, sim=sim)
        if not one:
            return []
        one["account"] = str(r.get("account") or "")
        if qty * price <= BRIDGE_MAX_ORDER_AMOUNT:
            return [one]
        lot = max(100, int(BRIDGE_MAX_ORDER_AMOUNT // price // 100 * 100))
        out, left, idx = [], qty, 1
        total = (qty + lot - 1) // lot
        while left > 0:
            part = min(lot, left)
            chunk = dict(one)
            chunk["id"] = "%s#%d/%d" % (one["id"], idx, total)
            chunk["qty"] = part
            chunk["reason"] = "%s#%d/%d" % (reason[:50], idx, total)
            out.append(chunk)
            left -= part
            idx += 1
        return out
    except Exception:  # noqa: BLE001
        return []


def _qmt_position_codes():
    """QMT 已入选股票 code6 集合（真实持仓 + 模拟持仓，单一事实源在 qmt_bridge_order）。

    2026-12-25：holdings.json 同时含 APK 镜像账户（apk精选/中线量化等模拟盘）。
    做T/解套等操作只针对 QMT 已入选的股票（模拟或实盘都行），其他账户仅留本地建议；
    选股（任意周期）不受此限。
    """
    try:
        from live import qmt_bridge_order as _QBO
        return _QBO.qmt_selected_codes()
    except Exception:  # noqa: BLE001
        return set()


def _is_etf(c6):
    """ETF/LOF/基金/债券：不做超短止盈/止损；2026-12-24 起与个股共用 t/rolling_t.py。

    2026-12-08 用户原话：「科创半导体ETF华夏，我感觉没有必要卖出，因为 ETF 我们不是做超短线的，
    我感觉趋势还在」。A 股 ETF 代码：sh 51x/56x/58x/588、sz 15x/16x/18x；可转债 11x/12x。
    """
    if len(c6) != 6:
        return True
    return c6[0] in ("5", "1", "9")


def run(apply=False, live=False, log=print):
    holds = _load(HOLDINGS, [])
    if not isinstance(holds, list):
        holds = []
    secids, costs = [], {}
    for h in holds:
        c6 = str(h.get("code") or "")[-6:]
        if len(c6) != 6:
            continue
        secids.append(_secid_of(c6, h.get("secid") or ""))
    quotes = _price_map(secids)
    px_src = "rt"
    if not quotes:
        quotes = _last_close(secids)
        px_src = "last_close"
    plan, dirty, shadow = [], False, []
    gmode = _guard_mode()
    emode = _exit_mode()
    hgmode = _hold_guard_mode()
    store = {}
    if gmode != "off" or hgmode != "off" or _limit_guard_mode() != "off":
        try:
            from kline.kline_store import load_store_for
            from live import limit_guard as _LG
            need = list(dict.fromkeys(secids + list(_LG.INDEX_CODES)))
            store = load_store_for(need, bars=400) or {}
            try:
                from ingest import dynamic_kline as _DK
                for _sc, _se in (_DK.load_short_store() or {}).items():
                    store.setdefault(_sc, _se)
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001
            store = {}
    for h in holds:
        c6 = str(h.get("code") or "")[-6:]
        if len(c6) != 6:
            continue
        if _locked(h):
            continue
        _qty_all = int(h.get("qty") or 0)
        sec = _secid_of(c6, h.get("secid") or "")
        px = quotes.get(sec) or 0.0
        cost = float(h.get("cost") or h.get("avg") or 0)
        # 2026-12-24 用户口径：逐票清仓上限必须排在 ETF 分支之前——
        # 588170 是 ETF，旧位置会被 `if _is_etf(c6): ... continue` 吞掉，永不触发。
        # 当日只触发一次（exit_cap_done 写回持仓，qmt_live 白名单保留）。
        _cap_qty, _cap_why, _cap_keep = exit_cap_check(
            c6, px, int(h.get("qty") or 0), h.get("can_use"),
            h.get("exit_cap_done"), h.get("exit_cap_keep"), holding=h)
        if _cap_qty > 0:
            h["exit_cap_done"] = time.strftime("%Y-%m-%d")
            h["exit_cap_keep"] = _cap_keep
            dirty = True
            _q_all = int(h.get("qty") or 0)
            plan.append({"code": c6, "name": h.get("name"), "price": px, "cost": cost,
                         "qty": _q_all, "action": "SELL_PARTIAL",
                         "sell_ratio": round(_cap_qty / max(1, _q_all), 3),
                         "sell_qty": _cap_qty, "tag": "EXIT_CAP",
                         "mode": str(h.get("mode") or ""),
                         "live": bool(h.get("live")), "why": _cap_why})
            continue
        if _is_etf(c6):
            # 2026-12-23 用户口径放宽：ETF 不做超短止盈/止损，但允许小仓位滚动反T
            #（高抛→回落接回，REVT 标记保证可买回；价格/数量全由 t/rolling_t.py 算法给出）
            try:
                from t import rolling_t as _ET
                _ep = _ET.plan_t(h)
            except Exception:  # noqa: BLE001
                _ep = None
            if _ep:
                plan.append({"code": c6, "name": h.get("name"), "price": _ep["sell_price"],
                             "cur_price": _ep["price"], "cost": cost, "qty": _qty_all, "action": "ETF_REV",
                             "sell_ratio": round(_ep["qty"] / max(1, _qty_all), 3),
                             "sell_qty": _ep["qty"], "tag": _ep.get("tag") or "REVT",
                             "tier": _ep.get("tier"),
                             "buy_price": _ep["buy_price"], "spread_pct": _ep["spread_pct"],
                             "live": bool(h.get("live")), "why": _ep["why"]})
            else:
                # 2026-12-27：低开<fwd_buy_below 且 2min 斜率确认 → 正T信号（仅计划，不自动报单）
                _fp = None
                try:
                    _fp = _ET.plan_forward_t(h)
                except Exception:  # noqa: BLE001
                    _fp = None
                if _fp:
                    plan.append({"code": c6, "name": h.get("name"), "price": _fp["price"],
                                 "sell_price": _fp["sell_price"], "buy_price": _fp["sell_price"],
                                 "cost": cost, "qty": _qty_all, "action": "ETF_FWD",
                                 "sell_ratio": 0.0, "sell_qty": 0, "fwd_qty": _fp["qty"],
                                 "tag": "FWD_T", "live": bool(h.get("live")),
                                 "why": _fp["why"]})
                else:
                    plan.append({"code": c6, "name": h.get("name"), "price": px, "cost": cost,
                                 "action": "HOLD", "sell_ratio": 0.0, "sell_qty": 0,
                                 "guard": "", "guard_mode": _guard_mode(),
                                 "why": "ETF 滚动反T无触发（价差/次数/时段不满足）"})
            continue
        if px <= 0 or cost <= 0:
            plan.append({"code": c6, "name": h.get("name"), "action": "HOLD",
                         "why": "缺实时价" if px <= 0 else "成本缺失"})
            continue
        # 2026-12-21：逐票操作方式（holdings.json mode）分流——
        # un 解套：不触发短T分档/灾难止损；现价≥成本才清仓（把本收回来）。
        # swing 波段：不走短T止损/分档（波段见顶减仓另由波段规则处理）。
        _mode = str(h.get("mode") or "manual").strip().lower() or "manual"
        if _mode == "manual":
            plan.append({"code": c6, "name": h.get("name"), "price": px, "cost": cost,
                         "qty": _qty_all, "action": "HOLD", "sell_ratio": 0.0,
                         "sell_qty": 0, "mode": "manual",
                         "live": bool(h.get("live")),
                         "why": "手动·不自动交易"})
            continue
        if _mode == "un":
            if px >= cost:
                _sq = int(_qty_all // 100 * 100)
                plan.append({"code": c6, "name": h.get("name"), "price": px, "cost": cost,
                             "qty": _qty_all, "action": "SELL_ALL", "sell_ratio": 1.0,
                             "sell_qty": _sq, "mode": "un",
                             "live": bool(h.get("live")),
                             "why": "解套回本清理 现价%.2f≥成本%.2f" % (px, cost)})
            else:
                plan.append({"code": c6, "name": h.get("name"), "price": px, "cost": cost,
                             "qty": _qty_all, "action": "HOLD", "sell_ratio": 0.0,
                             "sell_qty": 0, "mode": "un",
                             "live": bool(h.get("live")),
                             "why": "解套·未回本（距回本+%.1f%%），不做短T止损"
                                    % ((cost / px - 1) * 100)})
            continue
        if _mode == "swing":
            plan.append({"code": c6, "name": h.get("name"), "price": px, "cost": cost,
                         "qty": _qty_all, "action": "HOLD", "sell_ratio": 0.0,
                         "sell_qty": 0, "mode": "swing",
                         "live": bool(h.get("live")),
                         "why": "波段·不走短T止损/分档"})
            continue
        stage = _stage(h)
        peak = float(h.get("wave_peak") or 0) or px
        new_peak = max(peak, px)
        if new_peak != peak:
            h["wave_peak"] = new_peak
            dirty = True
        if emode == "hold5" and not (h.get("entered_date") or _entered_days(h.get("note"), "")):
            # 入场日缺失（QMT positions_export 不带开仓日）→ 以首次见到该持仓的日期起算，
            # 写回 _holdings.json，之后每轮都按真实持有交易日推进。
            h["entered_date"] = time.strftime("%Y-%m-%d")
            dirty = True
        g = guard_of(store, sec, px) if (gmode != "off" and store) else {"hit": False, "tag": ""}
        use_guard = bool(g.get("hit")) and gmode == "on"
        _days = _entered_days(h.get("note"), h.get("entered_date"))
        _target = 10 if use_guard else 5
        _act_h, _why_h = ("", "")
        if _days is not None:
            _act_h, _r_h, _why_h = decide_hold(px, cost, _days, _target, guard=use_guard)
        _act_p, _r_p, _why_p = decide(px, cost, stage, new_peak, guard=use_guard)
        if emode == "hold5":
            if _days is None:                       # 没有入场日 → 退回分档，避免永不卖出
                act, ratio, why = _act_p, _r_p, _why_p
            else:
                act, ratio, why = _act_h, _r_h, _why_h
        else:
            act, ratio, why = _act_p, _r_p, _why_p

        # ── P5 守护臂（手册 §193.6）────────────────────────────────────────
        # 入场日命中「强趋势/龙头」→ 止损放宽 -9% + 持有 15 日。
        # report 态（默认）：只算不动 —— 决策仍按 hold5（-6%/5 日），
        #   但把「守护臂会怎么判」写进计划，供前向样本积累。
        hg = {"hit": False, "tag": "", "why": ""}
        if emode == "hold5" and hgmode != "off" and store:
            hg = guard_at_date(store, sec, h.get("entered_date") or "")
        hg_hit = bool(hg.get("hit"))
        hg_apply = hg_hit and hgmode == "on"
        _hg_target = HOLD_TARGET_GUARD if hg_apply else _target
        _hg_stop = HOLD_STOP_GUARD if hg_apply else HOLD_STOP
        _act_hg = _why_hg = ""
        if hg_apply and _days is not None:
            _act_hg, _r_hg, _why_hg = decide_hold(px, cost, _days, _hg_target,
                                                   guard=True, stop=_hg_stop)
        elif hg_hit and _days is not None:
            # report：也算一遍守护臂的判定，只记录不改动作
            _act_hg, _r_hg, _why_hg = decide_hold(px, cost, _days, HOLD_TARGET_GUARD,
                                                   guard=True, stop=HOLD_STOP_GUARD)
        if hg_apply and _act_hg:
            act, ratio, why = _act_hg, _r_hg, _why_hg
        # ── 2026-12-21 涨停/强趋势豁免（用户确认落地）────────────────────
        # 近5~10交易日有涨停 + MA5>MA10>MA20 且 MA20 上行 + 未破 MA10：
        # 不触发灾难止损/二档全清；破 MA10 或跌破涨停日低点 → 移动止盈清仓；
        # 浮盈≥15% 只减 1/3 留底仓。
        lg = {"hit": False, "why": ""}
        if _limit_guard_mode() != "off" and store:
            lg = limit_strong_info(store, sec, px)
        if lg.get("hit"):
            _ma10 = float(lg.get("ma10") or 0)
            _lulow = float(lg.get("lu_low") or 0)
            _chg = (px / cost - 1.0) if cost else 0.0
            _cap = float(lg.get("cap_sell_pct") or STEP)
            _lvl = str(lg.get("level") or "首次豁免")
            _lg_used = False
            if (_ma10 > 0 and px < _ma10 * 0.99) or (_lulow > 0 and px < _lulow * 0.99):
                act, ratio, why = ("SELL_ALL", 1.0,
                                   "涨停强趋势·破位移动止盈(MA10 %.2f/涨停低 %.2f 现价%.2f)"
                                   % (_ma10, _lulow, px))
            elif _chg >= 0.15 and stage < 1:
                act, ratio, why = ("SELL_PARTIAL", _cap,
                                   "涨停强趋势·%s 高抛只减%.0f%%留%.0f%%(浮盈%.1f%%)"
                                   % (_lvl, _cap * 100, (1 - _cap) * 100, _chg * 100))
                _lg_used = True
            else:
                act, ratio, why = ("HOLD", 0.0,
                                   "涨停强趋势·%s 持有(移动止盈MA10 %.2f/涨停低 %.2f)"
                                   % (_lvl, _ma10, _lulow))
                _lg_used = True
            if _lg_used:
                try:
                    from live import limit_guard as _LG
                    _LG.record_use(sec, lg.get("lu_date"),
                                   time.strftime("%Y-%m-%d"), act)
                except Exception:
                    pass
        # 2026-12-24 用户口径：mode=tt 持仓若买卖评估已判「走势走坏」且仍有浮盈（曾≥5%），
        # 按 MACD/KDJ/OBV/BOLL/BBI 确认后提前卖出大部分（不等 hold5 到期，也不被小仓位滚动反T顶掉）。
        if (_mode == "tt" and act == "HOLD" and store
                and not bool(h.get("trend_reduced"))):
            _tb_snaps = [x for x in ((store.get(sec) or {}).get("snaps") or [])
                         if float(x.get("close") or 0) > 0]
            _tb_hit, _tb_ratio, _tb_why = trend_break_reduce(
                px, cost, _tb_snaps, peak_px=float(h.get("wave_peak") or 0) or new_peak)
            if _tb_hit and not lg.get("hit"):
                act, ratio, why = "SELL_PARTIAL", _tb_ratio, _tb_why
                if str(h.get("account") or "") == "qmt_live":
                    h["trend_reduced"] = time.strftime("%Y-%m-%d")
                    dirty = True
        # 模拟期双轨记录：同一只持仓同时算 hold5 与 partial 的决策，落影子台账供事后比优劣
        shadow.append({"code": c6, "name": h.get("name"), "px": px, "cost": cost,
                       "days": _days, "guard": g.get("tag") if g.get("hit") else "",
                       "hold5": _act_h or "NA", "hold5_why": _why_h,
                       "p5_guard": _act_hg or "NA", "p5_why": _why_hg,
                       "p5_hit": hg_hit, "p5_applied": hg_apply,
                       "limit_guard": lg.get("hit", False),
                       "limit_why": lg.get("why", ""),
                       "limit_ma10": lg.get("ma10"),
                       "limit_lu_low": lg.get("lu_low"),
                       "limit_use_count": lg.get("use_count"),
                       "limit_level": lg.get("level"),
                       "limit_market": lg.get("market_note"),
                       "partial": _act_p, "partial_why": _why_p,
                       "used": emode, "ts": time.strftime("%Y-%m-%d %H:%M:%S")})
        # 2026-12-23 用户定稿：mode=tt 的个股与 ETF 统一走专属参数库 + 小仓位滚动反T
        #（风控优先：仅在旧逻辑判 HOLD 且未命中已启用的灾难止损时接管；止损/涨停破位不覆盖）
        if _mode == "tt" and act == "HOLD" and not (g.get("hit") and gmode == "on"):
            try:
                from t import rolling_t as _ET
                _ep = _ET.plan_t(h)
            except Exception:  # noqa: BLE001
                _ep = None
            if _ep:
                _qty_all = int(h.get("qty") or 0)
                plan.append({"code": c6, "name": h.get("name"), "price": _ep["sell_price"],
                             "sell_price": _ep["sell_price"], "fwd_qty": _ep["qty"],
                             "cur_price": _ep["price"], "cost": cost, "qty": _qty_all,
                             "sell_ratio": round(_ep["qty"] / max(1, _qty_all), 3),
                             "sell_qty": _ep["qty"], "action": "ETF_REV",
                             "tag": _ep.get("tag") or "REVT", "tier": _ep.get("tier"),
                             "buy_price": _ep["buy_price"], "spread_pct": _ep["spread_pct"],
                             "live": bool(h.get("live")), "why": _ep["why"]})
                continue
        qty = int(h.get("qty") or 0)
        plan.append({"code": c6, "name": h.get("name"), "price": px, "cost": cost,
                     "qty": qty, "stage": stage, "action": act,
                     "sell_ratio": round(ratio, 3),
                     "sell_qty": (int(qty * ratio // 100) * 100 if act != "HOLD" else 0),
                     "guard": g.get("tag") if g.get("hit") else "",
                     "guard_mode": gmode, "exit_mode": emode,
                     "hold_guard": hg.get("tag") if hg_hit else "",
                     "hold_guard_mode": hgmode,
                     "hold_guard_applied": hg_apply,
                     "hold_guard_action": _act_hg or "",
                     "hold_guard_why": _why_hg or "",
                     "limit_guard_hit": bool(lg.get("hit")),
                     "limit_guard_why": lg.get("why", ""),
                     "limit_ma10": lg.get("ma10"),
                     "limit_lu_low": lg.get("lu_low"),
                     "limit_use_count": lg.get("use_count"),
                     "limit_level": lg.get("level"),
                     "limit_market": lg.get("market_note"),
                     "live": bool(h.get("live")),
                     "why": why})
        if act != "HOLD":
            # 2026-12-25：只有 QMT 实盘持仓会真正下单；镜像/模拟账户只出建议，
            # 不写 wave_sold_ratio（否则「建议」被记成已卖，后续不再提示）
            if str(h.get("account") or "") == "qmt_live":
                new_stage = 2 if act == "SELL_ALL" else stage + 1
                h["wave_sold_ratio"] = min(1.0, round((2 if new_stage >= 2 else new_stage) * STEP, 3))
                if act == "SELL_ALL":
                    h["wave_sold_ratio"] = 1.0
                dirty = True
    # 2026-12-25：计划行统一带 account（holdings.json 混装 qmt_live 与 APK 镜像账户），
    # 后续只放行 qmt_live，镜像账户一律仅记录本地建议。
    _acct_by_code = {str(x.get("code") or "")[-6:]: str(x.get("account") or "")
                     for x in holds if isinstance(x, dict)}
    for _r in plan:
        _r.setdefault("account", _acct_by_code.get(str(_r.get("code") or "")[-6:], ""))
    _shadow_append(shadow)
    _dump(PLAN, {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "price_src": px_src,
                 "guard_mode": gmode, "hold_guard_mode": hgmode,
                 "rules": {"take1": TAKE1, "take2": TAKE2, "stop": STOP, "trail": TRAIL,
                           "guard_act": GUARD_ACT, "guard_trail": GUARD_TRAIL,
                           "hold_stop": HOLD_STOP, "hold_target": 5,
                           "hold_guard_stop": HOLD_STOP_GUARD,
                           "hold_guard_target": HOLD_TARGET_GUARD},
                 "rows": plan})
    log("=== 短T出场计划（%s，价格源=%s，模式=%s，防误卖=%s，持有守护=%s）===" % (
        time.strftime("%H:%M:%S"), px_src, emode, gmode, hgmode))
    for r in plan:
        tail = ("  🐲%s%s" % (r["guard"], "" if r.get("guard_mode") == "on" else "(report)")
                ) if r.get("guard") else ""
        hg_tail = ""
        if r.get("hold_guard"):
            hg_tail = ("  🐉%s[%s]" % (r["hold_guard"],
                                       "已应用" if r.get("hold_guard_applied") else "report"))
        log("  %-8s %-6s %s%s%s%s" % (r["code"], r.get("name") or "",
                                     r["action"], (" " + r["why"]) if r.get("why") else "",
                                     tail, hg_tail))
    todo = [r for r in plan if r["action"] != "HOLD" and r.get("sell_qty", 0) > 0]
    _todo_n0 = len(todo)
    if todo and apply:
        # 2026-12-25 用户定稿：所有账户都执行做T/解套/波段（本地留痕），
        # 但只把 qmt_live 账户的策略信号推送到 QMT；WBO.py 不添加任何业务限制。
        can_push_qmt = lambda r: str(r.get("account") or "") == "qmt_live"
        advice = [r for r in todo if not can_push_qmt(r)]
        if advice:
            try:
                from live import qmt_bridge_order as _QBO
                advice_rows = []
                for r in advice:
                    advice_rows.extend(_build_bridge_order(r) or [])
                if advice_rows:
                    _QBO.record_local_only(advice_rows, "短T出场·非QMT账户本地执行")
            except Exception:  # noqa: BLE001
                pass
            for r in advice:
                log("  · 本地执行（非 QMT 账户，不推 QMT，已留痕）：%s %s %s %s股 account=%s"
                    % (r.get("code"), r.get("name") or "", r.get("action"),
                       r.get("sell_qty"), r.get("account") or "-"))
            todo = [r for r in todo if can_push_qmt(r)]
    if not todo:
        if _todo_n0 and apply:
            log("  无可向 QMT 推送的卖单（非 QMT 账户已本地执行并留痕）")
        else:
            log("  无触发；仅更新 wave_peak")
    if dirty:
        _dump(HOLDINGS, holds)
    if not apply:
        log("  DRY：计划已写 %s，未下单（加 --apply 才走网关）" % PLAN)
        return plan
    if todo:
        # 2026-12-16 用户口径修复：卖点信号 → 执行这一段不许静默断掉。
        # 原来只走 trade_gateway（PC 直连 xtquant），实测本机极简版没开 xtquantservice
        # → connect() 返回 -1 → 整批卖单丢失（报错文案还误导成「客户端需已登录」，
        #     但用户当天确实一直登录）。
        # 现在改成三段式：①**文件桥接**（正规通道：写 orders.json → QMT 内置策略 passorder）
        #   ②桥接失败 → 落盘待补单 + 告警（绝不下单蒸发）
        #   ③PC 直连作为最后兜底（xttrader 可用时才走）
        _orders = []
        for r in todo:
            _orders.extend(_build_bridge_order(r) or [])
        if _orders:
            try:
                from live import qmt_bridge_order as _QBO
                _res = _QBO.submit_sell_orders(_orders, reason="短T出场")
                if _res.get("ok"):
                    log("  已提交 %d 笔卖出 → 文件桥接 orders.json（等 QMT 策略报单）" %
                        _res.get("submitted", 0))
                    if _res.get("reasons"):
                        for _rs in _res["reasons"]:
                            log("    ⚠ %s" % _rs)
                else:
                    log("  ⚠ 卖单未进入 QMT 通道，已落盘待补单 %d 笔 → %s" % (
                        _res.get("pending", len(_orders)), PENDING_ORDERS))
                    for _rs in _res.get("reasons") or []:
                        log("    · %s" % _rs)
            except Exception as e:  # noqa: BLE001
                log("  ⚠ 文件桥接异常（%s），卖单转 PC 直连兜底" % str(e)[:120])
                _orders = []
        if not _orders:
            # 2026-12-29：PC 直连兜底同样必须过下单闸（大幅减仓→通知人工、
            # 整仓保护、磨底脉冲），不能绕开 t_order_gate 直接卖整仓。
            try:
                from t import t_order_gate as _GATE
                _chk_rows = [{"code": r["code"], "side": "sell", "qty": r.get("sell_qty") or 0,
                              "price": r.get("price") or 0, "reason": str(r.get("why") or "")}
                             for r in todo]
                _gw_rows, _gw_blk = _GATE.filter_orders(_chk_rows, reason="短T出场·PC直连兜底")
                for _b in _gw_blk:
                    log("  ⚠ PC直连兜底下单闸拦截：%s" % _b["block_reason"])
                todo = [r for r, o in zip(todo, _chk_rows) if o in _gw_rows]
            except Exception as e:  # noqa: BLE001
                log("  ⚠ 下单闸异常，PC直连兜底保守跳过：%s" % str(e)[:120])
                todo = []
            if not todo:
                return plan
            # 兜底：PC 直连（xttrader）。失败也要落盘待补单，不能让卖点蒸发。
            try:
                from trade.trade_gateway import Order, build as build_gateway
                gw = build_gateway("qmt", dry_run=not live)
                orders = [Order("sh" + r["code"] if r["code"][0] in "69" else "sz" + r["code"],
                                "sell", r["sell_qty"], r["price"],
                                reason="短T出场:" + r["why"][:20]) for r in todo]
                gw.place(orders, reason="短T分批兑现/止损")
                log("  已提交 %d 笔卖出（live=%s，PC 直连通道）" % (len(orders), live))
            except Exception as e:  # noqa: BLE001
                log("  下单失败：%s" % str(e)[:200])
                try:
                    from live import qmt_bridge_order as _QBO
                    _fo = []
                    for r in todo:
                        _fo.extend(_build_bridge_order(r) or [])
                    if _fo:
                        _QBO.submit_sell_orders(_fo, reason="短T出场")
                        log("  → 已落盘待补单 %d 笔 → %s" % (len(_fo), PENDING_ORDERS))
                except Exception as e2:  # noqa: BLE001
                    log("  ⚠ 待补单落盘也失败：%s" % str(e2)[:120])
    return plan


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="短线分批兑现+浮动止盈+硬止损")
    ap.add_argument("--apply", action="store_true", help="走 trade_gateway 下单")
    ap.add_argument("--live", action="store_true", help="TRADE_LIVE=1 时真实卖出")
    ap.add_argument("--shadow", action="store_true", help="只看 hold5 vs partial 双轨模拟对比")
    a = ap.parse_args()
    if a.shadow:
        shadow_report()
    else:
        run(apply=a.apply, live=a.live)
