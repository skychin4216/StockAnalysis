# -*- coding: utf-8 -*-
"""板块「起来后」持续天数 / 盈利时点 / 后续走强次数 统计（离线）。

用户问题：某个板块起来(起动)后一般持续涨多少天（中间可跌，只要后续最高点
> 起动点就算盈利可达）？最多看 5 个交易日。并看起动后还有多少次资金继续流入/
走强。举例：医药/MLCC/功率半导体/种植业/农业(厄尔尼诺)这类轮动或次主线。

数据约束：data/_sector_flow_daily.json 仅缓存 2 天，无法做「板块资金流纵向时序」
统计。故改用更稳的代理：
  · 「板块起来」起点 = 板块等权合成指数 收出 20 日新高突破（且当日上涨）。
  · 「后续资金继续流入/走强」 = 起点后 5 日内上涨天数（up-day 计次）。
  · 「盈利可达」 = 起点后 5 日内合成指数最高收 > 起点收；「多久盈利」= 首次
    超过起点收的交易日偏移（k∈1..5）。
合成指数：board_index.json 成分股 → kline_store 个股日K → 等权平均收盘。
"""
import sys, os, json
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "app", "src", "main", "assets", "usecases"))
from _kline_store import load_store

D = os.path.join(ROOT, "data")
bi = json.load(open(os.path.join(D, "board_index.json"), encoding="utf-8"))
STORE = load_store()

# 目标板块（用户举例 + 中性板块），按分组
GROUPS = {
    "医药": ["医药生物", "化学制药", "生物制品", "中药", "医疗器械", "医疗服务", "医药商业"],
    "MLCC/功率半导体": ["半导体", "元件", "光学光电子", "消费电子", "被动元件"],
    "种植业/农业(厄尔尼诺)": ["种植业", "农产品加工", "农业综合", "粮食种植", "种子",
                          "林业", "养殖业", "农药", "饲料", "渔业"],
    "光伏/新能源": ["光伏设备", "电池", "锂电池", "电力设备", "风电设备"],
    "有色/资源": ["工业金属", "贵金属", "小金属", "煤炭", "石油石化"],
}

# 汇聚 board_index 的所有 行业/细分行业 映射
secmap = {}
for key in ("industry", "subindustry", "concept"):
    for name, lst in (bi.get(key) or {}).items():
        secmap.setdefault(name, set()).update(lst)

def collect_constituents(names):
    secs = set()
    for nm in names:
        # 精确名 或 包含匹配
        for k, v in secmap.items():
            if k == nm or nm in k or k in nm:
                secs |= v
    return secs

def build_index(secids):
    """等权合成指数：返回 sorted[(date, close)]，成分须有足够历史。"""
    # secid -> {date: close}
    closes = {}
    n_used = 0
    for sid in secids:
        ent = STORE.get(sid)
        if not ent:
            continue
        snaps = ent.get("snaps") or []
        if len(snaps) < 250:
            continue
        d = {s["date"]: float(s.get("close") or 0) for s in snaps if s.get("close")}
        if d:
            closes[sid] = d
            n_used += 1
    if n_used < 3:
        return None, n_used
    alld = sorted(set().union(*[set(d.keys()) for d in closes.values()]))
    series = []
    for dt in alld:
        vals = [closes[sid][dt] for sid in closes if dt in closes[sid] and closes[sid][dt] > 0]
        if len(vals) >= max(2, n_used // 2):
            series.append((dt, sum(vals) / len(vals)))
    return series, n_used

def analyze(series, fwd=5, look=20):
    """返回 list of event dicts。"""
    evs = []
    n = len(series)
    for i in range(look, n - fwd):
        c = series[i][1]
        if c <= 0:
            continue
        # 20日新高突破 且 当日上涨
        if c < series[i - 1][1]:
            continue
        win = [series[j][1] for j in range(i - look, i + 1)]
        if c < max(win):
            continue
        fwd_closes = [series[i + k][1] for k in range(1, fwd + 1)]
        if any(x <= 0 for x in fwd_closes):
            continue
        peak = max(fwd_closes)
        profitable = peak > c
        # 首次超过起点收的偏移
        first_k = None
        for k in range(1, fwd + 1):
            if series[i + k][1] > c:
                first_k = k
                break
        up_days = sum(1 for k in range(1, fwd + 1) if series[i + k][1] > series[i + k - 1][1])
        max_ret = (peak / c - 1) * 100.0
        evs.append({"start": series[i][0], "profitable": profitable,
                    "first_k": first_k, "up_days": up_days, "max_ret": max_ret})
    return evs

print("%-22s %5s %6s %8s %10s %10s %10s" % (
    "板块分组", "事件", "盈利%", "中位盈利日", "均后续涨日", "均最大涨", "成分数"))
print("-" * 78)
all_evs = []
for grp, names in GROUPS.items():
    secs = collect_constituents(names)
    series, nused = build_index(secs)
    if not series:
        print("%-22s   -   无足够成分历史(used=%d)" % (grp, nused))
        continue
    evs = analyze(series)
    all_evs += evs
    if not evs:
        print("%-22s   %4d   无突破事件" % (grp, 0))
        continue
    n = len(evs)
    prof = 100.0 * sum(1 for e in evs if e["profitable"]) / n
    fk = sorted([e["first_k"] for e in evs if e["profitable"]])
    med_k = fk[len(fk) // 2] if fk else 0
    up = sum(e["up_days"] for e in evs) / n
    mx = sum(e["max_ret"] for e in evs) / n
    print("%-22s %5d %5.1f%% %8d天 %10.2f %10.2f%% %8d" % (
        grp, n, prof, med_k, up, mx, nused))

print("-" * 78)
n = len(all_evs)
prof = 100.0 * sum(1 for e in all_evs if e["profitable"]) / n if n else 0
fk = sorted([e["first_k"] for e in all_evs if e["profitable"]])
med_k = fk[len(fk) // 2] if fk else 0
up = sum(e["up_days"] for e in all_evs) / n if n else 0
mx = sum(e["max_ret"] for e in all_evs) / n if n else 0
print("%-22s %5d %5.1f%% %8d天 %10.2f %10.2f%% %8s" % (
    "全部板块合计", n, prof, med_k, up, mx, ""))
print("\n说明：起点=板块等权合成指数20日新高突破；盈利=起点后5日内最高收>起点收；")
print("      中位盈利日=盈利事件中首次超过起点收的交易日偏移；均后续涨日=起点后5日上涨天数均值。")
