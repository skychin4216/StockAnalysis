# -*- coding: utf-8 -*-
"""2015 股灾反弹板块复盘 + 主力启动前兆检验（离线，复用 kline_store + board_index）。

数据底座：
  - 上证/深证/创业板指数：kline_store 内含 2008→2026 全历史（含 2015）。
  - 板块：board_index.json 行业/概念 → 成分股，合成等权指数（仅取 2015 前后有数据的成分）。

要回答的问题（用户 2026-10-18 直播「抄底中的主力启动思路」）：
  1. 2015 市场底(2015-08-26)触底反弹后，哪些板块先反弹(贝塔)、哪些成为持续主线(阿尔法)？
  2. 结合板块轮动，能否在「主力启动前」分辨出前兆？
     → 检验：底部附近板块相对强度(RS) / 抗跌度，能否预测其后 60 日持续领涨？
       · RS@底部 预测 r60 ？  · RS@+10日 / +20日 预测 r60 ？（验证"第二波才出主线"）

注：kline_store 为 688 只精选池（旧 ETF/机构池+双创核心），含较多 2015 后上市股；
    故 2015 样本偏向前期大盘/老股，结论为方向性参考而非全市场普查。
"""
import os, sys, json, math
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, HERE)
from _kline_store import load_store

STORE = load_store()
D = os.path.join(ROOT, "data")

PEAK = "2015-06-12"          # 上证 5178 见顶
BOTTOM_WIN = ("2015-06-01", "2015-10-01")
HORIZONS = [10, 20, 60]


def closes_of(code):
    e = STORE.get(code)
    if not e:
        return {}
    return {s["date"]: float(s.get("close") or 0)
            for s in (e.get("snaps") or []) if s.get("close")}


# ---- 日历（用上证全样本日作为统一交易日历） ----
SH = closes_of("sh000001")
ALLD = sorted(SH.keys())
POS = {d: i for i, d in enumerate(ALLD)}


def date_at(pos):
    return ALLD[pos] if 0 <= pos < len(ALLD) else None


# ---- 2015 底部检测 ----
win = [d for d in ALLD if BOTTOM_WIN[0] <= d <= BOTTOM_WIN[1]]
BOTTOM = min(win, key=lambda d: SH[d])
BPOS = POS[BOTTOM]
print("=" * 70)
print("2015 股灾：上证见顶 %s(%.0f) → 市场底 %s(%.0f)，区间最大回撤 %.1f%%"
      % (PEAK, SH.get(PEAK, float('nan')), BOTTOM, SH[BOTTOM],
         (SH[PEAK] - SH[BOTTOM]) / SH[PEAK] * 100))
print("=" * 70)


# ---- 板块合成等权指数 ----
bi = json.load(open(os.path.join(D, "board_index.json"), encoding="utf-8"))
secmap = {}
for key in ("industry", "subindustry", "concept"):
    for name, lst in (bi.get(key) or {}).items():
        secmap.setdefault(name, [])
        for c in lst:
            if c not in secmap[name]:
                secmap[name].append(c)

MIN_CONST = 3
sectors = {}  # name -> {date: syn_val}
for name, cons in secmap.items():
    dmap = defaultdict(list)
    n_ok = 0
    for c in cons:
        cm = closes_of(c)
        if not cm:
            continue
        for d, v in cm.items():
            dmap[d].append(v)
    if len(dmap) < 30:
        continue
    # 要求底部日与底部+60日均有 ≥MIN_CONST 成分
    if len(dmap.get(BOTTOM, [])) < MIN_CONST:
        continue
    if len(dmap.get(date_at(BPOS + 60), [])) < MIN_CONST:
        continue
    syn = {d: sum(v) / len(v) for d, v in dmap.items()}
    sectors[name] = syn

print("参与复盘板块数(≥%d 成分且覆盖 2015): %d" % (MIN_CONST, len(sectors)))


def syn_ret(syn, from_d, to_d):
    a = syn.get(from_d)
    b = syn.get(to_d)
    if not a or not b or a == 0:
        return None
    return b / a - 1.0


def syn_ret_pos(syn, from_pos, to_pos):
    return syn_ret(syn, date_at(from_pos), date_at(to_pos))


# ---- 各板块前/后向收益 ----
rows = []
for name, syn in sectors.items():
    r = {}
    ok = True
    for h in HORIZONS:
        v = syn_ret_pos(syn, BPOS, BPOS + h)
        if v is None:
            ok = False
            break
        r[h] = v
    if not ok:
        continue
    # 前兆特征
    dr_peak = syn_ret(syn, PEAK, BOTTOM)              # 见顶→底 跌幅（越小越抗跌）
    mom20_b = syn_ret_pos(syn, BPOS - 20, BPOS)      # 底部前 20 日动量
    rs_b = (mom20_b - syn_ret_pos(SH, BPOS - 20, BPOS)) if mom20_b is not None else None
    rs10 = syn_ret_pos(SH, BPOS, BPOS + 10)
    rs20 = syn_ret_pos(SH, BPOS, BPOS + 20)
    rs_b_sector = syn_ret_pos(syn, BPOS, BPOS + 10) if syn_ret_pos(syn, BPOS, BPOS + 10) is not None else None
    rs10_sector = syn_ret_pos(syn, BPOS + 10, BPOS + 20)
    rs20_sector = syn_ret_pos(syn, BPOS + 20, BPOS + 40)
    rows.append({
        "name": name, "n": len(secmap[name]),
        "r10": r[10], "r20": r[20], "r60": r[60],
        "dd_peak": dr_peak, "mom20_b": mom20_b, "rs_b": rs_b,
        "rs10_s": rs10_sector, "rs20_s": rs20_sector,
    })

