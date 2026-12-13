# -*- coding: utf-8 -*-
"""工作台 短线/中线/长线 胜率&盈亏比 + 各账户 + ETF/板块埋伏 统计。
点4（2026-10-08）：量化选股->数据 新增统计 Tab 的 PC 聚合端。
输出 data/backtest/stats/workbench_stats.json 供 APK 新 Tab 拉取。
口径：前向收益复用 _review_tools._Bars.ret_fwd（与信号票巡诊/选股复盘同口径）；
胜率=盈利笔/总笔；盈亏比=均值盈利/|均值亏损|（_consensus_bt 口径）。
"""
import os, json, sys, datetime
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from util import bootstrap as _bs_path 
_bs_path.ensure_path()
from review.review_tools import _Bars
from util.prod_paths import bt_stats_dir  # noqa: E402

LEDGER = os.path.join(ROOT, "data", "selection_records", "engine_live", "pick_ledger.jsonl")
HOLDINGS = os.path.join(ROOT, "data", "holdings.json")
AMBUSH = os.path.join(ROOT, "data", "picks", "ambush_live_picks.json")
ETF_FILE = os.path.join(ROOT, "data", "picks", "etf_live_picks.json")
OUT = os.path.join(bt_stats_dir(), "workbench_stats.json")

HORIZON = {"": 3, "短线": 5, "中线": 10, "长线": 20}
DEFAULT_H = 5
ACC_LABEL = {"acc_1790186079061": "账户E6D077", "main": "apk精选", "acc_1790471495857": "账户22CE7B", "quant_auto": "pc精选"}
WIN_T = 1.0     # 赚/win 阈值（%）：前向/浮盈收益 >=1% 才算「赚」
QUA_T = 0.1     # 合格/不亏 阈值（%）：真实交易费≈盈亏平衡0.07%(万1)~0.072%(万0.86)，免5+印花税0.05%单边+过户费万0.1双边；取整0.1%含微滑点



def _load_ambush_eff():
    """读 screen/ambush_bt.py 产物；缺文件返回 None（统计页该段自动隐藏）。"""
    try:
        p = os.path.join(ROOT, "data", "stats", "ambush_eff_bt.json")
        if os.path.isfile(p):
            d = json.load(open(p, encoding="utf-8"))
            return {"generated": d.get("generated"), "fwd": d.get("fwd"),
                    "groups": d.get("groups") or {}}
    except Exception:  # noqa: BLE001
        pass
    return None


def _radar_eff():
    """雷达 TOP10 历史快照的信号效益（D+1~D+5 最高价/收盘双口径）。"""
    try:
        from screen import ambush_rank as AR
        return AR.radar_eff()
    except Exception:  # noqa: BLE001
        return None

def _avg(xs):
    return sum(xs) / len(xs) if xs else 0.0


