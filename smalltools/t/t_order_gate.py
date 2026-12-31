# -*- coding: utf-8 -*-
"""QMT 下单前「用户价格条件」统一拦截闸（2026-12-28 §275）。

口径（用户确认）：
  · **信号照发**：无论用户设了最低卖价/最高买价，策略信号都照常生成并推送 APK；
  · **下单前拦截**：只有真正要写 QMT orders.json / 生成订单之前，才检查用户条件决定
    是否放行；被拦截的单记入 data/records/t_order_gate.json（不进 QMT、不进本地留痕）。

价格条件（存在 data/t_stock_profiles.json，单一事实源 stock_t_profile.DEFAULTS）：
  · min_sell_price  ：最低卖出价，卖单 price < 此值 → 拦截
  · max_buy_price   ：最高买入价，买单 price > 此值 → 拦截
  · buyback_target_price / fwd_buy_below 只影响策略建议，不作为下单硬闸
    （fwd_buy_below 是「低开多少触发正T」的策略条件，非成交价上限）。
"""
import io
import json
import os
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in __import__("sys").path:
        __import__("sys").path.insert(0, _p)

GATE_LOG = os.path.join(ROOT, "data", "records", "t_order_gate.json")
HOLDINGS = os.path.join(ROOT, "data", "holdings.json")
EXPORT_ORDERS = os.path.join(ROOT, "data", "qmt_bridge", "orders_export.json")
NOTIFY_DEDUP = os.path.join(ROOT, "data", "records", "t_reduce_notify.json")
VOLUME_STATS = os.path.join(ROOT, "data", "stats_archive", "etf_volume_regime_stats.json")
PREMIUM_BLOCK_PCT = 0.5       # 2026-12-29 定稿：v4 §0 溢价 >0.5% 禁止追买（ETF iOPV 口径，不选 0.8%）
T_SELL_MAX_RATIO = 0.90       # 单笔做T卖单严禁接近/达到整仓（磨底阶段保护）
REDUCE_NOTIFY_RATIO = 0.30    # 2026-12-29：单笔/当日累计卖出 ≥ 持仓 30% → 不自动下单，发通知人工操作
PULSE_MIN_SPREAD_PCT = 0.80   # 磨底低频脉冲：卖价相对现价 <0.8% 不挂小差价单
PULSE_MAX_ACTIVE_SELL = 1     # 同票日内在挂卖单上限（超过不再新挂）
NOTIFY_DEDUP_SEC = 600        # 同一票大幅减仓通知 10 分钟去重
# 与 qmt_order_monitor.ACTIVE_STATUS/TERMINAL_STATUS 同源（53=部撤属终态，55=部成待撤属在途）
_ACTIVE_STATUS = {"48", "49", "50", "51", "52", "55", "未报", "待报", "已报", "已报待撤", "部成待撤", "部成"}
MAX_KEEP = 500
_RT_CACHE = {"ts": 0.0, "data": {}}