print("板块样本(有效):", len(rows))


# ---- 指数对照 ----
def idx_ret(code, h):
    m = closes_of(code)
    a = m.get(BOTTOM)
    b = m.get(date_at(BPOS + h))
    return (b / a - 1) if (a and b) else None


print("\n指数自底部反弹：")
for c, nm in [("sh000001", "上证"), ("sz399001", "深证"), ("sz399006", "创业板")]:
    print("  %s r10=%.1f%% r20=%.1f%% r60=%.1f%%" % (
        nm, (idx_ret(c, 10) or 0) * 100, (idx_ret(c, 20) or 0) * 100, (idx_ret(c, 60) or 0) * 100))


# ---- 排名表 ----
def rank_table(key, title, topn=15):
    s = sorted(rows, key=lambda x: x[key], reverse=True)
    print("\n%s（前 %d，共 %d 板块）" % (title, topn, len(s)))
    print("  %-22s %8s %8s %8s" % ("板块", "r10", "r20", "r60"))
    for x in s[:topn]:
        print("  %-22s %7.1f%% %7.1f%% %7.1f%%" % (x["name"][:22], x["r10"]*100, x["r20"]*100, x["r60"]*100))


rank_table("r10", "① 第一波领涨（底部+10日，偏贝塔）")
rank_table("r60", "② 持续主线（底部+60日，偏阿尔法）")


# ---- 检验：第一波领涨 ≠ 最终主线？ ----
def spearman(a, b):
    n = len(a)
    if n < 3:
        return None
    ra = sorted(range(n), key=lambda i: a[i])
    rb = sorted(range(n), key=lambda i: b[i])
    rank_a = [0]*n; rank_b = [0]*n
    for i, idx in enumerate(ra): rank_a[idx] = i
    for i, idx in enumerate(rb): rank_b[idx] = i
    da = [rank_a[i] - (n-1)/2 for i in range(n)]
    db = [rank_b[i] - (n-1)/2 for i in range(n)]
    num = sum(da[i]*db[i] for i in range(n))
    den = math.sqrt(sum(d*d for d in da) * sum(d*d for d in db))
    return num/den if den else None


r10_list = [x["r10"] for x in rows]
r60_list = [x["r60"] for x in rows]
print("\n③ 假设检验：第一波领涨(r10) vs 持续主线(r60)")
print("  Spearman(r10排名, r60排名) = %.3f  → %s" % (
    spearman(r10_list, r60_list),
    "强相关(第一波≈主线)" if abs(spearman(r10_list, r60_list) or 0) > 0.5 else "弱相关(第一波≠主线，印证直播观点)"))

# 前兆预测力：RS@底 / RS@+10 / RS@+20 各自与 r60 的相关
print("\n④ 主力启动前兆检验：板块前兆特征 → 预测其后 60 日持续领涨(r60)")
for feat, label in [("rs_b", "RS@底部(底部前20日相对强度)"),
                    ("rs10_s", "RS@+10日(首弹后相对强度)"),
                    ("rs20_s", "RS@+20日(二波初相对强度)"),
                    ("dd_peak", "抗跌度(见顶→底跌幅越小越抗跌)")]:
    vals = [(x[feat], x["r60"]) for x in rows if x.get(feat) is not None]
    if len(vals) >= 5:
        a = [v[0] for v in vals]; b = [v[1] for v in vals]
        print("  %-34s  Spearman=%.3f (n=%d)" % (label, spearman(a, b) or 0, len(vals)))

# ---- 宏观分组对照（验证直播口径） ----
GROUPS = {
    "TMT(半导体/电子/计算机/通信/传媒)": ["半导体", "元件", "消费电子", "光学光电子", "电子", "计算机", "通信设备", "通信服务", "传媒"],
    "军工": ["军工", "航空装备", "航天装备"],
    "机械": ["工程机械", "通用设备", "专用设备", "自动化设备"],
    "红利/传统(银行/煤炭/石化)": ["银行", "煤炭", "石油石化", "电力", "交运"],
}
print("\n⑤ 直播口径分组验证（组等权 r10/r20/r60）：")
print("  %-34s %8s %8s %8s" % ("分组", "r10", "r20", "r60"))
for gname, keys in GROUPS.items():
    gs = [x for x in rows if any(k in x["name"] for k in keys)]
    if not gs:
        continue
    r10 = sum(x["r10"] for x in gs)/len(gs)*100
    r20 = sum(x["r20"] for x in gs)/len(gs)*100
    r60 = sum(x["r60"] for x in gs)/len(gs)*100
    print("  %-34s %7.1f%% %7.1f%% %7.1f%%  (n=%d)" % (gname[:34], r10, r20, r60, len(gs)))

# ---- 落盘 ----
out = {
    "bottom": BOTTOM, "peak": PEAK,
    "n_sectors": len(rows),
    "rows": sorted(rows, key=lambda x: x["r60"], reverse=True),
}
json.dump(out, open(os.path.join(D, "_bt_2015_rebound.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=2)
print("\n已落盘 data/_bt_2015_rebound.json")
