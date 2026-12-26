"""持仓做T计划正文渲染（2026-10-31 新建）。

排版口径 = 2026-10-07 02:05 那条推送（用户指定参考）：

    持仓做T计划（次日区间） 生成 2026-10-07
    基准=09-30收盘；低吸档落区间下半、高抛档落上半；振幅够才做T

    光迅科技(002281) 昨收164.88
      区间 160.58~167.44  振幅4.16%
      低吸 161.44/162.30/163.15
      高抛 164.87/165.72/166.58

数据源 = data/t_plans/YYYY-MM-DD.json（由 smalltools/t/t_range.py --batch 收盘后生成）。
只做「读计划 → 排版」，不重算任何价格，保证与 APK/exe 同一份口径。

用法：
    python smalltools/t/t_plan_text.py            # 打印「今日生效」的计划（上一交易日生成）
    python smalltools/t/t_plan_text.py --next     # 打印「最近生成」的计划（收盘后=次日计划）
    python smalltools/t/t_plan_text.py --file data/t_plans/2026-10-30.json
"""
from __future__ import annotations

import datetime
import glob
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

ROOT = os.path.dirname(HERE)
PLAN_DIR = os.path.join(ROOT, "data", "t_plans")
HOLDINGS = os.path.join(ROOT, "data", "holdings.json")
CLOUD_DIR = os.path.join(HERE, "records", "cloud")


def _load(p):
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _load_any(p):
    """读任意 json（list/dict 都可以），失败给 None。"""
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def plan_files():
    """全部计划文件，按日期升序 [(date_str, path)]。"""
    out = []
    for p in glob.glob(os.path.join(PLAN_DIR, "*.json")):
        d = os.path.basename(p)[:-5]
        try:
            datetime.date.fromisoformat(d)
        except ValueError:
            continue
        out.append((d, p))
    out.sort()
    return out


def pick_plan_file(next_day=False, prefer_date=None):
    """选计划文件。

    next_day=False（默认）→ 「今日生效」：日期 < 今天 的最近一份（收盘后生成的次日计划，
                            次日盘中生效；今天还没生成新文件时它也正好是最新可用计划）。
    next_day=True        → 「最近生成」：日期 <= 今天 的最近一份（收盘后=次日计划本体）。
    """
    files = plan_files()
    if not files:
        return None
    today = datetime.date.today().isoformat()
    if prefer_date:
        cand = [(d, p) for d, p in files if d == prefer_date]
        return cand[-1][1] if cand else None
    if next_day:
        cand = [(d, p) for d, p in files if d <= today]
    else:
        cand = [(d, p) for d, p in files if d < today]
        if not cand:                    # 只有今天的文件（刚生成）→ 退回最新
            cand = [(d, p) for d, p in files if d <= today]
    return cand[-1][1] if cand else files[-1][1]


def names_map():
    """code(含 sh/sz 前缀 与 6 位裸码两种键) → 名称。持仓 + 手机镜像持仓。"""
    m = {}

    def _put(code, name):
        code = (code or "").strip().lower()
        name = (name or "").strip()
        if not code or not name:
            return
        m[code] = name
        m[code[-6:]] = name

    for h in (_load_any(HOLDINGS) or []):
        if isinstance(h, dict):
            _put(h.get("code"), h.get("name") or h.get("stock_name"))
    # 手机镜像 real_positions（APK 侧持仓，以手机为准）
    for d in sorted(glob.glob(os.path.join(CLOUD_DIR, "phone_*")))[-3:]:
        js = _load(os.path.join(d, "data.json"))
        for tbl in ("real_positions", "positions"):
            for it in (js.get(tbl) or []):
                _put(it.get("stock_code") or it.get("code"),
                     it.get("stock_name") or it.get("name"))
    return m


def _fmt(x):
    try:
        return "%.2f" % float(x)
    except (TypeError, ValueError):
        return "-"


