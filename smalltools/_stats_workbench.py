# -*- coding: utf-8 -*-
"""工作台 短线/中线/长线 胜率&盈亏比 + 各账户 + ETF/板块埋伏 统计。
点4（2026-10-08）：量化选股->数据 新增统计 Tab 的 PC 聚合端。
输出 data/stats/workbench_stats.json 供 APK 新 Tab 拉取。
口径：前向收益复用 _review_tools._Bars.ret_fwd（与信号票巡诊/选股复盘同口径）；
胜率=盈利笔/总笔；盈亏比=均值盈利/|均值亏损|（_consensus_bt 口径）。
"""
import os, json, sys, datetime
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from _review_tools import _Bars

LEDGER = os.path.join(ROOT, "data", "selection_records", "engine_live", "_pick_ledger.jsonl")
HOLDINGS = os.path.join(ROOT, "data", "_holdings.json")
AMBUSH = os.path.join(HERE, "data", "_ambush_live_picks.json")
ETF_FILE = os.path.join(HERE, "data", "_etf_live_picks.json")
OUT = os.path.join(ROOT, "data", "stats", "workbench_stats.json")

HORIZON = {"": 3, "短线": 5, "中线": 10, "长线": 20}
DEFAULT_H = 5
ACC_LABEL = {"acc_1790186079061": "账户E6D077", "main": "apk精选", "acc_1790471495857": "账户22CE7B", "quant_auto": "pc精选"}
WIN_T = 1.0     # 赚/win 阈值（%）：前向/浮盈收益 >=1% 才算「赚」
QUA_T = 0.1     # 合格/不亏 阈值（%）：真实交易费≈盈亏平衡0.07%(万1)~0.072%(万0.86)，免5+印花税0.05%单边+过户费万0.1双边；取整0.1%含微滑点


def _avg(xs):
    return sum(xs) / len(xs) if xs else 0.0


def _stats(rets):
    """三档口径（2026-10-09 用户确认）：
    亏: ret<QUA_T(0.5%)；合格/不亏: QUA_T<=ret<WIN_T；赚/win: ret>=WIN_T(1%)。
    赚率=win/n；合格率=qual/n；盈亏比=均值(>=WIN_T)/|均值(<QUA_T)|（0.5~1% 不入盈亏比分母）。
    """
    if not rets:
        return None
    n = len(rets)
    wins = [r for r in rets if r >= WIN_T]
    quals = [r for r in rets if r >= QUA_T]
    losses = [r for r in rets if r < QUA_T]
    avg = _avg(rets)
    winr = len(wins) / n * 100.0
    qualr = len(quals) / n * 100.0
    gp = _avg(wins)
    gl = -_avg(losses)
    pl = gp / gl if gl > 0 else None  # 无亏损(分母=0)→未定义；无盈利(分子=0)→0.0
    return {"n": n, "win%": round(winr, 1), "qual%": round(qualr, 1),
            "reliable": n >= 5,
            "hint": ("样本充足" if n >= 5 else f"样本不足(n={n}),仅供参考"),
            "avg%": round(avg, 2), "pl": round(pl, 2) if pl is not None else None,
            "win_n": len(wins), "qual_n": len(quals),
            "loss_avg%": round(-_avg(losses), 2) if losses else 0.0}



def _secid(code):
    code = str(code)
    if code.startswith(("sh", "sz")):
        return code
    if code.startswith("6"):
        return "sh" + code
    if code.startswith(("0", "3")):
        return "sz" + code
    return code

def _upload_cos(out):
    """将统计结果上传到 COS（key=workbench_stats.json），供 APK 统计 Tab 拉取。"""
    try:
        import cos_utils
        cfg = cos_utils.load_cloud_config()
        if not cos_utils.configured(cfg):
            print("COS 未配置，跳过上传")
            return
        body = json.dumps(out, ensure_ascii=False).encode("utf-8")
        host = "%s.cos.%s.myqcloud.com" % (cfg["bucket"], cfg["region"])
        st, _, _ = cos_utils.request(
            cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
            "put", "/workbench_stats.json",
            http_headers={"host": host, "Content-Type": "application/json"},
            body=body)
        print("COS 上传 workbench_stats.json -> HTTP", st)
    except Exception as e:
        print("上传失败:", e)


def _ambush_rets(bars, path, keys=("signal_today", "approach")):
    if not os.path.isfile(path):
        return []
    try:
        a = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = []
    for k in keys:
        items.extend(a.get(k) or [])
    if not items and isinstance(a, list):
        items = a
    rets = []
    for it in items:
        sec = it.get("code") or it.get("secid") or ""
        dt = it.get("date") or a.get("as_of") or a.get("generated_at") or ""
        if not sec or not dt:
            continue
        try:
            r = bars.ret_fwd(sec, dt, DEFAULT_H)
        except Exception:
            r = None
        if r is not None:
            rets.append(r)
    return rets


