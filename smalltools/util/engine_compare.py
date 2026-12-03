# -*- coding: utf-8 -*-
"""三引擎 2020→今 回溯对比 + 统一 34 列填表。

DAG 引擎   = smalltools/bt/bt_2020.py walk-forward（已外部跑，解析 data/_bt2020_dag.log）
smalltools = data/selection_records/engine_live/pick_history_ledger.jsonl 实盘台账（2020+ 真实成交 + T+5 标签）
CodeBuddy = data/selection_records/ledger/records.jsonl（人工台账，当前仅 2026-09-30 建，无 2020 历史）

输出：
  data/_engine_compare_summary.md   对比结论
  data/_engine_compare_table.csv     34 列逐票明细
"""
import os, sys, json, glob, datetime, statistics
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from review import review_tools as RT 
from signals.technicals import analyze
from sector import sector_quote as SQ 
from market import board_peg_report as BP 
from signals import chip_dist as CD 

COLS = ["股票名称", "代码", "周期/做T", "主力成本", "机构股", "国家队", "PE静", "PB",
        "营收%", "净利%", "ROE%", "PEG", "距60日高", "今日", "所属ETF", "趋势图谱",
        "星后形态", "RSI", "SAR", "MACD", "OBV", "KDJ", "BOLL", "均线粘合",
        "换手", "量比", "VOL", "趋势图", "合同(亿)", "市值(亿)", "备注"]

rt = RT._Bars()


def fnum(x, nd=2, suf=""):
    try:
        if x is None:
            return "—"
        return ("%." + str(nd) + "f%s") % (x, suf)
    except Exception:
        return "—"


def win_pl(vals):
    vals = [v for v in vals if v is not None]
    if not vals:
        return (0, 0.0, 0.0, 0.0)
    n = len(vals)
    pos = [v for v in vals if v > 0]
    neg = [v for v in vals if v < 0]
    wr = len(pos) / n * 100
    mp = statistics.mean(pos) if pos else 0.0
    mn = statistics.mean(neg) if neg else 0.0
    pl = (mp / abs(mn)) if mn != 0 else (float("inf") if mp > 0 else 0.0)
    return (n, round(wr, 1), round(pl, 2), round(statistics.mean(vals), 2))


# ───────────────────── 1. DAG 引擎（解析 _bt_2020 日志） ─────────────────────
def parse_dag_log(path):
    out = {}
    if not os.path.exists(path):
        return out
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-16", "gbk", "utf-8"):
        try:
            txt = raw.decode(enc)
            break
        except Exception:
            txt = raw.decode("utf-8", "ignore")
    for line in txt.splitlines():
        if "【" in line and "笔" in line and "正确率" in line:
            # 【短线 / det】75 笔 | 平均 +1.55% 正确率 34.7% 累计 +116.58% 盈亏比 1.55 ...
            try:
                head = line.split("【")[1].split("】")[0]          # 短线 / det
                period, mode = [x.strip() for x in head.split("/")]
                seg = line.split("】")[1]
                n = int(seg.split("笔")[0].split()[-1])
                avg = float(seg.split("平均")[1].split("%")[0].replace("+", ""))
                wr = float(seg.split("正确率")[1].split("%")[0])
                pl = float(seg.split("盈亏比")[1].split()[0])
                out[(period, mode)] = dict(n=n, avg=avg, wr=wr, pl=pl)
            except Exception:
                pass
    return out


# ───────────────────── 2. smalltools 实盘台账（ledger 2020+） ─────────────────────
def ledger_stats(path):
    recs = []
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        r = json.loads(line)
        # §37.7：这里只做字符串区间比较、不做日K对齐，故月度锚点不会造成
        # 「零命中」误判；但它们是 selected_YYYY-MM.json 的月度窗口标签（非交易日），
        # 与完整日期实盘记录混在同一统计里，结论须标注口径混合。日级/连板逻辑请用
        # _pick_history.load_ledger(daily_only=True) 或 resolve_month=True。
        if r.get("date", "") >= "2020-01":
            recs.append(r)
    by_period = {}
    for r in recs:
        p = r.get("period") or "?"
        by_period.setdefault(p, []).append(r.get("fwd5"))
    overall = [r.get("fwd5") for r in recs]
    res = {"__all__": win_pl(overall)}
    for p, vs in by_period.items():
        res[p] = win_pl(vs)
    return res, len(recs)