def stats_archive(rets):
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
        from cloud import cos_utils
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

    2026-11-09 用户需求扩展：
    · `top`：命中名单前 10（统计页要「具体选了哪些股」，不再只给命中数）；
    · `picks`：精选 ≤5 只（dividend_selection.json，入选后长期跟踪）；
    · `track`：每 10 个交易日一次的价格快照（data/dividend_track.json，≥1 年 ≈ 25+ 次）；
    · `replacements`：换仓记录（data/_dividend_replacements.jsonl，最近 10 条）。
    """
    try:
        p = os.path.join(ROOT, "data", "picks", "dividend_watch.json")
        if not os.path.isfile(p):
            return None
        j = json.load(open(p, encoding="utf-8"))
        rows = j.get("rows_all") or j.get("rows") or []   # 用全量命中池，n/high 更准确
        high = sum(1 for r in rows if (r.get("div_yield") or 0) >= 5.0)
        d = {"n": len(rows), "high": high,
             "generated_at": j.get("generated_at", ""),
             "top": [{"name": r.get("name", ""), "code": r.get("code", ""),
                      "price": r.get("price"), "div_yield": r.get("div_yield"),
                      "grade": r.get("grade"), "pos60": r.get("pos60")}
                     for r in rows[:10]]}
        sel = None
        try:
            sel = json.load(open(os.path.join(ROOT, "data", "picks", "dividend_selection.json"),
                                 encoding="utf-8"))
        except Exception:  # noqa: BLE001
            sel = None
        if sel:
            d["picks"] = sel.get("picks") or []
            d["picks_updated"] = sel.get("updated", "")
            # groups 元信息来自 dividend_selection.json（三组标题/顺序单一事实源），双端不猜
            d["groups"] = sel.get("groups") or [
                {"key": "精选",      "title": "💰 高息精选（综合分最高 · 入选后长期跟踪）", "sep": True},
                {"key": "最高股息",  "title": "📈 最高股息率", "sep": True},
                {"key": "最高派息率", "title": "💸 最高派息率", "sep": True},
            ]
        try:
            trk = json.load(open(os.path.join(ROOT, "data", "dividend_track.json"),
                                 encoding="utf-8"))
            d["track"] = (trk.get("snapshots") or [])[-30:]   # 全量保留，统计页只带最近 30 次
            d["track_interval"] = 10
        except Exception:  # noqa: BLE001
            pass
        try:
            rp = os.path.join(ROOT, "data", "_dividend_replacements.jsonl")
            if os.path.isfile(rp):
                lines = [ln.strip() for ln in open(rp, encoding="utf-8") if ln.strip()]
                d["replacements"] = [json.loads(x) for x in lines[-10:]]
        except Exception:  # noqa: BLE001
            pass
        return d
    except Exception:
        return None


def _radar_section():
    """雷达 TOP10 + 入榜后 5 日走势（2026-11-09 用户需求 #2）。

    数据源 `_ambush_rank`：当前 TOP10（read data/picks/ambush_top5.json，无则现算）+
    `track_stats()`（首次入榜日/入榜价/现价/D+1~D+5，来自 radar_top10_hist.jsonl 快照）。
    """
    try:
        from screen import ambush_rank as AR 
    except Exception as e:  # noqa: BLE001
        print("雷达段跳过（_ambush_rank 导入失败）:", e)
        return None
    items = None
    try:
        p = os.path.join(ROOT, "data", "picks", "ambush_top5.json")
        if os.path.isfile(p):
            j = json.load(open(p, encoding="utf-8"))
            if (j.get("generated_at") or "")[:10] == datetime.date.today().isoformat():
                items = j.get("items") or []
    except Exception:  # noqa: BLE001
        items = None
    if not items:
        try:
            items = AR.rank(10)
        except Exception as e:  # noqa: BLE001
            print("雷达现算失败:", e)
            return None
    if not items:
        return None
    try:
        track = AR.track_stats(items)
    except Exception as e:  # noqa: BLE001
        print("雷达走势统计失败:", e)
        track = []
    return {"items": [{"code": r.get("code"), "name": r.get("name", ""),
                       "score": r.get("score"), "price": r.get("price")} for r in items],
            "track": track,
            "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}


def _first_limit_section():
    """首板（第一次涨停）后 D+1~D+5 实绩（2026-11-09 §58，用户要求加进统计页）。

    数据源 `data/stats/first_limit_bt.json`（first_limit_bt.py 产物）；
    超过 7 天自动重算（kline_store 每日更新，重算 ≈ 秒级）。
    """
    p = os.path.join(ROOT, "data", "stats", "first_limit_bt.json")
    j = None
    try:
        j = json.load(open(p, encoding="utf-8"))
        ts = str(j.get("ts", ""))[:10]
        if not ts or (datetime.date.today() - datetime.date.fromisoformat(ts)).days > 7:
            j = None
    except Exception:  # noqa: BLE001
        j = None
    if j is None:
        try:
            from bt.pattern import first_limit_bt as FL 
            FL.run()
            j = json.load(open(p, encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            print("首板统计跳过:", e)
            return None
    # 2026-11-10 用户需求①：把 2008~今「按年连板率 + 合格/良/优秀率」透传给 APK 统计页
    return {
        "rows": j.get("rows") or {},
        "by_year": j.get("rows_by_year_W5") or {},
        "since": j.get("since", ""),
        "stocks": j.get("stocks", 0),
        "ts": j.get("ts", ""),
        "caliber": j.get("caliber", ""),
    }


def _patrol_rows(bars, limit=80):
    """巡诊行（信号票巡诊格式）：入选日/入选价 + D+1~D+5 日 low~high + 判定。
    数据源 pick_reviews.json（_self_review 结算账本）；日线近似判定：
    区间最高价 >= 入选价*1.05 -> 成功；>=*1.01 -> 尚可；否则 失败。
    """
    p = os.path.join(HERE, "records", "pick_reviews.json")
    if not os.path.isfile(p):
        return []
    try:
        data = json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return []
    # 2026-11-06 用户口径：信号巡诊要「入选日期时分」。
    # PC 侧原始选股账本 pick_ledger.jsonl 的 recorded_at 是当日选股记录时刻（最接近入选时刻），
    # 按 (secid, asof) 反查填 HH:mm；结算账本 evaluated_at 是事后结算时刻，不能用。
    entry_time = {}
    lp = os.path.join(HERE, "..", "data", "selection_records",
                      "engine_live", "pick_ledger.jsonl")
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


def _hold_age_gate():
    """持仓年龄闸门参数（单一事实源 = smalltools/screen/hold_age.py）。"""
    try:
        from screen import hold_age as HA 
        return HA.MIN_HOLD_DAYS, HA.LOSS_GATE
    except ImportError:
        return 3, -3.0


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
        s = stats_archive(rets)
        if s:
            s["period"] = period
            s["fwd_horizon"] = HORIZON.get(period, DEFAULT_H)
            periods.append(s)
    periods.sort(key=lambda x: HORIZON.get(x["period"], 99))

    accounts = []
    new_excluded = []   # 2026-11-11：被持仓年龄闸门挡下的新仓/浅亏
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
                _d = {"code": code, "name": h.get("name") or code,
                      "pnl%": round(pnl, 2), "cost": round(cost, 1)}
                try:
                    from screen import hold_age as HA 
                    _d.update(HA.annotate(h, pnl))
                    if _d.get("unwind_gate") != "eligible":
                        new_excluded.append({
                            "code": code, "name": _d["name"],
                            "held_days": _d.get("held_days"),
                            "buy_date": _d.get("buy_date"),
                            "excluded_reason": _d.get("excluded_reason", "")})
                except ImportError:
                    pass
                detail.append(_d)
            s = stats_archive(rets)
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
        from signals import signal_ledger as SL 
        SL.sync_from_sources(datetime.date.today().isoformat(), verbose=False)
        sig_types = SL.stat(verbose=False).get("types") or {}
    except Exception as e:  # noqa: BLE001
        print("信号账本统计跳过:", e)
        sig_types = {}

    ambush = {
        "etf": stats_archive(_ambush_rets(bars, ETF_FILE)),
        "sector": stats_archive(_ambush_rets(bars, AMBUSH)),
    }
    patrol = _patrol_rows(bars)

    out = {
        "generated_at": datetime.date.today().strftime("%Y-%m-%d"),
        "by_period": periods,
        "by_account": accounts,
        "ambush": ambush,
        "radar_eff": _radar_eff(),
        # 2026-12-05：埋伏三类信号的 16 年回测效益（抄底/共振/叠加），APK 统计页直接展示
        "ambush_eff": _load_ambush_eff(),
        "signal_types": sig_types,
        "dividend": _dividend_summary(),
        "radar": _radar_section(),
        "first_limit": _first_limit_section(),
        "patrol": patrol,
        # 2026-11-11：统计与选股口径对齐 —— 今天刚买的票不当套牢盘分析
        "unwind_gate": {
            "min_hold_days": (_hold_age_gate()[0]),
            "loss_gate": (_hold_age_gate()[1]),
            "n_new_excluded": len(new_excluded),
            "held_days_field": "by_account[].holdings[].held_days",
            "excluded_reason_field": "by_account[].holdings[].excluded_reason",
            "excluded": new_excluded[:20],
            "note": "T+%d 内新仓或浮亏未达 %.1f%% 不产出解套/摊薄/回本/补仓文案；"
                    "买入日缺失按存量老仓处理。"
                    % (_hold_age_gate()[0], _hold_age_gate()[1]),
        },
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