def _load(p, default=None):
    try:
        with io.open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _dump(p, obj):
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with io.open(p, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
    except Exception:  # noqa: BLE001
        pass


QMT_HOLDING_DAILY = os.path.join(ROOT, "data", "holdings_daily_latest.json")


def _holding_qty(c6):
    """持仓股数：优先 data/holdings.json（QMT 同步持仓），缺失回落 QMT 持仓日报。

    2026-12-29：PC 手工台账清除后 holdings.json 可能为空，但 588170 等 QMT 真实
    持仓仍在 holdings_daily_latest.json（QMT实盘·银泰证券 行），必须兜底，否则
    30% 大幅减仓保护与整仓卖出保护会静默失效。
    """
    for h in (_load(HOLDINGS, []) or []):
        if str(h.get("code") or "")[-6:] == c6:
            return int(h.get("qty") or 0)
    try:
        doc = _load(QMT_HOLDING_DAILY, {}) or {}
        hdr = [str(x) for x in (doc.get("header") or [])]
        ia = hdr.index("账户") if "账户" in hdr else 0
        ic = hdr.index("代码") if "代码" in hdr else 2
        iq = hdr.index("数量") if "数量" in hdr else 3
        for row in (doc.get("rows") or []):
            if "QMT" not in str(row[ia] if ia < len(row) else ""):
                continue
            if str(row[ic] if ic < len(row) else "")[-6:] == c6:
                return int(_f(row[iq] if iq < len(row) else 0))
    except Exception:  # noqa: BLE001
        pass
    return 0


def _premium_pct(c6, quote=None):
    """ETF 实时溢价率 %；15 秒短缓存避免逐单联网。"""
    q = quote or {}
    if not q:
        now = time.time()
        if now - float(_RT_CACHE.get("ts") or 0) < 15:
            q = _RT_CACHE["data"].get(c6) or {}
        else:
            try:
                from market.rt_quote import rt_quote
                full = ("sh" if c6[0] in "569" else ("bj" if c6[0] in "48" else "sz")) + c6
                q = (rt_quote([full]) or {}).get(full) or {}
                _RT_CACHE["ts"] = now
                _RT_CACHE["data"].setdefault(c6, {})
                _RT_CACHE["data"][c6] = q
            except Exception:  # noqa: BLE001
                q = {}
    p = _f(q.get("premium_pct"))
    if p == 0 and _f(q.get("iopv")) > 0 and _f(q.get("price")) > 0:
        p = (_f(q["price"]) / _f(q["iopv"]) - 1) * 100
    return p


def _f(v, default=0.0):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return default


def _cur_price(c6, quote=None):
    """现价（下单前读实时缓存，15 秒短缓存避免逐单联网）。"""
    q = quote or {}
    if not q:
        now = time.time()
        if now - float(_RT_CACHE.get("ts") or 0) < 15:
            q = _RT_CACHE["data"].get(c6) or {}
        else:
            try:
                from market.rt_quote import rt_quote
                full = ("sh" if c6[0] in "569" else ("bj" if c6[0] in "48" else "sz")) + c6
                q = (rt_quote([full]) or {}).get(full) or {}
                _RT_CACHE["ts"] = now
                _RT_CACHE["data"].setdefault(c6, {})
                _RT_CACHE["data"][c6] = q
            except Exception:  # noqa: BLE001
                q = {}
    return _f(q.get("price") or q.get("cur_price"))


def _export_orders():
    doc = _load(EXPORT_ORDERS, {}) or {}
    rows = doc.get("orders") if isinstance(doc, dict) else doc
    return rows if isinstance(rows, list) else []


def _is_active_sell(row):
    st = str(row.get("status") if row.get("status") is not None else
             row.get("status_msg") or "").strip()
    return (str(row.get("side") or "").lower() == "sell"
            and (st in _ACTIVE_STATUS or st == ""))


def _active_sell_count(c6):
    """同票当前在挂卖单数（orders_export 状态 50 已报等）。"""
    return sum(1 for r in _export_orders()
               if c6 in str(r.get("code") or "")[-6:] and _is_active_sell(r))


def _today_sold_qty(c6):
    """同票当日**实际成交**的卖出股数（不含已撤/未成交挂单，避免虚增减仓比例）。

    orders_export.json 为 QMT 当日委托快照，time 只有 HHMMSS 无日期；
    仅计 status=56 已成 或 traded>0 的部成，未成交(status=50 已报)不计。
    """
    today = time.strftime("%Y%m%d")
    n = 0
    for r in _export_orders():
        if c6 not in str(r.get("code") or "")[-6:]:
            continue
        if str(r.get("side") or "").lower() != "sell":
            continue
        d = str(r.get("date") or r.get("trading_day") or r.get("ts") or "")
        if d and (today not in d.replace("-", "") and today[:8] not in d.replace("-", "")):
            continue
        st = str(r.get("status") if r.get("status") is not None else "").strip()
        traded = int(_f(r.get("traded")))
        if st in ("56", "已成"):
            n += traded or int(_f(r.get("qty")))
        elif traded > 0:
            n += traded
    return n


def _hold_name(c6):
    for h in (_load(HOLDINGS, []) or []):
        if str(h.get("code") or "")[-6:] == c6:
            return str(h.get("name") or c6)
    return c6


def _notify_large_reduce(c6, hold, qty, today_sold, cur, reason):
    """大幅减仓不下单，发通知让客户人工确认/操作（10 分钟同票去重）。"""
    try:
        doc = _load(NOTIFY_DEDUP, {}) or {}
        last = float(doc.get(c6) or 0)
        now = time.time()
        if now - last < NOTIFY_DEDUP_SEC:
            return False
        doc[c6] = now
        _dump(NOTIFY_DEDUP, doc)
        ratio = qty / max(1, hold) * 100
        total_ratio = (qty + today_sold) / max(1, hold) * 100
        title = "⚠ 大幅减仓需人工确认 %s %s" % (c6, _hold_name(c6))
        content = (
            "系统在下单前拦截了本笔大幅减仓，未自动下单，请人工在 QMT 确认是否操作。\n"
            "代码：%s %s\n持仓：%d 股｜本笔：%d 股（%.1f%%）｜当日累计卖：%d 股（%.1f%%）\n"
            "现价：%.3f｜触发原因：%s\n"
            "阈值：单笔或当日累计卖出 ≥ 持仓 %.0f%% 即改为人工通知（磨底保护）。"
            % (c6, _hold_name(c6), hold, qty, ratio, today_sold + qty,
               total_ratio, cur, str(reason or "")[:120], REDUCE_NOTIFY_RATIO * 100))
        from push import push_channel as PC
        PC._record_notify(title, content, "signal")
        try:
            PC.push(title, content, PC.load_notify_cfg(), kind="signal", force=True)
        except Exception:  # noqa: BLE001
            pass
        return True
    except Exception:  # noqa: BLE001
        return False


def regime_of(code="sh000001"):
    """读动态量能/地量/冰点沸点统计（由 market.etf_volume_regime_stats.py 刷新）。"""
    doc = _load(VOLUME_STATS, {}) or {}
    return (doc.get("current") or {}).get(code) or {}


def is_bottom_grind():
    """是否处于磨底地量 / 量价冰点（动态口径，不写死绝对成交额）。"""
    sh = str(regime_of("sh000001").get("regime") or "")
    kc = str(regime_of("sh000688").get("regime") or "")
    return ("磨底地量" in sh or "冰点" in sh or "冰点" in kc or "磨底地量" in kc)


def chase_buy_allowed(now_hms=None):
    """早盘/尾盘追高买回豁免判定。

    用户口径（2026-12-29）：早盘与尾盘尽量不要追高；仅当
      ① 竞价确定龙头（`CHASE_LEADER=1` 或订单理由含「竞价龙头」）、
      ② 牛市/右侧启动确认（上证站上 MA20 且 MA20 上行 + 近5日 ≥+1.5%）、
      ③ 次日高开概率预测 >55%
    才允许追高买回；磨底地量/冰点默认禁追高。
    """
    hms = str(now_hms or time.strftime("%H:%M"))
    if not (("09:30" <= hms <= "10:00") or ("14:30" <= hms <= "15:00")):
        return True, "非早/尾盘追高窗口"
    try:
        from t import stock_t_profile as STP
        pred = STP.predict_next_open() or {}
        if float(pred.get("p_up") or 0) > 55:
            return True, "次日高开概率 %.1f%% > 55%%" % float(pred["p_up"])
    except Exception:  # noqa: BLE001
        pass
    try:
        from kline import kline_store as KS
        sh = KS.load_store_for(["sh000001"]).get("sh000001") or {}
        snaps = sh.get("snaps") or []
        if len(snaps) >= 26:
            cl = [float(r.get("close") or 0) for r in snaps]
            ma20, ma20_5 = sum(cl[-20:]) / 20, sum(cl[-25:-5]) / 20
            chg5 = (cl[-1] / cl[-6] - 1) * 100
            if cl[-1] > ma20 and ma20 > ma20_5 and chg5 >= 1.5:
                return True, "右侧启动确认（上证站上上行MA20且5日%+.1f%%）" % chg5
    except Exception:  # noqa: BLE001
        pass
    if os.environ.get("CHASE_LEADER") == "1":
        return True, "竞价龙头豁免(CHASE_LEADER=1)"
    return False, "早/尾盘不追高（%s，未满足龙头/右侧启动/高开>55%%豁免）" % (
        "磨底地量/冰点" if is_bottom_grind() else "震荡未确认")


def check(order, profile=None, quote=None):
    """返回 (allow: bool, reason: str, gate: dict)。"""
    o = order or {}
    side = str(o.get("side") or o.get("action") or "").lower()
    raw_code = str(o.get("code") or o.get("qmt_code") or "").strip()
    # 兼容 588170 / 588170.SH / sh588170 / stock_600000（原 split("_")[0] 会把 stock_600000 截成 "stock"）
    _digits = "".join(ch for ch in raw_code if ch.isdigit())
    c6 = _digits[-6:] if len(_digits) >= 6 else raw_code[-6:]
    try:
        px = float(o.get("price") or 0)
    except (TypeError, ValueError):
        px = 0.0
    try:
        qty = int(o.get("qty") or 0)
    except (TypeError, ValueError):
        qty = 0
    if profile is None:
        try:
            from t import stock_t_profile as STP
            profile = STP.profile(c6) if c6 else {}
        except Exception:  # noqa: BLE001
            profile = {}
    profile = profile or {}
    # 2026-12-29 修：原先用 reason 里的「反T」判卖，导致「反T回补/反T追回」买单
    # 被误判成卖单、误触发大幅减仓通知。优先以显式 side/action 判定，仅缺省时才看 reason。
    _rtext0 = str(o.get("reason") or "")
    is_sell = ("sell" in side) or ("rts" in side)
    is_buy = ("buy" in side) or ("tbuy" in side)
    if not (is_sell or is_buy):
        is_sell = any(k in _rtext0 for k in ("反T", "高抛", "卖出"))
        is_buy = any(k in _rtext0 for k in ("正T", "低吸", "买入"))
    premium = _premium_pct(c6, quote) if (c6 and is_buy) else 0.0
    # 2026-12-29 修：买卖两侧都要读现价；原先仅卖单读 cur，导致买单「早尾盘追高闸」
    # 因 cur=0 永不触发（死代码）。
    cur = _cur_price(c6, quote) if c6 else 0.0
    spread = (px / cur - 1) * 100 if (cur > 0 and px > 0) else 0.0
    today_sold = _today_sold_qty(c6) if (c6 and is_sell) else 0
    active_sells = _active_sell_count(c6) if (c6 and is_sell) else 0
    gate = {"code": c6, "side": side, "price": px, "qty": qty,
            "cur_price": cur, "spread_pct": round(spread, 3),
            "today_sold": today_sold, "active_sells": active_sells,
            "min_sell_price": profile.get("min_sell_price"),
            "max_buy_price": profile.get("max_buy_price"),
            "premium_pct": round(premium, 3) if premium else 0.0}
    # 2026-12-30：人工单与策略单归属分离，但在途敞口统一聚合（盘前额度不退让）
    try:
        from qmt import inflight_exposure as IE
        infl = (IE.snapshot([c6]) or {}).get(c6) or {}
        gate["inflight"] = {k: infl.get(k, 0) for k in
                            ("active_buy", "active_sell", "inflight_qty")}
        gate["inflight"]["by_owner"] = infl.get("by_owner") or {"STRATEGY": 0, "MANUAL": 0}
        gate["inflight"]["by_state"] = infl.get("by_state") or {}
        # 2026-12-30：人工 + 策略统一限额池**强制执行**（不再只披露）
        _ist = gate["inflight"]["by_state"]
        _unc = int(_ist.get("UNCERTAIN") or 0)
        if _unc > 0:
            return False, ("统一在途敞口不确定：UNCERTAIN %d 股（桥/券商回报未确认，含人工+策略）"
                           "→ 自动单 fail-closed 拦截，待人工核对" % _unc), gate
        _act_sell, _act_buy = int(gate["inflight"]["active_sell"]), int(gate["inflight"]["active_buy"])
        if is_sell and c6 and _act_sell + qty > _holding_qty(c6):
            return False, ("统一在途敞口：在途卖(人工+策略) %d + 本笔 %d > 持仓 %d → 拦截重复卖出"
                           % (_act_sell, qty, _holding_qty(c6))), gate
        if is_buy and c6:
            _buy_cap = max(40000, int(_holding_qty(c6) * 0.2))
            if _act_buy + qty > _buy_cap:
                return False, ("统一在途敞口：在途买(人工+策略) %d + 本笔 %d > 上限 %d → 拦截重复买入"
                               % (_act_buy, qty, _buy_cap)), gate
    except Exception:  # noqa: BLE001
        pass
    # 2026-12-30：人工下跌中暂时防守减仓 → 自动算法不得抢回，基准持仓参数不变
    try:
        from t import manual_intent as _MI
        _mi = _MI.active(c6) if c6 else None
        gate["manual_intent"] = _mi or {}
        if is_buy and _mi and "MANUAL_INTENT_REBUY" not in str(o.get("reason") or "").upper():
            if _mi.get("mode") == "overnight_reverse_t":
                trig = float(_mi.get("buyback_price") or 0)
                if trig > 0 and px > trig:
                    return False, ("隔日反T不追高买回：买价 %.3f > 触发价 %.3f（已卖%d股）"
                                   % (px, trig, int(_mi.get("net_sell") or 0))), gate
            else:
                return False, ("人工暂时防守减仓（今日净卖%d股/原持仓%.1f%%）：总持仓基准仍按统计，"
                               "自动买单不抢回；待低位/趋势确认或显式解除意图后再低吸"
                               % (_mi.get("net_sell") or 0, float(_mi.get("pct_of_prior") or 0))), gate
    except Exception:  # noqa: BLE001
        pass
    # 2026-12-30：人工撤销策略单并加价接管后，10 分钟内抑制自动重挂同票同向单
    try:
        from qmt import manual_takeover as _MT
        _tko = _MT.active(c6, side) if c6 else []
        if _tko:
            _e = _tko[-1]
            return False, ("人工接管抑制：用户已撤销策略单（%s %.3f，request_id=%s）并自行加价卖出，"
                           "自动重挂抑制 %d 秒内不动作"
                           % (_e.get("side"), float(_e.get("price") or 0),
                              _e.get("request_id") or "-", int(_e.get("ttl") or 600))), gate
    except Exception:  # noqa: BLE001
        pass
    # 2026-12-29 定稿：v4 §0 溢价 >0.5% 禁止追买（只拦买入，不改信号；不采用 0.8%）
    if is_buy and premium > PREMIUM_BLOCK_PCT:
        return False, ("ETF 溢价 %+.2f%% > %.1f%% → 禁止追买下单前拦截"
                       % (premium, PREMIUM_BLOCK_PCT)), gate
    # 2026-12-29 大盘 > 板块 > 个股：板块 trend=down 禁止买单（正T低吸/反T买回），
    # 只放行反T高抛减仓方向，避免板块下行时低吸接飞刀。
    if is_buy and c6:
        try:
            from t import t_sector_gate as TSG
            _sg = TSG.gate(c6, prefer="BUY")
            gate["sector"] = _sg["sector"]
            gate["sector_trend"] = _sg["trend"]
            if not _sg.get("allow_buy", True):
                return False, ("板块层闸：%s" % _sg["reason"]), gate
        except Exception:  # noqa: BLE001
            pass
    _rtext = str(o.get("reason") or "") + str(o.get("remark") or "")
    # 2026-12-29 早盘规则：10:00 前**追高买单**多为主力试盘、难持续，尽量 10 点后再参与；
    # 低吸买单（price <= 现价）正常放行，不受此闸影响。
    _hms = time.strftime("%H:%M")
    if (is_buy and "0930" <= _hms.replace(":", "") < "1000"
            and not (cur > 0 and px < cur)
            and "竞价龙头" not in _rtext and os.environ.get("CHASE_LEADER") != "1"):
        return False, ("早盘10点前不追高：快速拉升多为试盘难持续，等10:00后确认"
                       "（低吸单放行；确定龙头可设 CHASE_LEADER=1）"), gate
    # 2026-12-29：早盘/尾盘不追高买回（高开找高点减仓，不追高接回；
    # 仅竞价龙头 / 牛市右侧启动 / 次日高开>55% 豁免）
    if is_buy and cur > 0 and px > cur and "竞价龙头" not in _rtext:
        ok_chase, why_chase = chase_buy_allowed()
        if not ok_chase:
            return False, ("早/尾盘追高闸：买价 %.3f > 现价 %.3f(%+.2f%%) → %s"
                           % (px, cur, spread, why_chase)), gate
    # 2026-12-29 震荡尾盘放量拉升 → 停止卖出（有仓位不追卖）；无实时现价时不臆断
    if (is_sell and cur > 0
            and "1430" <= _hms.replace(":", "") <= "1500"):
        try:
            from market import oscillation_timing as OT
            _osc = OT.is_oscillation()
            if _osc.get("oscillation"):
                _q = quote or {}
                _vr = _q.get("tail_vr") or _q.get("vr20") or regime_of(c6).get("vr20")
                _ref = _q.get("ref_1430") or _q.get("pre_close") or 0
                _act = OT.tail_action(cur=cur, ref_px=_ref,
                                      tail_vr=_vr, sent=OT.breadth_sentiment(),
                                      osc=_osc, has_position=True)
                if _act["action"] == "stop_sell":
                    return False, ("震荡尾盘放量拉升·停止卖出：%s" % _act["detail"]), gate
        except Exception:  # noqa: BLE001
            pass
    # 2026-12-29 用户定稿：下单前检验大幅减仓 → 不自动下单，发通知让客户操作
    _rtext = str(o.get("reason") or "") + str(o.get("remark") or "") + str(o.get("action") or "")
    _is_t_sell = is_sell and any(k in _rtext for k in (
        "短T", "ETF_REV", "REVT", "做T", "高抛", "EXIT_CAP", "清仓上限", "ORDMON"))
    hold = _holding_qty(c6) if is_sell else 0
    if is_sell and hold > 0 and qty > 0:
        if (qty >= hold * REDUCE_NOTIFY_RATIO
                or (qty + today_sold) >= hold * REDUCE_NOTIFY_RATIO):
            _notify_large_reduce(c6, hold, qty, today_sold, cur, _rtext)
            return False, (
                "大幅减仓：本笔 %d 股 / 当日累计 %d 股 = 持仓 %d 股的 %.1f%% ≥ %.0f%% → "
                "已拦截自动下单并发送通知，请人工操作"
                % (qty, qty + today_sold, hold,
                   (qty + today_sold) / hold * 100, REDUCE_NOTIFY_RATIO * 100)), gate
    # 兜底：磨底阶段严禁做T单笔卖出整仓（含 EXIT_CAP 等旧口径）
    if _is_t_sell and hold > 0 and qty >= hold * T_SELL_MAX_RATIO:
        return False, ("单笔做T卖 %d 股 ≥ 持仓 %d 股的 %.0f%% → 禁止整仓卖出（磨底保护）"
                       % (qty, hold, T_SELL_MAX_RATIO * 100)), gate
    # 2026-12-29：持仓管理用户参数即时生效（mtime 缓存合并，保存即更新后台）
    if _is_t_sell and c6:
        try:
            from t import holding_plan_params as HPP
            hp = HPP.effective_plan(c6)
            if hp.get("t_enabled") is False:
                return False, ("持仓管理参数：%s 不适合做T（%s）→ 拦截自动做T卖单"
                               % (c6, hp.get("t_note") or "持仓过小")), gate
            cap_t, cap_src = HPP.effective_lot(c6)
            gate["t_lot_cap"] = cap_t
            gate["t_lot_src"] = cap_src
            if cap_t > 0 and qty > cap_t:
                return False, ("单笔做T上限 %d 股（当前 %d 股，来源=%s）→ 拦截；"
                               "如需放大请到「持仓管理」保存新参数"
                               % (cap_t, qty, cap_src)), gate
        except Exception:  # noqa: BLE001
            pass
    # 2026-12-29 磨底低频脉冲闸：价差过小 / 日内已在挂卖单，不再连续小差价挂单
    if (_is_t_sell and str(profile.get("pulse_gate", "on")).lower() not in ("off", "false", "0")
            and cur > 0 and px > 0):
        if spread < PULSE_MIN_SPREAD_PCT:
            return False, ("磨底低频脉冲闸：卖价 %.3f 仅高于现价 %.3f（%+.2f%% < %.1f%%）→ "
                           "不挂小差价单，只博 ≥%.1f%% 脉冲或空仓等待"
                           % (px, cur, spread, PULSE_MIN_SPREAD_PCT, PULSE_MIN_SPREAD_PCT)), gate
        if active_sells >= PULSE_MAX_ACTIVE_SELL:
            return False, ("磨底低频脉冲闸：同票日内在挂卖单 %d 笔 ≥ %d → 不连续挂单"
                           % (active_sells, PULSE_MAX_ACTIVE_SELL)), gate
    if is_sell and px > 0 and gate["min_sell_price"]:
        try:
            floor = float(gate["min_sell_price"])
        except (TypeError, ValueError):
            floor = 0.0
        if floor > 0 and px < floor:
            return False, ("卖价 %.3f < 用户最低卖价 %.3f → 下单前拦截（策略信号已发出）"
                           % (px, floor)), gate
    if is_buy and px > 0 and gate["max_buy_price"]:
        try:
            cap = float(gate["max_buy_price"])
        except (TypeError, ValueError):
            cap = 0.0
        if cap > 0 and px > cap:
            return False, ("买价 %.3f > 用户最高买价 %.3f → 下单前拦截（策略信号已发出）"
                           % (px, cap)), gate
    return True, "", gate


def filter_orders(orders, reason="", log=True):
    """把订单拆成 (allowed, blocked)；blocked 落盘留痕供复盘。"""
    allowed, blocked = [], []
    for o in (orders or []):
        ok, why, gate = check(o)
        if ok:
            allowed.append(o)
        else:
            blocked.append({"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                            "reason": reason, "block_reason": why,
                            "gate": gate, "order": {k: o.get(k) for k in (
                                "id", "code", "qmt_code", "side", "qty", "price", "remark") if k in o}})
    if blocked and log:
        doc = _load(GATE_LOG, {}) or {}
        rows = list(doc.get("records") or [])
        rows.extend(blocked)
        doc.update(updated=time.strftime("%Y-%m-%d %H:%M:%S"), records=rows[-MAX_KEEP:])
        _dump(GATE_LOG, doc)
    return allowed, blocked


def gate_line(c6):
    """一行中文条件摘要（供操作参数窗/信号卡片展示）。"""
    try:
        from t import stock_t_profile as STP
        p = STP.profile(c6) or {}
    except Exception:  # noqa: BLE001
        p = {}
    parts = []
    if p.get("min_sell_price"):
        parts.append("最低卖价 %.3f" % float(p["min_sell_price"]))
    if p.get("max_buy_price"):
        parts.append("最高买价 %.3f" % float(p["max_buy_price"]))
    return " ｜ ".join(parts) if parts else "未设价格闸（模型价直接下单）"
