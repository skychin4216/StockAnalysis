# -*- coding: utf-8 -*-
"""持仓管理最大闭环（holdings_management usecase）PC 侧引擎。

统一替代 _holdings_flow_daemon.run_once 里散落的持仓/板块/主力检查逻辑，
并复用 t_trade_pipeline（做T信号）。所有算法调用既有实现，本文件只做编排。

入口：
  python _holdings_mgmt.py [--push] [--force] [--dry] [--asof YYYY-MM-DD]
守护接入：
  _holdings_flow_daemon.run_once() 现直接委派本模块的 run_holdings_management()。
"""
import sys
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json
import datetime
import subprocess

USECASES_DIR = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")
for _p in (HERE, TOOLS, ROOT, USECASES_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bs_path # noqa: E402
_bs_path.ensure_path()

import usecase_pipeline as up  # noqa: E402

# ── 复用既有实现 ──────────────────────────────────────────────────────────
from t.t_trade_usecase import (  # noqa: E402
    _tt_load_holdings, _tt_snaps, _tt_basics, _tt_inst_intent, _tt_detect_patterns,
    _tt_synthesize, _tt_render, _tt_news_strength, _tt_news_guard, _tt_news_items,
    _tt_market_ctx, _tt_next_trade_date, _tt_slot_scale, _tt_rt_currents, _tt_live_snaps,
    _tt_sector_trend, _TT_ENV, _TT_LAST, register_t_trade_modules,
)
from daemon.holdings_flow_daemon import (  # noqa: E402
    load_holdings, _tencent_one, _em_perf_map, _macd_of, _check_holding,
    _check_mainforce, _check_trim_advice, _check_unwind, _check_sectors,
    _fed_hike_phase, _board_flow, _read_state, _write_state, _dedup_ok, _mark_pushed,
    in_trading_time, HOLDINGS_JSON, HOLDING_DEDUP_HOURS, LAST_REPORT,
)
from t.dynamic_sell import build_plan as ds_build_plan  # noqa: E402
from t.t_decision import decide  # noqa: E402
try:
    from util import account_labels as AL 
except ImportError:
    import importlib
    AL = importlib.import_module("smalltools.util.account_labels")
from t.t_range import predict_range, mood_of, apply_mood, tiers, build_plan as tr_build_plan, mode_of_holding  # noqa: E402

# 2026-12-16：Windows 下不给 CREATE_NO_WINDOW 会给子进程开控制台窗口 →
# GUI 里表现为「黑色 cmd 框一闪即逝」。守护内所有派生进程统一隐藏窗口。
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) \
    if os.name == "nt" else 0


# ── 小工具 ───────────────────────────────────────────────────────────────
def _parse_entered(note):
    """从 note（如 '远程精选@2026-09-29'）提取建仓日，失败返回 None。"""
    if not note:
        return None
    import re
    m = re.search(r"(\d{4}-\d{2}-\d{2})", note)
    return m.group(1) if m else None


def _trading_days_between(d1, d2):
    """两个 YYYY-MM-DD 之间的交易日数（仅剔除周末，近似）。"""
    try:
        a = datetime.date.fromisoformat(d1)
        b = datetime.date.fromisoformat(d2)
    except Exception:
        return 0
    if a > b:
        a, b = b, a
    n = 0
    cur = a
    while cur <= b:
        if cur.weekday() < 5:  # 0=Mon..4=Fri
            n += 1
        cur += datetime.timedelta(days=1)
    return n


def _infer_period(h):
    """持仓周期：短线/中线/长线。pc精选 默认短线（模拟盘），除非 note/字段显式标注。"""
    p = (h.get("period") or "").strip()
    if p in ("短线", "中线", "长线"):
        return p
    note = h.get("note", "") or ""
    if "中线" in note:
        return "中线"
    if "长线" in note:
        return "长线"
    return "短线"


def _load_full_holdings():
    """读 data/holdings.json 完整数组（含 apk精选 / quant_auto 等全部账号）。"""
    p = HOLDINGS_JSON
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return []