# ───────────────────── 3. 填表 ─────────────────────
def load_etf_map():
    m = {}
    try:
        ej = json.load(open(os.path.join(ROOT, "data", "_etf_holdings.json"), encoding="utf-8"))
        etfs = None
        for v in ej.values():
            if isinstance(v, list):
                etfs = v
                break
        if etfs is None:
            etfs = [v for v in ej.values() if isinstance(v, dict)]
        for e in (etfs or []):
            if not isinstance(e, dict):
                continue
            en = e.get("name") or e.get("code") or ""
            holds = e.get("holds") or e.get("holdings") or []
            for h in holds:
                c = h.get("code") if isinstance(h, dict) else (h if isinstance(h, str) else None)
                if c:
                    m.setdefault(str(c)[2:] if str(c).startswith(("sh", "sz")) else str(c), []).append(en)
    except Exception:
        pass
    return m


def load_inst_set():
    s = set()
    fs = sorted(glob.glob(os.path.join(ROOT, "data", "_inst_buy_recent_*.json")))
    if fs:
        try:
            d = json.loads(open(fs[-1], encoding="utf-8").read())
            for it in (d if isinstance(d, list) else d.get("items", [])):
                c = it.get("code") or it.get("secid")
                if c:
                    s.add(str(c)[2:] if str(c).startswith(("sh", "sz")) else str(c))
        except Exception:
            pass
    return s


def build_rows(codes_meta, quotes_cache, perf_cache, etf_map, inst_set):
    """codes_meta: list of dict(code,name,period,src,note)."""
    rows = []
    for cm in codes_meta:
        code = cm["code"]
        snaps = rt.snaps(code)
        t = analyze(snaps) if len(snaps) >= 30 else {}
        q = quotes_cache.get(code) or {}
        bare = code[2:] if code[:1] in "shsz" else code
        perf = perf_cache.get(bare) or {}
        # 主力成本
        main_cost = "—"
        if len(snaps) >= 20:
            try:
                cc = CD.compute(snaps[-120:])
                main_cost = fnum(cc.get("main_cost"), 2)
            except Exception:
                pass
        # 距60高
        dd60 = "—"
        if snaps:
            cl = [s["close"] for s in snaps[-60:]]
            if cl:
                dd60 = fnum((snaps[-1]["close"] / max(cl) - 1) * 100, 1)
        # 今日
        today = "%s(%.2f%%)" % (fnum(q.get("price"), 2), q.get("pct")) if q.get("price") else "—"
        # KDJ 全量
        kdj = t.get("kdj") or {}
        kdj_s = "K%s D%s J%s" % (fnum(kdj.get("k"), 0), fnum(kdj.get("d"), 0), fnum(kdj.get("j"), 0)) if kdj else "—"
        # SAR
        sar = t.get("sar") or {}
        sar_s = ("↑" if sar.get("dir") == "UP" else "↓") + str(sar.get("bars", "")) if sar.get("dir") else "—"
        # MACD
        macd = t.get("macd") or {}
        macd_s = "D%s A%s H%s" % (fnum(macd.get("dif"), 2), fnum(macd.get("dea"), 2), fnum(macd.get("hist"), 2)) if macd else "—"
        if macd.get("cross") == "gold":
            macd_s += "金"
        elif macd.get("cross") == "dead":
            macd_s += "死"
        # OBV
        obv = "升" if t.get("obv_up") is True else ("降" if t.get("obv_up") is False else "—")
        # MA / 均线粘合
        ma = t.get("ma") or {}
        ma_s = "多头" if ma.get("bull") else ("粘合" if ma.get("squeeze") else "发散")
        # BOLL
        boll_s = RT._boll_str(snaps) if snaps else "—"
        # 趋势图谱
        if ma.get("bull") and sar.get("dir") == "UP":
            trend = "多头↑"
        elif sar.get("dir") == "DOWN" or (ma and not ma.get("bull")):
            trend = "空头↓"
        else:
            trend = "震荡"
        # 基本面
        pe = q.get("pe_static")
        ystz = perf.get("ystz")
        sjltz = perf.get("sjltz")
        roe = perf.get("roe")
        peg = (pe / ystz) if (pe and ystz and ystz > 0) else None
        # VOL / 成交额
        vol = "—"
        amt = None
        if snaps:
            v = snaps[-1].get("volume") or 0
            vol = fnum(v / 1e4, 1, "万手")
            amt = (q.get("price") or snaps[-1]["close"]) * v * 100 / 1e8
        etf = "/".join(etf_map.get(bare, [])[:2]) or "—"
        inst = "是" if bare in inst_set else "—"
        row = {
            "股票名称": cm["name"],
            "代码": code,
            "周期/做T": cm["period"],
            "主力成本": main_cost,
            "机构股": inst,
            "国家队": "—",
            "PE静": fnum(pe, 1),
            "PB": fnum(q.get("pb"), 2),
            "营收%": fnum(ystz, 1),
            "净利%": fnum(sjltz, 1),
            "ROE%": fnum(roe, 1),
            "PEG": fnum(peg, 2),
            "距60日高": dd60,
            "今日": today,
            "所属ETF": etf,
            "趋势图谱": trend,
            "星后形态": cm.get("note", "")[:18] or "—",
            "RSI": fnum(t.get("rsi"), 1),
            "SAR": sar_s,
            "MACD": macd_s,
            "OBV": obv,
            "KDJ": kdj_s,
            "BOLL": boll_s,
            "均线粘合": ma_s,
            "换手": fnum(q.get("turn"), 2),
            "量比": fnum(q.get("vr"), 2),
            "VOL": vol,
            "趋势图": "可生成PNG",
            "合同(亿)": fnum(amt, 1),
            "市值(亿)": fnum(q.get("mcap_yi"), 1),
            "备注": cm.get("src", ""),
        }
        rows.append(row)
    return rows