def _dividend_summary():
    """高股息概要（2026-10-29：与 APK 统计页「三、ETF/高股息/因子」对齐）。

    读 `data/_dividend_watch.json`（高息自算产物），返回命中数与 ≥5% 高息线条数。
    """
    try:
        p = os.path.join(ROOT, "data", "_dividend_watch.json")
        if not os.path.isfile(p):
            return None
        j = json.load(open(p, encoding="utf-8"))
        rows = j.get("rows") or []
        high = sum(1 for r in rows if (r.get("div_yield") or 0) >= 5.0)
        return {"n": len(rows), "high": high,
                "generated_at": j.get("generated_at", "")}
    except Exception:
        return None


def _patrol_rows(bars, limit=80):
    """巡诊行（信号票巡诊格式）：入选日/入选价 + D+1~D+5 日 low~high + 判定。
    数据源 _pick_reviews.json（_self_review 结算账本）；日线近似判定：
    区间最高价 >= 入选价*1.05 -> 成功；>=*1.01 -> 尚可；否则 失败。
    """
    p = os.path.join(HERE, "_records", "_pick_reviews.json")
    if not os.path.isfile(p):
        return []
    try:
        data = json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return []
    # 2026-11-06 用户口径：信号巡诊要「入选日期时分」。
    # PC 侧原始选股账本 _pick_ledger.jsonl 的 recorded_at 是当日选股记录时刻（最接近入选时刻），
    # 按 (secid, asof) 反查填 HH:mm；结算账本 evaluated_at 是事后结算时刻，不能用。
    entry_time = {}
    lp = os.path.join(HERE, "..", "data", "selection_records",
                      "engine_live", "_pick_ledger.jsonl")
    if os.path.isfile(lp):
        try:
            with open(lp, encoding="utf-8") as fh:
                for ln in fh:
                    try:
                        o = json.loads(ln)
                    except ValueError:
                        continue
                    d = str(o.get("asof") or "")
                    rec = str(o.get("recorded_at") or "")
                    if not d or len(rec) < 16:
                        continue
                    for pk in (o.get("picks") or []):
                        c = str((pk or {}).get("secid") or "")
                        if c and (c, d) not in entry_time:
                            entry_time[(c, d)] = rec[11:16]
        except OSError:
            pass
    rows = []
    for key, v in data.items():
        if not isinstance(v, dict):
            continue
        sec = v.get("secid") or ""
        asof = v.get("asof") or ""
        entry_s = v.get("entry") or ""
        if not sec or not asof or not entry_s:
            continue
        try:
            entry = float(entry_s)
        except ValueError:
            continue
        if entry <= 0:
            continue
        days = []
        try:
            snaps = bars.snaps(sec)
        except Exception:
            snaps = []
        idx = None
        for i, b in enumerate(snaps):
            if (b.get("date") or "") >= asof:
                idx = i
                break
        if idx is not None:
            for b in snaps[idx + 1: idx + 6]:
                lo = b.get("low")
                hi = b.get("high")
                dt = b.get("date")
                if lo is None or hi is None:
                    continue
                days.append({"date": dt, "lo": round(float(lo), 2), "hi": round(float(hi), 2)})
        maxhi = max((d["hi"] for d in days), default=0.0)
        max_gain = (maxhi / entry - 1) * 100.0 if maxhi > 0 else None
        judge = "—"
        if max_gain is not None and maxhi > 0:
            if maxhi >= entry * 1.05:
                judge = "成功"
            elif maxhi >= entry * 1.01:
                judge = "尚可"
            else:
                judge = "失败"
        minlo = min((d["lo"] for d in days), default=0.0)
        max_dd = (minlo / entry - 1) * 100.0 if minlo > 0 else None  # 区间最低点相对入选价的最大回撤(<0)
        rows.append({
            "name": v.get("name") or sec,
            "code": sec,
            "period": v.get("period") or "",
            "asof": asof,
            "entry_time": entry_time.get((sec, asof), ""),
            "entry": round(entry, 3),
            "days": days,
            "max_gain%": round(max_gain, 2) if max_gain is not None else None,
            "min_lo": round(minlo, 2) if minlo > 0 else None,
            "max_dd%": round(max_dd, 2) if max_dd is not None else None,
            "judge": judge,
            "src": v.get("src") or "",
        })
    rows.sort(key=lambda x: x["asof"], reverse=True)
    return rows[:limit]