def _live_map(plans):
    """取实时价 + 大盘三态，按当日盘面重算每只票的档位（2026-10-31 用户需求）。

    用户原话：「到真正操作的时候，也需要结合当时盘面，不能完全参照前一天的想法」。
    所以盘中推送/执行都走这里：以实时价为中枢、叠加当日缺口与三态偏置，
    再被 T-1 区间做护栏（±3%）。取不到实时价就不出修正行（不回落缓存）。
    """
    out = {}
    try:
        from market import market_env as ME 
        from kline import kline_store as KS 
        from market.rt_quote import rt_quote
        from t import t_range as TR 
    except Exception:
        return out
    codes = []
    for c, p in (plans or {}).items():
        if isinstance(p, dict) and not p.get("error"):
            codes.append(str(p.get("code") or c))
    if not codes:
        return out
    try:
        qs = rt_quote(codes) or {}
    except Exception:
        return out
    store = {}
    try:
        store = KS.load_store() or {}
        bench = (store.get("sh000001") or {}).get("snaps") or []
        label = ME.state3(bench).get("label") or "中线"
    except Exception:
        bench, label = [], "中线"
    try:
        from t import t_position as TP 
    except Exception:
        TP = None
    for c, p in (plans or {}).items():
        if not isinstance(p, dict) or p.get("error"):
            continue
        code = str(p.get("code") or c)
        q = qs.get(code) or qs.get(code[-6:]) or {}
        px = q.get("price")
        if not px:
            continue
        # 2026-12-24：改走 live_tiers（同一份当日修正区间 + 三档低吸/高抛），
        # 与 t/rolling_t.plan_t 实盘挂单价共用单一事实源。
        lv = TR.live_tiers(p, px, label=label,
                           prev_close=q.get("pre_close"), now_open=q.get("open"))
        if lv:
            lv["price"] = px
            lv["time"] = q.get("time") or ""
            # 盘中仓位建议：用实时价重算（趋势/位置看昨收后的日K，仓位看实时）
            if TP is not None:
                try:
                    sn = ((store.get(code) or {}).get("snaps")
                          or (store.get(code[-6:]) or {}).get("snaps") or [])
                    # 2026-11-14 §64：按所属板块选基准指数（与 T-1 计划同口径）
                    # 2026-12-19：逐票 做T/解套 模式 → 动态分仓滚动仓位
                    try:
                        _hm = TR.holding_mode(code)
                        _hc = TR.holding_cost(code)
                    except Exception:
                        _hm, _hc = "manual", 0.0
                    lv["adv"] = TP.advice(sn, price=px, label=label, bench=bench, code=code,
                                          mode=_hm, cost=_hc)
                except Exception:
                    pass
            out[code] = lv
            out[code[-6:]] = lv
    return out


def _stats_json(name):
    return _load_any(os.path.join(ROOT, "data", "stats", name)) or {}


def timing_header_lines(regime=None):
    """2026-12-22：推送头部加入「市场宽度偏置 + 正T/反T 时段概率」行（数据缺失则跳过不阻塞）。"""
    out = []
    cur_reg = regime
    try:
        from market import breadth_regime as BR
        b = BR.bias(regime)
        if b.get("ok"):
            cur_reg = cur_reg or b.get("regime")
            ur = b.get("up_ratio")
            urs = ("%.1f%%" % (float(ur) * 100)) if ur is not None else "—"
            out.append("📊 市场宽度：%s（上涨占比%s）→ %s ｜ %s" % (
                b.get("regime"), urs, b.get("label") or "", b.get("ev") or b.get("note") or ""))
    except Exception:  # noqa: BLE001
        pass
    try:
        d = _stats_json("intraday_time_stats.json")
        by = ((d.get("stocks") or {}).get("by_market_regime") or {})
        parts = []
        for k in ("走强", "震荡", "走弱"):
            v = by.get(k) or {}
            if v.get("low_first_pct") is not None:
                parts.append("%s日 正T(先低后高)%s%%/反T%s%% 低点均%s 高点均%s" % (
                    k, v.get("low_first_pct"), v.get("high_first_pct"),
                    v.get("low_mean_time"), v.get("high_mean_time")))
        if parts:
            out.append("⏱ 时段统计（持仓池近21日）：" + "；".join(parts))
        t = _stats_json("intraday_timing.json")
        rk = ("走弱" if cur_reg in ("冰点", "偏冷") else
              ("走强" if cur_reg in ("偏热", "沸点") else "震荡"))
        rv = ((t.get("regimes") or {}).get(rk) or {})
        c = ((rv.get("conditional") or {}).get("10:00") or {})
        if rv.get("n_days") and c.get("not_yet_n"):
            out.append("⏱ 条件概率（%s日）：10:00前尚未拉升+1%%时，其后30分/60分/收盘前达标 %s%%/%s%%/%s%%（n=%s）" % (
                rk, c.get("p_hit_next30"), c.get("p_hit_next60"),
                c.get("p_hit_rest"), c.get("not_yet_n")))
    except Exception:  # noqa: BLE001
        pass
    return out