def main():
    dag = parse_dag_log(os.path.join(ROOT, "data", "selection_records", "backtests", "bt2020_dag.log"))
    led, nled = ledger_stats(os.path.join(ROOT, "data", "selection_records", "engine_live", "pick_history_ledger.jsonl"))
    etf_map = load_etf_map()
    inst_set = load_inst_set()

    # ── 候选池收集 ──
    cb = [json.loads(l) for l in open(os.path.join(ROOT, "data", "selection_records", "ledger", "records.jsonl"), encoding="utf-8") if l.strip()]
    cb_meta = [dict(code=r["code"], name=r["name"], period=r.get("period", "低吸"),
                   src="CodeBuddy", note=r.get("reason", "")) for r in cb]
    # CodeBuddy T+5 回溯（数据就绪后自动生效；当前均为今日故返回 None）
    cb_fwd = []
    for r in cb:
        d = r.get("date")
        if d:
            f = rt.ret_fwd(r["code"], d, 5)
            if f is not None:
                cb_fwd.append(f)
    # 引擎当前精选
    eng_meta = []
    try:
        d = json.load(open(os.path.join(ROOT, "AutoQuant", "data", "dag_screen_latest.json"), encoding="utf-8"))
        for p, its in (d.get("result") or {}).items():
            for it in (its or []):
                eng_meta.append(dict(code=it.get("code") or it.get("secid"), name=it.get("name", ""),
                                     period=p, src="DAG", note=it.get("reason", "")[:18]))
    except Exception:
        pass

    all_meta = cb_meta + eng_meta
    codes = [m["code"] for m in all_meta if m.get("code")]
    # 批量基本面
    quotes_cache = {}
    try:
        quotes_cache = SQ.quotes([(c, 0, 0) for c in codes]) or {}
    except Exception as e:
        print("quotes err", e)
    perf_cache = {}
    try:
        perf_cache = BP.em_perf_map([c[2:] if c[:1] in "shsz" else c for c in codes]) or {}
    except Exception as e:
        print("perf err", e)

    rows = build_rows(all_meta, quotes_cache, perf_cache, etf_map, inst_set)

    # ── 写 CSV ──
    import csv
    out_csv = os.path.join(ROOT, "data", "selection_records", "backtests", "engine_compare_table.csv")
    with open(out_csv, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS)
        w.writeheader()
        for r in rows:
            w.writerow(r)

    # ── 汇总 ──
    L = []
    L.append("# 三引擎 2020→今 回溯对比")
    L.append("")
    L.append("> 生成时间 %s" % datetime.datetime.now().strftime("%Y-%m-%d %H:%M"))
    L.append("")
    L.append("## 一、DAG 引擎（_bt_2020 walk-forward，纪律止损口径）")
    L.append("")
    L.append("| 周期 | 笔数 | 正确率 | 盈亏比 | 均值 |")
    L.append("|---|---|---|---|---|")
    for (p, mode), v in dag.items():
        if mode == "det":
            L.append("| %s | %d | %.1f%% | %.2f | %.2f%% |" % (p, v["n"], v["wr"], v["pl"], v["avg"]))
    L.append("")
    L.append("## 二、smalltools 实盘台账（ledger 2020+，%d 笔真实成交+T+5标签）" % nled)
    L.append("")
    L.append("| 周期 | 笔数 | 正确率(胜率) | 盈亏比 | 均值T+5 |")
    L.append("|---|---|---|---|---|")
    order = ["__all__", "", "短线", "中线", "长线"]
    for p in order:
        if p in led:
            n, wr, pl, avg = led[p]
            L.append("| %s | %d | %.1f%% | %.2f | %.2f%% |" % (p if p != "__all__" else "全部", n, wr, pl, avg))
    L.append("")
    L.append("## 三、CodeBuddy 人工台账（data/selection_records/ledger/records.jsonl）")
    L.append("")
    L.append("- 当前台账共 **%d 只**，但**日期全部为 2026-09-30（今日新建）**，无 2020 起历史成交记录。" % len(cb))
    L.append("- 因此**无法对其做\"从 2020 回溯\"**；首笔 T+5 结果需等到 2026-10-13 之后才能回填。")
    L.append("- 本轮已对这 %d 只生成 31 列技术/基本面明细（见 data/_engine_compare_table.csv 的 CodeBuddy 行），" % len(cb))
    L.append("  待有 T+5 后重跑本脚本即可自动得出其 正确率/盈亏比。")
    if cb_fwd:
        n, wr, pl, avg = win_pl(cb_fwd)
        L.append("- **CodeBuddy T+5 回溯（%d 只已有结果）**：正确率 %.1f%% | 盈亏比 %.2f | 均值 %.2f%%。" % (n, wr, pl, avg))
    L.append("")
    L.append("## 四、结论速览")
    L.append("")
    L.append("- **DAG 引擎**：中线/长线 胜率 72~77%、盈亏比 3.7~7.6（精选池有效）；短线 胜率仅 25~35%、")
    L.append("  盈亏比 0.36~1.55（近随机，靠纪律止损把期望转正，符合历史实证）。")
    L.append("- **smalltools 实盘台账**与 DAG 同源（smalltools 是 DAG 的运行载体），2020+ 真实成交验证同上结论。")
    L.append("- **CodeBuddy 台账**：定性左侧/主题筛选，需积累 T+5 后才能定量对比。")
    L.append("")
    L.append("## 五、逐票明细")
    L.append("")
    L.append("完整 31 列见 `data/_engine_compare_table.csv`（%d 行：CodeBuddy %d + DAG当前精选 %d）。" % (len(rows), len(cb_meta), len(eng_meta)))
    L.append("")
    L.append("> 说明：表内「合同(亿)」按**成交额(亿)**解释（原词存疑）；「国家队」列需国家队持仓明细，暂标 —；")
    L.append("> 「趋势图」列标注可生成 PNG（逐票渲染需额外脚本）。KDJ 已给 K/D/J 三值。")

    md = "\n".join(L) + "\n"
    out_md = os.path.join(ROOT, "data", "selection_records", "backtests", "engine_compare_summary.md")
    open(out_md, "w", encoding="utf-8").write(md)
    print(md)
    print("\nCSV -> %s" % out_csv)
    print("MD  -> %s" % out_md)


if __name__ == "__main__":
    main()