def main():
    bars = _Bars()
    by_period = {}
    if os.path.isfile(LEDGER):
        for line in open(LEDGER, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            asof = d.get("asof")
            for p in (d.get("picks") or []):
                sec = p.get("secid") or ""
                period = p.get("period") or "?"
                if not sec or not asof:
                    continue
                h = HORIZON.get(period, DEFAULT_H)
                try:
                    r = bars.ret_fwd(sec, asof, h)
                except Exception:
                    r = None
                if r is not None:
                    by_period.setdefault(period, []).append(r)
    periods = []
    for period, rets in by_period.items():
        s = _stats(rets)
        if s:
            s["period"] = period
            s["fwd_horizon"] = HORIZON.get(period, DEFAULT_H)
            periods.append(s)
    periods.sort(key=lambda x: HORIZON.get(x["period"], 99))

    accounts = []
    if os.path.isfile(HOLDINGS):
        hs = json.load(open(HOLDINGS, encoding="utf-8"))
        g = {}
        for h in hs:
            if (h.get("qty") or 0) <= 0:
                continue
            g.setdefault(h.get("account") or "?", []).append(h)
        for acc, items in g.items():
            rets = []
            detail = []
            for h in items:
                code = h.get("code") or ""
                avg = h.get("avg") or 0
                qty = h.get("qty") or 0
                if not code or not avg:
                    continue
                try:
                    sn = bars.snaps(_secid(code))
                    cur = sn[-1].get("close") if sn else None
                except Exception:
                    cur = None
                if not cur:
                    continue
                pnl = (cur - avg) / avg * 100.0
                rets.append(pnl)
                cost = qty * avg
                detail.append({"code": code, "name": h.get("name") or code,
                               "pnl%": round(pnl, 2), "cost": round(cost, 1)})
            s = _stats(rets)
            if s:
                tot_cost = sum(d.get("cost", 0.0) for d in detail)
                net_abs = sum(d.get("cost", 0.0) * d["pnl%"] / 100.0 for d in detail)
                net_pct = (net_abs / tot_cost * 100.0) if tot_cost > 0 else 0.0
                s["net%"] = round(net_pct, 2)
                s["net_abs"] = round(net_abs, 1)
                s["account"] = acc
                s["id"] = acc          # 2026-10-29：APK 统计页按 id 匹配（main=APK精选 / quant_auto=PC精选）
                s["label"] = ACC_LABEL.get(acc, acc)
                s["holdings"] = detail
                accounts.append(s)

    # 2026-10-31：信号账本（抄底/ETF低吸/埋伏/高息/因子Top）每类的前向表现 ——
    # 这是「要不要给某类信号加分、乘多少系数」的唯一数据依据；顺手把当日产物同步进账本。
    try:
        import _signal_ledger as SL
        SL.sync_from_sources(datetime.date.today().isoformat(), verbose=False)
        sig_types = SL.stat(verbose=False).get("types") or {}
    except Exception as e:  # noqa: BLE001
        print("信号账本统计跳过:", e)
        sig_types = {}

    ambush = {
        "etf": _stats(_ambush_rets(bars, ETF_FILE)),
        "sector": _stats(_ambush_rets(bars, AMBUSH)),
    }
    patrol = _patrol_rows(bars)

    out = {
        "generated_at": datetime.date.today().strftime("%Y-%m-%d"),
        "by_period": periods,
        "by_account": accounts,
        "ambush": ambush,
        "signal_types": sig_types,
        "dividend": _dividend_summary(),
        "patrol": patrol,
        "th_win": WIN_T,
        "th_qual": QUA_T,
        "note": "赚率=收益≥%.2f%%笔/总笔；合格=收益≥%.2f%%笔/总笔（真实交易费≈盈亏平衡0.07%%，取整0.1%%含微滑点）；盈亏比=均值(≥赚)/|均值(<合格)|；前向窗口 3/短5/中10/长20；账户用未实现浮盈；巡诊=D+1~D+5 日高低区间判成功/尚可/失败。" % (WIN_T, QUA_T),
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("written:", OUT)
    print("周期:", [(s["period"], s["n"], s["win%"], s["qual%"], s["pl"]) for s in periods])
    print("账户:", [(s["label"], s["n"], s["win%"], s["qual%"], s["pl"]) for s in accounts])
    print("埋伏 etf/sector:",
          {k: (v["n"], v["win%"], v["pl"]) if v else None for k, v in ambush.items()})
    print("巡诊:", len(patrol), "rows")
    if "--upload" in sys.argv:
        _upload_cos(out)


if __name__ == "__main__":
    main()