def stock_timing_line(code):
    """单票时段统计行（intraday_time_stats.per_stock；无该票数据返回空串）。"""
    c6 = "".join(ch for ch in str(code or "") if ch.isdigit())[-6:]
    if len(c6) != 6:
        return ""
    try:
        d = _stats_json("intraday_time_stats.json")
        ps = d.get("per_stock") or {}
        v = ps.get(c6) or ps.get(str(code))
        if not v:
            return ""
        return ("  ⏱ 时段（近%s日）：正T(先低后高)%s%% / 反T(先高后低)%s%%｜低点均%s 高点均%s"
                % (v.get("n_days") or v.get("n") or "—", v.get("low_first_pct"),
                   v.get("high_first_pct"), v.get("low_mean_time"), v.get("high_mean_time")))
    except Exception:  # noqa: BLE001
        return ""


def render(plans, gen_date="", only_enough=False, live_map=None):
    """把 plans dict 渲染成推送正文（与 2026-10-07 排版一致）。

    live_map：{code: live_levels(...)}，给了就在每只票下加一行「当日修正」档位。
    """
    rows = []
    for code, p in (plans or {}).items():
        if not isinstance(p, dict) or p.get("error"):
            continue
        if only_enough and not p.get("enough"):
            continue
        rows.append((code, p))
    if not rows:
        return ""
    # 有仓位/振幅够的排前面，同档按振幅降序
    rows.sort(key=lambda kv: (not kv[1].get("enough"),
                              -float(kv[1].get("amp_pct") or 0)))
    asof = ""
    for _, p in rows:
        asof = asof or str(p.get("asof") or "")
    base_note = ("基准=%s收盘" % asof[5:]) if len(asof) >= 10 else "基准=上一交易日收盘"
    lines = ["持仓做T计划（次日区间） 生成 " + (gen_date or datetime.date.today().isoformat()),
             base_note + "；低吸档落区间下半、高抛档落上半；振幅够才做T"]
    try:
        _hdr = timing_header_lines()
        if _hdr:
            lines.extend(_hdr)
    except Exception:  # noqa: BLE001
        pass
    lines.append("")
    nm = names_map()
    # 2026-11-06：按 APK 账户分类（PC 新增账户也自动同步）
    try:
        try:
            from util import account_labels as _AL 
        except ImportError:
            import importlib
            _AL = importlib.import_module("smalltools.util.account_labels")
    except Exception:
        _AL = None
    if _AL:
        rows.sort(key=lambda kv: _AL.accounts_of_code(str(kv[0])[-6:])[0])
    _last_acc = None
    for code, p in rows:
        c6 = str(p.get("code") or code)
        c6 = c6[-6:] if c6[:2].lower() in ("sh", "sz", "bj") else c6
        _accs = _AL.accounts_of_code(c6) if _AL else ["main"]
        if _accs[0] != _last_acc:
            lines.append("【%s】" % (_AL.label(_accs[0]) if _AL else _accs[0]))
            _last_acc = _accs[0]
        name = (p.get("name") or "").strip() or nm.get(str(p.get("code") or code).lower()) \
            or nm.get(c6) or ""
        head = ("%s(%s)" % (name, c6)) if name else ("(%s)" % c6)
        lines.append("%s 昨收%s" % (head, _fmt(p.get("base"))))
        amp = p.get("amp_pct")
        seg = "  区间 %s~%s  振幅%s%%" % (_fmt(p.get("pred_low")), _fmt(p.get("pred_high")),
                                        ("%.2f" % float(amp)) if amp is not None else "-")
        if not p.get("enough"):
            seg += "  ⚠振幅不足，慎做T"
        lines.append(seg)
        # §112② 成本占比（2026-11-28）：双边成本0.2%，振幅<2%时成本占比>10% 不值得做T
        try:
            _ampv = float(amp) if amp is not None else 0.0
            if _ampv > 0:
                _cost_ratio = 0.2 / _ampv * 100
                _net = _ampv - 0.2
                lines.append("  💰 成本占比%.1f%%（双边0.2%%）净空间%.2f%%%s"
                             % (_cost_ratio, _net,
                                "  ⚠成本过高，放弃做T" if _ampv < 2.0 else ""))
        except (TypeError, ValueError):
            pass
        bt = p.get("buy_tiers") or []
        st = p.get("sell_tiers") or []
        if bt:
            lines.append("  低吸 " + "/".join(_fmt(x) for x in bt))
        if st:
            lines.append("  高抛 " + "/".join(_fmt(x) for x in st))
        lv = (live_map or {}).get(str(p.get("code") or code)) or \
            (live_map or {}).get(c6)
        if lv:
            lines.append("  ⚡ 当日修正（%s）：低吸 %.2f / 高抛 %.2f  ← 现价 %.2f"
                         % (lv.get("label") or "盘中", lv["low"], lv["high"], lv.get("price") or 0))
            if lv.get("buy_tiers") and lv.get("sell_tiers"):
                lines.append("  ↳ 档位 " + "/".join(_fmt(x) for x in lv["buy_tiers"]) +
                             " ｜ " + "/".join(_fmt(x) for x in lv["sell_tiers"]))
        _tl = stock_timing_line(c6)
        if _tl:
            lines.append(_tl)
        # 仓位建议（T-1 版）：盘中若拿到实时价，用实时价重算的 adv 覆盖
        adv = (lv or {}).get("adv") or p.get("pos_advice") or {}
        if isinstance(adv, dict) and adv.get("ok") and adv.get("line"):
            lines.append("  " + str(adv["line"]))
            bt2 = p.get("buy_tiers") or []
            if adv.get("action") == "BUY_BACK" and bt2:
                lines.append("  ↳ 回补参考 " + "/".join(_fmt(x) for x in bt2) +
                             "（回到该档再买，不追）")
        # 2026-11-04 用户口径：「做T 不能只有低吸高抛，要有深入分析」——
        # 每只票补一行形态诊断 + 该不该做T的结论（空头排列/加速下跌会直接标「禁做T/止损」）。
        try:
            from holding import position_diag as _PD
            _b = _PD.brief(str(p.get("code") or c6 or ""),
                           cost=(p.get("cost") or p.get("avg_cost") or None))
            if _b:
                lines.append("  " + _b)
        except Exception:
            pass
        # 除权提示只认「腾讯名称前缀 XD/XR/DR」这条可靠判据（gap_pct=None）。
        # 2026-10-31：旧的「价格缺口<-1.5%」判据在普跌日会整池误判（10-30 全 7 只都带 XD），
        # 历史计划文件里残留的缺口型提示一律不再展示。
        _xd = p.get("ex_div") or {}
        if p.get("ex_div_note") and _xd.get("gap_pct") is None:
            lines.append("  " + str(p["ex_div_note"]))
        elif p.get("regime_note"):
            lines.append("  " + str(p["regime_note"]))
        lines.append("")
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def text_for(next_day=False, prefer_date=None, only_enough=False, live=False):
    """便捷入口：直接拿到可推送正文（无计划返回 ""）。

    live=True → 附「当日修正」档位（实时价 + 当日缺口 + 大盘三态；取不到实时价则不加）。
    """
    p = pick_plan_file(next_day=next_day, prefer_date=prefer_date)
    if not p:
        return ""
    d = _load(p)
    gen_date = str(d.get("date") or os.path.basename(p)[:-5])
    plans = d.get("plans") or {}
    lmap = _live_map(plans) if live else None
    return render(plans, gen_date=gen_date, only_enough=only_enough, live_map=lmap)


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--next", action="store_true", help="用最近生成的计划（收盘后=次日计划）")
    ap.add_argument("--file", default="", help="指定计划 json")
    ap.add_argument("--only-enough", action="store_true")
    a = ap.parse_args()
    if a.file:
        d = _load(a.file)
        txt = render(d.get("plans") or {},
                     gen_date=str(d.get("date") or os.path.basename(a.file)[:-5]),
                     only_enough=a.only_enough)
    else:
        txt = text_for(next_day=a.next, only_enough=a.only_enough)
    print(txt or "（无做T计划：data/t_plans/ 为空，收盘后 _t_range --batch 会生成）")


if __name__ == "__main__":
    main()