def _write_full_holdings(arr):
    p = HOLDINGS_JSON
    tmp = p + ".tmp"
    json.dump(arr, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    os.replace(tmp, p)


# ── 节点实现 ─────────────────────────────────────────────────────────────
@up.register("hm_load_holdings")
def hm_load_holdings(ctx, node, inputs):
    """统一载入持仓：行情/业绩/MACD/去重状态一次性拉齐，供后续各闸消费。

    PC 端数据源 = data/holdings.json（与统计页、APK 云同步同源）。
    APK 端由 NodeRegistry 覆盖本节点为 Room realPositionDao 读取。
    """
    asof = ctx.asof or datetime.date.today().strftime("%Y-%m-%d")
    holdings = load_holdings()
    codes = [h.get("code") for h in holdings if h.get("code")]

    quotes, perf, macd = {}, {}, {}
    if codes:
        for c in codes:
            q = _tencent_one(c)
            if q:
                quotes[c] = q
        perf = _em_perf_map(codes)
        for h in holdings:
            c = h.get("code") or ""
            secid = h.get("secid") or ("1." + c if c.startswith("60") else "0." + c)
            macd[c] = _macd_of(secid)

    # 计算持有天数 / 周期 / 操作方式，回写每条
    for h in holdings:
        entered = _parse_entered(h.get("note", "")) or h.get("entered_date")
        h["_entered"] = entered
        h["_days"] = _trading_days_between(entered, asof) if entered else 0
        h["_period"] = _infer_period(h)
        # 2026-12-20：逐票操作方式（tt=做T / un=解套 / swing=波段）供各闸门分流
        h["_mode"] = mode_of_holding(h)

    ctx.holdings = holdings
    ctx.hm_quotes = quotes
    ctx.hm_perf = perf
    ctx.hm_macd = macd
    ctx.hm_state = _read_state()
    ctx.hm_force = bool(getattr(ctx, "hm_force_push", False))
    ctx.hm_all_msgs = []          # 持仓/板块监控类消息汇总
    ctx.hm_clear_msgs = []        # 10日清仓闸消息
    ctx.stage("hm_load_holdings", {"count": len(holdings)})
    return {"count": len(holdings), "codes": codes}


@up.register("hm_holding_check")
def hm_holding_check(ctx, node, inputs):
    msgs = []
    state = ctx.hm_state
    force = ctx.hm_force
    # 2026-12-20 用户口径：大盘下跌/震荡转弱 → 中线/长线/ETF 直接卖出清仓（只保留短线）
    _risk, _risk_why = False, ""
    try:
        from market import risk_regime as _RR
        from kline.kline_store import load_store_for as _lsf
        _ist = _lsf(["sh000001", "sh000688", "sz399006", "sz399001"], bars=120)
        _risk, _risk_why, _ = _RR.risk_off(_ist, ctx.asof)
    except Exception:  # noqa: BLE001
        pass
    for h in ctx.holdings or []:
        c = h.get("code") or ""
        if _risk:
            try:
                from market import risk_regime as _RR2
                if _RR2.holding_risk_clear(h, _risk):
                    h["_risk_clear"] = True
                    key = "riskclear:%s:%s" % (c, ctx.asof or datetime.date.today().isoformat())
                    if force or _dedup_ok(state["holdings"], key, HOLDING_DEDUP_HOURS):
                        msgs.append("⚠️ 大盘风险清仓：%s(%s) %s（%s）→ 中线/长线/ETF 直接卖出清仓，只保留短线"
                                    % (h.get("name") or c, c, _risk_why, h.get("_period") or ""))
                        _mark_pushed(state["holdings"], key)
            except Exception:  # noqa: BLE001
                pass
        q = ctx.hm_quotes.get(c) or {}
        p = ctx.hm_perf.get(c) or {}
        m = ctx.hm_macd.get(c)
        mlist, _ = _check_holding(h, q, p, m, state, force_push=force)
        msgs.extend(mlist)
    # 2026-12-19：指数 PE 高估专属告警（每日一次；ETF IOPV 折溢价在 _check_holding 内）
    try:
        from market import index_valuation as _iv
        msgs.extend(_iv.alerts(save=True))
    except Exception as _e:  # noqa: BLE001
        ctx.notes.append("index_valuation 异常: %s" % type(_e).__name__)
    ctx.hm_all_msgs.extend(msgs)
    return {"msgs": msgs}


@up.register("hm_mainforce_check")
def hm_mainforce_check(ctx, node, inputs):
    msgs = []
    state = ctx.hm_state
    force = ctx.hm_force
    for h in ctx.holdings or []:
        mlist, _ = _check_mainforce(h, state, force_push=force)
        msgs.extend(mlist)
    ctx.hm_all_msgs.extend(msgs)
    return {"msgs": msgs}


@up.register("hm_trim_check")
def hm_trim_check(ctx, node, inputs):
    msgs = []
    state = ctx.hm_state
    force = ctx.hm_force
    for h in ctx.holdings or []:
        # 2026-12-20：mode 分流 —— 解套(不砍亏损)跳过浮亏减仓闸；做T/波段允许减仓
        if h.get("_mode", "tt") == "un":
            continue
        c = h.get("code") or ""
        q = ctx.hm_quotes.get(c) or {}
        p = ctx.hm_perf.get(c) or {}
        m = ctx.hm_macd.get(c)
        mlist, _ = _check_trim_advice(h, q, p, m, state, force_push=force)
        msgs.extend(mlist)
    ctx.hm_all_msgs.extend(msgs)
    return {"msgs": msgs}


@up.register("hm_unwind_check")
def hm_unwind_check(ctx, node, inputs):
    """被套持仓解套分析（2026-12-20：仅 mode=un 的持仓走本解套管线）。"""
    msgs = []
    state = ctx.hm_state
    force = ctx.hm_force
    for h in ctx.holdings or []:
        if h.get("_mode", "tt") != "un":
            continue
        c = h.get("code") or ""
        q = ctx.hm_quotes.get(c) or {}
        mlist, _ = _check_unwind(h, q, state, force_push=force)
        msgs.extend(mlist)
    ctx.hm_all_msgs.extend(msgs)
    return {"msgs": msgs}


@up.register("hm_add_signal")
def hm_add_signal(ctx, node, inputs):
    """盈利/健康持仓：依据做T区间(_t_range) + 大盘(context.market) 给加仓信号。"""
    msgs = []
    asof = ctx.asof or datetime.date.today().strftime("%Y-%m-%d")
    mkt = ctx.market or {}
    direction = ctx.direction or mkt.get("direction", "UNKNOWN")
    for h in ctx.holdings or []:
        c = h.get("code") or ""
        q = ctx.hm_quotes.get(c) or {}
        cur = q.get("price") or q.get("cur") or 0.0
        if not cur:
            continue
        snaps = _tt_snaps(c)
        if not snaps:
            continue
        try:
            rng = predict_range(snaps)
        except Exception:
            continue
        if not rng:
            continue
        # 简单规则：现价贴近区间下沿 + 大盘非 BEARISH → 可加仓摊低成本
        low = rng.get("pred_low") or rng.get("low")
        high = rng.get("pred_high") or rng.get("high")
        if not low or not high:
            continue
        pos = (cur - low) / (high - low) if high > low else 0.5
        if pos < 0.35 and direction != "BEARISH":
            msgs.append("💡 加仓候选：%s(%s) 现价%.2f 处做T区间下沿(%.2f~%.2f)，"
                        "大盘%s，可分批加仓摊薄成本" % (
                            h.get("name") or c, c, cur, low, high, direction))
    ctx.hm_all_msgs.extend(msgs)
    return {"msgs": msgs}


@up.register("hm_sector_check")
def hm_sector_check(ctx, node, inputs):
    flow = _board_flow()
    prev_flow = {}
    if os.path.isfile(LAST_REPORT):
        try:
            prev_flow = json.load(open(LAST_REPORT, encoding="utf-8")).get("flow") or {}
        except Exception:
            pass
    by_sector = {}
    for h in ctx.holdings or []:
        s = h.get("sector") or ""
        if s:
            by_sector.setdefault(s, []).append(h.get("name") or h.get("code") or "")
    msgs, _ = _check_sectors(flow, prev_flow, by_sector, ctx.hm_state, force_push=ctx.hm_force)
    # 板块消息仅交易时段推（与守护原行为一致）
    if in_trading_time():
        ctx.hm_all_msgs.extend(msgs)
    else:
        ctx.hm_sector_msgs_deferred = msgs
    return {"msgs": msgs}


@up.register("hm_fedhike_gate")
def hm_fedhike_gate(ctx, node, inputs):
    msgs = []
    state = ctx.hm_state
    force = ctx.hm_force
    ph = _fed_hike_phase()
    if not ph or ph.get("phase") != "杀估值期":
        return {"msgs": []}
    for h in ctx.holdings or []:
        c = h.get("code") or ""
        try:
            from util.stock_filter import is_etf as _is_etf
            if _is_etf(c):
                continue          # ETF 无个股 PE 口径
        except Exception:  # noqa: BLE001
            pass
        q = ctx.hm_quotes.get(c) or {}
        pe = q.get("pe_rate")
        if pe is None or 0 < pe <= 50:
            continue
        key = "fedhike:%s:valuation" % c
        if force or _dedup_ok(state["holdings"], key, HOLDING_DEDUP_HOURS):
            risk = "亏损(PE=%.0f)" % pe if pe <= 0 else "高估值(PE=%.0f)" % pe
            msgs.append("⚠️ 加息杀估值期(%s 后第%d天)：%s(%s) %s → 历史实证 T+10~T+60 "
                        "高估值/亏损票跌幅最深，注意仓位与止损" % (
                            ph.get("first_hike"), ph.get("days"),
                            h.get("name") or c, c, risk))
            _mark_pushed(state["holdings"], key)
    ctx.hm_all_msgs.extend(msgs)
    return {"msgs": msgs}


@up.register("hm_regime_gate")
def hm_regime_gate(ctx, node, inputs):
    msgs = []
    state = ctx.hm_state
    force = ctx.hm_force
    try:
        from market import regime_exit_monitor as _rem 
        st = _rem.regime_state()
        if not st:
            return {"msgs": []}
        for r in _rem.evaluate(ctx.holdings or [], ctx.hm_quotes, st):
            if not r.get("exit"):
                continue
            key = "regimeexit:%s:%s" % (r.get("code"), st.get("date"))
            if force or _dedup_ok(state["holdings"], key, HOLDING_DEDUP_HOURS):
                msgs.append("⚠️ 大盘变盘·提前止损：%s(%s) 现价%s 成本%s 盈亏%.2f%% → %s"
                            "（口径：转折点+仅亏损时了结，19万样本盈亏比1.24→1.67）" % (
                                r.get("name"), r.get("code"), r.get("price"),
                                r.get("cost"), r.get("pnl") or 0.0, r.get("reason")))
                _mark_pushed(state["holdings"], key)
    except Exception as e:  # noqa: BLE001
        ctx.notes.append("hm_regime_gate 异常: %s" % type(e).__name__)
    ctx.hm_all_msgs.extend(msgs)
    return {"msgs": msgs}


@up.register("hm_export_gate")
def hm_export_gate(ctx, node, inputs):
    msgs = []
    state = ctx.hm_state
    force = ctx.hm_force
    try:
        from news.event_kb import export_control_holdings_risk
        today = datetime.date.today().strftime("%Y-%m-%d")
        for kind, code, name, ind, ev in export_control_holdings_risk(ctx.holdings or [], today):
            key = "exportctl:%s" % code
            if not (force or _dedup_ok(state["holdings"], key, HOLDING_DEDUP_HOURS)):
                continue
            if kind == "risk":
                msgs.append("⚠️ 出口管制直接靶子(%s 活跃)：%s(%s) 行业「%s」处美国出口管制/实体清单"
                            "潜在直接限制，短期情绪冲击大，注意仓位与止损（中线看国产替代）" % (
                                ev, name, code, ind))
            else:
                msgs.append("💡 出口管制国产替代受益(%s 活跃)：%s(%s) 行业「%s」处限制倒逼国产替代，"
                            "中期逻辑强化；短期受板块情绪拖累，等估值消化" % (ev, name, code, ind))
            _mark_pushed(state["holdings"], key)
    except Exception as e:  # noqa: BLE001
        ctx.notes.append("hm_export_gate 异常: %s" % type(e).__name__)
    ctx.hm_all_msgs.extend(msgs)
    return {"msgs": msgs}


@up.register("hm_force_clear")
def hm_force_clear(ctx, node, inputs):
    """短线持仓满 shortClearDays(默认10) 交易日 → 强制清仓（写回 _holdings.json）。

    仅清 quant_auto(pc精选) 与 apk精选 的模拟盘短线票；实盘账号不动。
    """
    cfg = ctx.node_configs.get("hm_force_clear") or {}
    clear_days = int((ctx.adaptive or {}).get("shortClearDays") or node.config.get("shortClearDays") or 10)
    cleared = []
    arr = _load_full_holdings()
    keep = []
    for h in arr:
        acct = h.get("account", "")
        period = _infer_period(h)
        entered = _parse_entered(h.get("note", "")) or h.get("entered_date")
        days = _trading_days_between(entered, ctx.asof or datetime.date.today().strftime("%Y-%m-%d")) if entered else 0
        if acct in ("quant_auto", "apk精选") and period == "短线" and days > clear_days:
            cleared.append((h.get("name", ""), h.get("code", ""), days))
            continue
        keep.append(h)
    if cleared:
        _write_full_holdings(keep)
        # 同步刷新 ctx.holdings（去掉已清）
        ctx.holdings = [h for h in (ctx.holdings or []) if not (
            (h.get("account", "") in ("quant_auto", "apk精选")) and _infer_period(h) == "短线"
            and (h.get("_days") or 0) > clear_days)]
        lines = ["【短线10日清仓闸】已自动清 %d 只模拟盘短线票：" % len(cleared)]
        for nm, cd, d in cleared:
            lines.append("  · %s(%s) 持有%s交易日" % (nm, cd, d))
        ctx.hm_clear_msgs.extend(lines)
    return {"cleared": [c[1] for c in cleared]}


@up.register("hm_sync")
def hm_sync(ctx, node, inputs):
    """双端同步：把统一后的持仓写回 _holdings.json（hm_force_clear 已写，这里幂等兜底），
    并触发云同步标记，使 APK 工作台持仓/统计 与 PC 同源。"""
    # 云同步由既有 cloud_download / CloudSyncManager 周期性拉取 _holdings.json 完成；
    # 这里只写标记文件供守护感知。
    # 2026-12-21 修并发覆盖：原实现「读 holdings.json 再原样写回」会与 publish 的
    # qmt_live 合并/镜像重建竞态，把刚并入的 qmt_live 持仓（如拓维信息）覆盖丢失。
    # hm_force_clear 需要写盘时已自行原子写，这里不再重复写。
    flag = os.path.join(ROOT, "data", "records", "holdings_synced.flag")
    try:
        os.makedirs(os.path.dirname(flag), exist_ok=True)
        open(flag, "w").write(datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    except Exception:
        pass
    return {"synced": True}


def _monitor_groups(msgs):
    """Group monitor messages by APK holding account (main / quant_auto / IDx)."""
    import re
    groups = {}
    for m in msgs or []:
        txt = str(m or "")
        codes = re.findall(r"[0-9]{6}", txt)
        acc = "_market_"
        if codes:
            try:
                accs = AL.accounts_of_code(codes[0][-6:])
                acc = accs[0] if accs else "main"
            except Exception:
                acc = "main"
        groups.setdefault(acc, []).append(txt)
    order = ["main", "quant_auto", "FundQuant"]
    keys = [k for k in order if k in groups]
    keys += sorted(k for k in groups if k not in order and k != "_market_")
    if "_market_" in groups:
        keys.append("_market_")
    out = []
    for k in keys:
        lab = "\u5927\u76d8/\u677f\u5757" if k == "_market_" else AL.label(k)
        out.append((lab, groups[k]))
    return out


def _monitor_rows(groups):
    """2026-11-06：同一账户+同一只票的多条闸消息合并到一行（用户「下面为啥会分开」）。

    例：云南白药同时被 _check_trim_advice 出「🟡 浮亏」、_check_unwind 出「🔓 解套」，
    旧实现是两行两条纯文本；现在合成一行，多条用换行拼进「监控内容」格。
    板块级消息（无 6 位代码）保持各自独立行，不误合并。
    """
    import re
    by, order, names = {}, [], {}
    for lab, ms in groups:
        for txt in ms:
            m = re.search(r"([^ (]{2,10})[(]([0-9]{6})[)]", txt)
            nm = m.group(1) if m else ""
            cd = m.group(2) if m else ""
            key = (lab, cd) if cd else (lab, "", txt)
            if key not in by:
                by[key] = []
                order.append(key)
                names[key] = nm
            by[key].append(txt)
    return [[k[0], names[k], k[1], "\n".join(by[k])] for k in order]


def _monitor_html(groups):
    import html as _h
    e = _h.escape
    rows = _monitor_rows(groups)
    total = max(1, len(rows))
    out = ["<html><body style=\"font-family:Consolas,Microsoft YaHei,sans-serif;font-size:13px\">"]
    out.append("<h2>Holdings monitor by account</h2><h3>Stats</h3>")
    for lab, ms in groups:
        pct = round(len(ms) / total * 100.0, 1)
        out.append("<div>" + e(lab) + " " + str(len(ms)) + " <div style=\"display:inline-block;height:10px;width:" + str(int(pct * 2)) + "px;background:#FFB74D\"></div> " + str(pct) + chr(37) + "</div>")
    out.append("<h3>Detail</h3><table border=\"1\" cellspacing=\"0\" cellpadding=\"4\" style=\"border-collapse:collapse\">")
    out.append("<tr><th>账户</th><th>名称</th><th>代码</th><th>监控内容</th></tr>")
    for r in rows:
        out.append("<tr>" + "".join("<td>" + e(str(x)) + "</td>" for x in r) + "</tr>")
    out.append("</table></body></html>")
    return "\n".join(out)


def _monitor_dump(groups, path):
    rows = _monitor_rows(groups)
    doc = {"generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
           "title": "Holdings monitor", "header": ["账户", "名称", "代码", "监控内容"], "rows": rows}
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


@up.register("hm_publish")
def hm_publish(ctx, node, inputs):
    """持仓闭环出口（2026-11-06 用户口径）：**只有一封邮件**。

    旧实现 A（做T定性建议纯文本）+ B（监控纯文本 + 监控 HTML 表格）共发 3 条，
    且同一只票由两个闸各占一行 → 用户看到「表格下面为啥会分开」。
    现在 A/B 只写片段，由 `_holdings_daily_mail.push_once()` 按账户 + 按票
    合并成一张 HTML 表格单封发出；其它两类（做T计划 / 解套）也汇入同一出口。
    """
    asof = ctx.asof or _tt_next_trade_date()
    scale, slabel = _tt_slot_scale()
    recs = _TT_LAST.get("recommendations") or []
    advice_text = _tt_render(recs, asof, slabel) if recs else ""
    advice_by = {}
    for r in recs:
        if not isinstance(r, dict):
            continue
        c6 = str(r.get("code") or r.get("secid") or "")[-6:]
        if not c6:
            continue
        line = str(r.get("advice") or r.get("conclusion") or r.get("summary")
                   or r.get("text") or "")
        advice_by.setdefault(c6, {"line": line})

    msgs = list(ctx.hm_all_msgs or [])
    if hasattr(ctx, "hm_sector_msgs_deferred") and in_trading_time():
        msgs.extend(ctx.hm_sector_msgs_deferred)
    msgs.extend(ctx.hm_clear_msgs or [])
    try:
        from holding import holdings_daily_mail as HDM
        if advice_text or advice_by:
            HDM.write_part("advice", {"text": advice_text, "by_code": advice_by})
        if msgs:
            _groups = _monitor_groups(msgs)
            _monitor_dump(_groups, os.path.join(ROOT, "data", "hm_monitor_latest.json"))
        cfg = ctx.node_configs.get("hm_publish") or {}
        push_on = str(cfg.get("pushMonitor", node.config.get("pushMonitor", "true"))).lower() != "false"
        dry = bool(getattr(ctx, "hm_dry", False))
        if push_on and (msgs or recs):
            HDM.push_once(tag="持仓监控/定性", dry=dry, log=print)
    except Exception as _e:
        print("holdings daily mail failed:", _e)
    return {"monitor_msgs": len(msgs or []), "ttrade_recs": len(recs)}


def _push_text(title, text, cli, node, ctx):
    cfg = ctx.node_configs.get("hm_publish") or {}
    push_ttrade = str(cfg.get("pushMonitor", node.config.get("pushMonitor", "true"))).lower() != "false"
    if not push_ttrade:
        return
    if getattr(ctx, "hm_dry", False):
        print("\n[推送预览·dry] %s\n%s\n" % (title, text))
        return
    tmp = os.path.join(ROOT, "data", "_hm_push.txt")
    open(tmp, "w", encoding="utf-8").write(text)
    try:
        subprocess.run([sys.executable, cli, "--title", title, "--file", tmp],
                       creationflags=_NOWIN, check=False)
    except Exception as e:  # noqa: BLE001
        sys.stderr.write("push failed: %s\n" % e)


# ── 注册 + 入口 ──────────────────────────────────────────────────────────
def register_holdings_management_modules(target=None):
    reg = target if target is not None else getattr(up, "NODE_IMPLS", None)
    if reg is None:
        reg = {}
        up.NODE_IMPLS = reg
    # 复用 t_trade 链路模块（做T信号在第 1 步）
    try:
        register_t_trade_modules(reg)
    except Exception:
        pass
    # 本模块所有 @up.register 已在 import 时注册到 up.NODE_IMPLS；
    # 若 target 是独立 dict，重新注入本文件模块。
    for name in ("hm_load_holdings", "hm_holding_check", "hm_mainforce_check",
                 "hm_trim_check", "hm_unwind_check", "hm_add_signal", "hm_sector_check",
                 "hm_fedhike_gate", "hm_regime_gate", "hm_export_gate",
                 "hm_force_clear", "hm_sync", "hm_publish"):
        fn = globals().get(name)
        if fn and name not in reg:
            reg[name] = fn
    return reg


def run_holdings_management(asof=None, force_push=False, dry=False, period="short"):
    """跑完整持仓管理闭环（做T + 管理），可选推送。返回 (monitor_msgs, ttrade_recs)。"""
    register_holdings_management_modules(up.NODE_IMPLS)
    if not asof:
        asof = _tt_next_trade_date()
    scale, slabel = _tt_slot_scale()
    ov, tr = _tt_market_ctx()
    _TT_ENV.update({"asof": asof, "slot_scale": scale, "overseas": ov,
                    "trend": tr, "news_score": _tt_news_strength()})

    runner = up.UseCaseRunner("holdings_management", period=period)
    runner.ctx.asof = asof
    runner.ctx.hm_force_push = force_push
    runner.ctx.hm_dry = dry
    res = runner.run(with_stages=True)
    stages = res.get("stages", {}) or {}
    pub = stages.get("hm_publish") or {}
    return pub.get("monitor_msgs", 0), pub.get("ttrade_recs", 0)


def main():
    import argparse
    ap = argparse.ArgumentParser(description="持仓管理最大闭环")
    ap.add_argument("--push", action="store_true", help="推送（默认 dry 仅打印）")
    ap.add_argument("--force", action="store_true", help="绕过去重强制触发")
    ap.add_argument("--dry", action="store_true", help="只打印不推送")
    ap.add_argument("--asof", default=None)
    args = ap.parse_args()
    dry = args.dry or not args.push
    m, t = run_holdings_management(asof=args.asof, force_push=args.force, dry=dry)
    print("\n[holdings_management] 监控消息 %s 条 / 做T建议 %s 只" % (m, t))


if __name__ == "__main__":
    main()
