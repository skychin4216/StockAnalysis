# -*- coding: utf-8 -*-
"""板块资金流强度（三条腿：强度 / 持续性 / 背离），2026-11-08 新增。

## 为什么要有这一层
单日板块主力净流入噪声极大（尾盘一笔大单就能翻号），单靠它预测趋势大概率不够。
本模块把「资金强度」拆成三条腿，并统一做成横截面可比的百分位/分数：

1) **强度（当日）** 两个口径
   · A 口径 `a_yi`  = 当日主力净流入（亿元）      —— 绝对额，受板块体量影响，不可跨板块直接比
   · B 口径 `b_pct` = 当日主力净流入占比（%）      —— 已按成交额归一，**跨板块可比**，主用这个
2) **持续性** `p3 / p5`（近 3/5 日 main_pct 累计）、`b_slope5`（近 5 日 main_pct 斜率）、
   `a_slope5`（近 5 日 main_yi 斜率，亿元/日）—— 回答「资金是不是连续在进」
3) **背离** `diverge` —— 板块在跌但强度为正 = `吸筹`；板块在涨但强度为负 = `派发`

综合分 `score`（横截面 z 分加权，只用于排序，不做硬闸）：
    0.30·z(b_pct) + 0.30·z(p3) + 0.20·z(p5) + 0.10·z(b_slope5) + 0.10·div_sign
    （div_sign：吸筹 +1 / 同步 0 / 派发 -1）

## 历史数据从哪来（关键）
`data/_sector_flow_daily.json`（守护每日 15:20 固化）只有零星几天，做不了统计。
好消息：**东财 push2his 板块资金流日线 2026-11-08 实测已恢复可达**，每板块给最近
120 个交易日（含主力净流入、各档占比、板块指数收盘与涨跌幅），因此：
  · `data/_sector_flow_hist.json` = 本次抓取的 120 日历史（merge 只增不删，日后每天补）
  · `data/_sector_flow_daily.json` = 原有的按日快照，继续由守护维护（互为备份）

## 用法
    python _sector_flow_strength.py --fetch            # 抓 120 日历史 + 累积 + 出强度
    python _sector_flow_strength.py --report           # 只读本地，打印 Top/Bottom
    python _sector_flow_strength.py --fetch --top 15
    python _sector_flow_strength.py --sector 半导体,煤炭行业
模块内：

    from _sector_flow_strength import load_strength, strength_of_sector
"""
from __future__ import annotations

import argparse
import json
import os
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = os.path.join(ROOT, "data")
HIST = os.path.join(D, "_sector_flow_hist.json")
OUT = os.path.join(D, "_sector_flow_strength.json")

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
      "Referer": "https://quote.eastmoney.com/"}
PX = {"http": None, "https": None}

try:                                    # URL 统一走 data/datasources.json
    import _sources as _SRC
    HIST_URL = _SRC.url("east_his_fflow")
    LIST_URL = _SRC.url("east_delay_clist")
except Exception:                       # noqa: BLE001
    HIST_URL = "https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get"
    LIST_URL = "https://push2delay.eastmoney.com/api/qt/clist/get"

FIELDS2 = "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65"
FIELDS1 = "f1,f2,f3,f7"

# 地域/政策性板块：对「选板块做个股」没有决策价值，默认剔除
REGION_KEYS = (
    "板块", "地域", "雄安", "粤港澳", "京津冀", "长三角", "长江", "黄河",
    "自贸", "东北", "西部", "一带一路", "央企", "国企改革", "参股",
)


def _session():
    import requests
    return requests.Session()


def _num(s, d=0.0):
    try:
        return float(s)
    except (TypeError, ValueError):
        return d


# ══════════════════════════════════════════════════════════
# 抓取
# ══════════════════════════════════════════════════════════

def board_universe(sess=None, kind="t2"):
    """东财板块列表 → {板块名: BK代码}。kind=t2 行业 / t3 概念 / t2+t3 两者。"""
    sess = sess or _session()
    fs_map = {"t2": "m:90+t:2+f:!50", "t3": "m:90+t:3+f:!50"}
    kinds = ["t2", "t3"] if kind == "all" else [kind]
    out = {}
    for k in kinds:
        pn = 1
        while pn <= 6:
            params = {
                "pn": pn, "pz": 100, "po": 1, "np": 1,
                "ut": "bd1d9ddb04089700cf9c27f6f7426281",
                "fltt": 2, "invt": 2, "fid": "f62", "fs": fs_map[k],
                "fields": "f12,f14",
            }
            try:
                d = sess.get(LIST_URL, params=params, timeout=15,
                             headers=UA, proxies=PX).json()
            except Exception as e:      # noqa: BLE001
                print(f"  [warn] 板块列表第 {pn} 页失败：{e}")
                break
            diff = (d.get("data") or {}).get("diff") or []
            if not diff:
                break
            for it in diff:
                nm = str(it.get("f14") or "").strip()
                bk = str(it.get("f12") or "").strip()
                if nm and bk:
                    out[nm] = bk
            pn += 1
            time.sleep(0.15)
    return out


def fetch_hist(sess, bk, lmt=120):
    """单板块历史资金流日线 → list[dict]（按日期升序）。失败返回 []。"""
    params = {"lmt": str(lmt), "klt": "101", "secid": f"90.{bk}",
              "fields1": FIELDS1, "fields2": FIELDS2}
    try:
        d = sess.get(HIST_URL, params=params, timeout=15, headers=UA, proxies=PX).json()
    except Exception:                   # noqa: BLE001
        return []
    rows = []
    for line in ((d.get("data") or {}).get("klines") or []):
        p = str(line).split(",")
        if len(p) < 13:
            continue
        rows.append({
            "date": p[0][:10],
            "main": _num(p[1]), "small": _num(p[2]), "mid": _num(p[3]),
            "large": _num(p[4]), "super": _num(p[5]),
            "main_pct": _num(p[6]), "super_pct": _num(p[10]),
            "close": _num(p[11]), "chg": _num(p[12]),
        })
    rows.sort(key=lambda r: r["date"])
    return rows


def merge_hist(store, name, bk, rows):
    """merge 只增不删，返回新增天数。"""
    ent = store.get(name) or {}
    old = {r["date"]: r for r in (ent.get("rows") or [])}
    added = 0
    for r in rows:
        if r["date"] not in old:
            added += 1
        old[r["date"]] = r
    store[name] = {"code": bk, "rows": [old[k] for k in sorted(old)]}
    return added


def load_hist():
    if not os.path.exists(HIST):
        return {}
    try:
        with open(HIST, encoding="utf-8") as f:
            return json.load(f)
    except Exception:                   # noqa: BLE001
        return {}


def save_hist(store):
    os.makedirs(D, exist_ok=True)
    tmp = HIST + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(store, f, ensure_ascii=False)
    os.replace(tmp, HIST)


# ══════════════════════════════════════════════════════════
# 特征（三条腿）
# ══════════════════════════════════════════════════════════

def _slope(vals):
    """线性回归斜率（x=0..n-1）。样本 <2 返回 0。"""
    n = len(vals)
    if n < 2:
        return 0.0
    mx = (n - 1) / 2.0
    my = sum(vals) / n
    num = sum((i - mx) * (v - my) for i, v in enumerate(vals))
    den = sum((i - mx) ** 2 for i in range(n))
    return num / den if den else 0.0


def raw_feats(rows, i):
    """单板块在索引 i 处的原始特征（只用 <= i 的数据，无未来函数）。"""
    r = rows[i]
    p3 = sum(x["main_pct"] for x in rows[max(0, i - 2):i + 1])
    p5 = sum(x["main_pct"] for x in rows[max(0, i - 4):i + 1])
    a3 = sum(x["main"] for x in rows[max(0, i - 2):i + 1]) / 1e8
    a5 = sum(x["main"] for x in rows[max(0, i - 4):i + 1]) / 1e8
    # 2026-11-08 用户口径「资金像溪流」：10 日累计 + 加速度 + 流入天数占比
    p10 = sum(x["main_pct"] for x in rows[max(0, i - 9):i + 1])
    a10 = sum(x["main"] for x in rows[max(0, i - 9):i + 1]) / 1e8
    _prev5 = sum(x["main_pct"] for x in rows[max(0, i - 9):max(0, i - 4)])
    accel5 = p5 - _prev5
    _w5 = rows[max(0, i - 4):i + 1]
    _w10 = rows[max(0, i - 9):i + 1]
    up5 = sum(1 for x in _w5 if x["main_pct"] > 0)
    up10 = sum(1 for x in _w10 if x["main_pct"] > 0)
    b_slope5 = _slope([x["main_pct"] for x in rows[max(0, i - 4):i + 1]])
    a_slope5 = _slope([x["main"] / 1e8 for x in rows[max(0, i - 4):i + 1]])
    c0 = rows[i]["close"]
    c3 = rows[max(0, i - 3)]["close"] if i >= 3 else c0
    chg3 = (c0 / c3 - 1) * 100 if c3 > 0 else 0.0
    # 位置：板块指数在近 120 日区间中的位置（0=最低 1=最高）
    win = [x["close"] for x in rows[max(0, i - 119):i + 1] if x["close"] > 0]
    lo, hi = (min(win), max(win)) if len(win) >= 20 else (0.0, 0.0)
    pos120 = (c0 - lo) / (hi - lo) if hi > lo else 0.5
    if chg3 <= -2.0 and p3 > 0:
        diverge, div_sign = "吸筹", 1
    elif chg3 >= 2.0 and p3 < 0:
        diverge, div_sign = "派发", -1
    else:
        diverge, div_sign = "同步", 0
    return {
        "date": r["date"], "close": c0, "chg": r["chg"],
        "a_yi": r["main"] / 1e8, "b_pct": r["main_pct"],
        "super_pct": r["super_pct"], "a3": a3, "a5": a5, "a10": a10,
        "p3": p3, "p5": p5, "p10": p10,
        "accel5": accel5, "up5": up5, "up10": up10,
        "b_slope5": b_slope5, "a_slope5": a_slope5,
        "chg3": chg3, "diverge": diverge, "div_sign": div_sign,
        "pos120": round(pos120, 4),
        # 热度：连续流入天数（含当日）
        "in_streak": _in_streak(rows, i),
    }


def _in_streak(rows, i):
    n = 0
    j = i
    while j >= 0 and rows[j]["main_pct"] > 0:
        n += 1
        j -= 1
    return n


def _z(vals):
    n = len(vals)
    if n < 3:
        return [0.0] * n
    m = sum(vals) / n
    var = sum((v - m) ** 2 for v in vals) / n
    sd = var ** 0.5
    if sd <= 1e-9:
        return [0.0] * n
    return [(v - m) / sd for v in vals]


def _pct_rank(vals):
    """横截面百分位（0~100，越大越强）。"""
    n = len(vals)
    if n < 2:
        return [50.0] * n
    order = sorted(range(n), key=lambda k: vals[k])
    out = [0.0] * n
    for rk, k in enumerate(order):
        out[k] = 100.0 * rk / (n - 1)
    return out


def feat_panel(hist, min_rows=11, drop_region=True):
    """整面板特征 → {date: {板块名: feats}}（含 score / rank_pct / 持续排名）。"""
    if not hist:
        return {}
    names = []
    for nm in hist:
        if drop_region and any(k in nm for k in REGION_KEYS):
            continue
        if len((hist.get(nm) or {}).get("rows") or []) >= min_rows:
            names.append(nm)
    if not names:
        return {}
    # 每板块先算单点原始特征
    per_date = {}
    for nm in names:
        rows = hist[nm]["rows"]
        for i in range(len(rows)):
            per_date.setdefault(rows[i]["date"], {})[nm] = raw_feats(rows, i)
    panel = {}
    for dt, m in per_date.items():
        if len(m) < 5:
            continue
        nm_list = list(m.keys())
        za = _z([m[n]["a_yi"] for n in nm_list])
        zb = _z([m[n]["b_pct"] for n in nm_list])
        zp5 = _z([m[n]["p5"] for n in nm_list])
        zs = _z([m[n]["b_slope5"] for n in nm_list])
        for k, nm in enumerate(nm_list):
            sc = 0.30 * za[k] + 0.30 * zb[k] + 0.20 * zp5[k] + 0.10 * zs[k] \
                + 0.10 * m[nm]["div_sign"]
            m[nm]["score"] = round(sc, 4)
        ranked = _pct_rank([m[n]["score"] for n in nm_list])
        brank = _pct_rank([m[n]["b_pct"] for n in nm_list])
        a5rank = _pct_rank([m[n]["a5"] for n in nm_list])
        for k, nm in enumerate(nm_list):
            m[nm]["rank_pct"] = round(ranked[k], 1)
            m[nm]["b_rank"] = round(brank[k], 1)
            m[nm]["a5_rank"] = round(a5rank[k], 1)
        panel[dt] = m
    # 第二遍：跨日「持续排名」——过去 N 日中有几天净占比排进前 20%
    # 这就是用户说的「资金像溪流一样流向哪里」（不是某天有钱，而是连续往一处流）
    seq = {}
    for dt in sorted(panel):
        for nm, f in panel[dt].items():
            seq.setdefault(nm, []).append((dt, f["b_rank"]))
    for nm, lst in seq.items():
        for k, (dt, _br) in enumerate(lst):
            f = panel[dt][nm]
            w5 = lst[max(0, k - 4):k + 1]
            w10 = lst[max(0, k - 9):k + 1]
            f["rank_persist5"] = sum(1 for _, b in w5 if b >= 80)
            f["rank_persist10"] = sum(1 for _, b in w10 if b >= 80)
            f["rank_pct5"] = round(sum(b for _, b in w5) / len(w5), 1)
            f["rank_pct10"] = round(sum(b for _, b in w10) / len(w10), 1)
    return panel


# ══════════════════════════════════════════════════════════
# 对外接口（给选股/雷达/推送用）
# ══════════════════════════════════════════════════════════

def load_strength():
    """读 data/_sector_flow_strength.json（可能不存在 → 空 dict）。"""
    if not os.path.exists(OUT):
        return {}
    try:
        with open(OUT, encoding="utf-8") as f:
            return json.load(f)
    except Exception:                   # noqa: BLE001
        return {}


def strength_of_sector(strength, name):
    """模糊匹配板块名 → 该板块当日强度 dict（找不到回 None）。"""
    if not strength or not name:
        return None
    secs = strength.get("sectors") or {}
    if name in secs:
        return secs[name]
    for k, v in secs.items():
        if name in k or k in name:
            return v
    return None


def _label(f):
    """短标记（UI 列/推送用，2~3 字符）。

    2026-11-08 回测定稿（手册 §56.2）：**位置优先、资金做条件**——
      · pos120 ≤ 0.20 且 a5 在当日中位以上 = 唯一正向格子（fwd20 +1.62%/胜率 57.8%）
      · pos120 > 0.80 且 a5 在中位以上 = 最危险格子（fwd20 −8.88%/胜率 16.7%）
      · 中位档一律无标记（fwd10 −3.07% / fwd20 −5.83%，强弱都一样差）
    """
    pos = f.get("pos120", 0.5)
    strong = f.get("a5_rank", 50.0) >= 50.0
    if pos <= 0.20:
        return "⤒低吸" if strong else "低位"
    if pos > 0.80:
        return "⊘高位" if strong else "高位"
    if f.get("diverge") == "吸筹":
        return "↑吸"
    if f.get("diverge") == "派发":
        return "↓派"
    return "·"


MAP_OUT = os.path.join(D, "_board_pos_map.json")
BOARD_INDEX = os.path.join(D, "board_index.json")
MAX_POS = 0.50          # 板块位置闸阈值：pos120 > 0.5 视为不合格（手册 §56.3）
AMBUSH_POS = 0.20       # 埋伏档：pos120 <= 0.2 且资金强
STRONG_RANK = 50.0


def export_map(strength=None):
    """导出**个股级**板块位置映射 `data/_board_pos_map.json`（给 APK/选股做板块位置闸）。

    结构：{asof, threshold, ambush_boards[], avoid_boards[], codes{code: {...}}}
      · codes[code].boards    该票所属板块（可能多个）
      · codes[code].pos_min   所属板块里最低的 pos120（越低越好）
      · codes[code].keep      pos_min <= MAX_POS → 通过板块位置闸（至少有一个板块不在上半部）
    APK 只读这个文件即可，不需要自己算板块指数。
    """
    st = strength if strength is not None else (load_strength() or build(save=True))
    secs = st.get("sectors") or {}
    if not secs:
        return {}
    try:
        with open(BOARD_INDEX, encoding="utf-8") as f:
            bi = json.load(f)
    except Exception:                   # noqa: BLE001
        bi = {}                         # 有 _board_members.json 时不需要它
    # 板块成分优先用东财实时成分（_board_members.json，覆盖率≈全市场）；
    # 缺省时回退 board_index.json（老快照，仅 505/725 只）。
    mem = load_members()
    if mem:
        pairs = [(nm, lst) for nm, lst in mem.items()]
    else:
        pairs = []
        for key in ("industry", "subindustry", "concept"):
            for nm, lst in (bi.get(key) or {}).items():
                pairs.append((nm, [_full_code(x) for x in lst]))
    rev = {}
    for nm, lst in pairs:
        if nm not in secs:
            continue
        for sid in lst:
            if sid:
                rev.setdefault(sid, []).append(nm)
    codes = {}
    for sid, boards in rev.items():
        infos = [(b, secs[b]) for b in boards if b in secs]
        if not infos:
            continue
        posmin = min(v.get("pos120", 0.5) for _, v in infos)
        posmax = max(v.get("pos120", 0.5) for _, v in infos)
        best_name, best = min(infos, key=lambda x: x[1].get("pos120", 0.5))
        codes[sid] = {
            "boards": boards,
            "pos_min": round(posmin, 3),
            "pos_max": round(posmax, 3),
            "best_board": best_name,
            "mark": best.get("mark", "·"),
            "a5": round(best.get("a5", 0.0), 2),
            "a5_rank": best.get("a5_rank", 50.0),
            # keep       = 宽松口径：**至少一个**所属板块不在上半部（pos_min <= 0.5）→ 默认用这个
            # keep_strict= 严格口径：**所有**所属板块都在下半部（pos_max <= 0.5）→ 只留最干净的票
            "keep": posmin <= MAX_POS,
            "keep_strict": posmax <= MAX_POS,
        }
    out = {
        "asof": st.get("asof"),
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "threshold": {"max_pos": MAX_POS, "ambush_pos": AMBUSH_POS,
                      "strong_rank": STRONG_RANK},
        "ambush_boards": [r["name"] for r in (st.get("ambush") or [])],
        "avoid_boards": [r["name"] for r in (st.get("avoid") or [])],
        "codes": codes,
    }
    os.makedirs(D, exist_ok=True)
    tmp = MAP_OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    os.replace(tmp, MAP_OUT)
    nk = sum(1 for v in codes.values() if v["keep"])
    print(f"个股映射已导出 {MAP_OUT}：{len(codes)} 只（通过板块位置闸 {nk} 只）")
    return out


def upload(files=None):
    """把强度快照 + 个股映射推到 COS（供 APK 拉取）。"""
    import _publish_candidates as PC       # noqa: PLC0415  大模块，按需导入
    cfg = PC.cos_utils.load_cloud_config()
    if not PC.cos_utils.configured(cfg):
        print("COS 未配置，跳过上传")
        return False
    jobs = files or [
        (os.path.join(D, "_sector_flow_strength.json"),
         "stockanalysis/quant/sector_flow_strength.json"),
        (os.path.join(D, "_board_pos_map.json"),
         "stockanalysis/quant/board_pos_map.json"),
    ]
    ok = True
    for fp, key in jobs:
        if not os.path.exists(fp):
            print(f"跳过 {os.path.basename(fp)}（不存在）")
            ok = False
            continue
        try:
            with open(fp, encoding="utf-8") as f:
                obj = json.load(f)
            r = PC._cos_put_json(cfg, key, obj)
            print(f"{'✓' if r else '✗'} 上传 {os.path.basename(fp)} → {key}")
            ok = ok and bool(r)
        except Exception as e:             # noqa: BLE001
            print(f"✗ 上传 {os.path.basename(fp)} 失败：{e}")
            ok = False
    return ok


MEMBERS = os.path.join(D, "_board_members.json")


def _full_code(raw):
    """裸码 → 带市场前缀（东财 clist 的 f12 是裸码）。"""
    c = str(raw or "").strip().lower()
    if not c:
        return ""
    if c[:2] in ("sh", "sz", "bj"):
        return c
    if c.startswith(("6", "9")):
        return "sh" + c
    if c.startswith(("4", "8")):
        return "bj" + c
    return "sz" + c


def fetch_members(sess, bk, pz=100):
    """抓单个板块的成分股代码（东财 clist fs=b:BKxxxx）。失败返回 []。"""
    out = []
    pn = 1
    while pn <= 6:
        params = {
            "pn": pn, "pz": pz, "po": 1, "np": 1,
            "ut": "bd1d9ddb04089700cf9c27f6f7426281",
            "fltt": 2, "invt": 2, "fid": "f3", "fs": "b:%s" % bk,
            "fields": "f12,f14",
        }
        try:
            d = sess.get(LIST_URL, params=params, timeout=12,
                         headers=UA, proxies=PX).json()
        except Exception:               # noqa: BLE001
            break
        diff = (d.get("data") or {}).get("diff") or []
        if not diff:
            break
        for it in diff:
            c = _full_code(it.get("f12"))
            if c:
                out.append(c)
        pn += 1
        if len(diff) < pz:
            break
    return out


def load_members():
    if not os.path.exists(MEMBERS):
        return {}
    try:
        with open(MEMBERS, encoding="utf-8") as f:
            return json.load(f)
    except Exception:                   # noqa: BLE001
        return {}


def save_members(m):
    os.makedirs(D, exist_ok=True)
    tmp = MEMBERS + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False)
    os.replace(tmp, MEMBERS)


def do_fetch_members(uni, workers=8):
    """并发抓全部板块成分 → data/_board_members.json（覆盖全市场，含涨停/新股）。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    sess = _session()
    old = load_members()
    items = list(uni.items())
    print(f"抓板块成分 {len(items)} 个…")
    t0 = time.time()
    done = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futs = {ex.submit(fetch_members, sess, bk): nm for nm, bk in items}
        for fu in as_completed(futs):
            nm = futs[fu]
            done += 1
            try:
                lst = fu.result()
            except Exception:           # noqa: BLE001
                continue
            if lst:
                old[nm] = lst
            if done % 100 == 0 or done == len(items):
                print(f"  {done}/{len(items)} 用时 {time.time() - t0:.0f}s")
    save_members(old)
    n_codes = len({c for v in old.values() for c in v})
    print(f"板块成分已落盘 {MEMBERS}：{len(old)} 个板块 / {n_codes} 只票")
    return old


def a5_txt(rank_pct):
    """5 日累计净流入在当日横截面的位置描述。"""
    if rank_pct >= 80:
        return "前20%"
    if rank_pct >= 50:
        return "前50%"
    return "后半"


def build(hist=None, save=True):
    """由 hist 生成当日强度快照并落盘。"""
    hist = hist if hist is not None else load_hist()
    panel = feat_panel(hist)
    if not panel:
        return {}
    asof = max(panel.keys())
    today = panel[asof]
    # 短标记 + 排序
    for nm, f in today.items():
        f["mark"] = _label(f)
    order = sorted(today.keys(), key=lambda n: -today[n]["score"])
    out = {
        "asof": asof,
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "universe": len(today),
        "sectors": today,
        "top": [{"name": n, "score": today[n]["score"], "mark": today[n]["mark"],
                 "b_pct": today[n]["b_pct"], "p3": today[n]["p3"],
                 "diverge": today[n]["diverge"], "in_streak": today[n]["in_streak"]}
                for n in order[:15]],
        "bottom": [{"name": n, "score": today[n]["score"], "mark": today[n]["mark"],
                    "b_pct": today[n]["b_pct"], "p3": today[n]["p3"],
                    "diverge": today[n]["diverge"], "in_streak": today[n]["in_streak"]}
                   for n in order[-15:]],
    }

    def _row(n):
        f = today[n]
        return {"name": n, "mark": f["mark"], "score": f["score"],
                "pos120": f["pos120"], "a5": round(f["a5"], 2),
                "a5_rank": f["a5_rank"], "b_pct": f["b_pct"],
                "p5": f["p5"], "accel5": round(f["accel5"], 2),
                "diverge": f["diverge"]}

    # 回测唯一正向格子：低位 + 资金 5 日强（手册 §56.2）
    amb = [n for n in today if today[n]["pos120"] <= 0.20 and today[n]["a5_rank"] >= 50]
    amb.sort(key=lambda n: (-today[n]["a5_rank"], today[n]["pos120"]))
    out["ambush"] = [_row(n) for n in amb[:20]]
    # 最危险格子：高位 + 资金强（资金追高接盘）→ 回避池
    avd = [n for n in today if today[n]["pos120"] > 0.80 and today[n]["a5_rank"] >= 50]
    avd.sort(key=lambda n: -today[n]["pos120"])
    out["avoid"] = [_row(n) for n in avd[:20]]
    if save:
        os.makedirs(D, exist_ok=True)
        tmp = OUT + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False)
        os.replace(tmp, OUT)
    return out


def do_fetch(kind="t2", sleep=0.05, limit=0, workers=8, members=False):
    """并发抓取（8 线程，496 板块约 1~2 分钟）。merge 在单线程内做，无竞争。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    store = load_hist()
    sess = _session()
    uni = board_universe(sess, kind=kind)
    items = list(uni.items())
    if limit:
        items = items[:limit]
    if members:
        do_fetch_members(dict(items), workers=workers)
    print(f"板块列表 {len(uni)} 个（kind={kind}），开始抓 120 日历史…")
    total_added = 0
    ok = 0
    t0 = time.time()
    done = 0

    def _job(it):
        nm, bk = it
        return nm, bk, fetch_hist(sess, bk)

    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futs = [ex.submit(_job, it) for it in items]
        for fu in as_completed(futs):
            done += 1
            try:
                nm, bk, rows = fu.result()
            except Exception:           # noqa: BLE001
                continue
            if rows:
                total_added += merge_hist(store, nm, bk, rows)
                ok += 1
            if done % 100 == 0 or done == len(items):
                print(f"  {done}/{len(items)} 成功 {ok} 新增 {total_added} 用时 {time.time() - t0:.0f}s")
    save_hist(store)
    print(f"历史已落盘 {HIST}（{len(store)} 板块，新增 {total_added} 条日记录）")
    return store


def report(strength, top=15, sectors=None):
    if not strength:
        print("尚无强度快照，请先 --fetch")
        return
    secs = strength.get("sectors") or {}
    print(f"板块资金流强度 asof {strength.get('asof')}  universe {strength.get('universe')}")
    if sectors:
        want = [x.strip() for x in sectors.split(",")]
        print(f"\n{'板块':<14}{'标记':<6}{'分数':>7}{'B口径%':>9}{'3日累计':>9}{'连续':>6}  背离")
        for w in want:
            f = strength_of_sector(strength, w)
            if not f:
                print(f"  {w:<14} 未匹配")
                continue
            print(f"  {w:<12}{f['mark']:<6}{f['score']:>7.2f}{f['b_pct']:>9.2f}"
                  f"{f['p3']:>9.2f}{f['in_streak']:>6}  {f['diverge']}")
        return
    order = sorted(secs.keys(), key=lambda n: -secs[n]["score"])
    print(f"\n{'—' * 66}\nTop{top}（资金强）")
    print(f"{'板块':<14}{'标记':<6}{'分数':>7}{'B口径%':>9}{'3日累计':>9}{'连续':>6}  背离")
    for n in order[:top]:
        f = secs[n]
        print(f"  {n:<12}{f['mark']:<6}{f['score']:>7.2f}{f['b_pct']:>9.2f}"
              f"{f['p3']:>9.2f}{f['in_streak']:>6}  {f['diverge']}")
    print(f"\nBottom{top}（资金弱）")
    for n in order[-top:]:
        f = secs[n]
        print(f"  {n:<12}{f['mark']:<6}{f['score']:>7.2f}{f['b_pct']:>9.2f}"
              f"{f['p3']:>9.2f}{f['in_streak']:>6}  {f['diverge']}")
    # 背离专列（只作「有没有资金活动」的二值参考，不按方向用；见手册 §56.2）
    absorb = [n for n in order if secs[n]["diverge"] == "吸筹"]
    dist = [n for n in order if secs[n]["diverge"] == "派发"]
    if absorb:
        print(f"\n吸筹（板块跌但资金进）{len(absorb)} 个：{'、'.join(absorb[:15])}")
    if dist:
        print(f"派发（板块涨但资金走）{len(dist)} 个：{'、'.join(dist[:15])}")

    # 回测唯一正向格子 / 最危险格子
    amb = strength.get("ambush") or []
    avd = strength.get("avoid") or []
    if amb:
        print(f"\n⤒ 低位+资金强（唯一正向格子 fwd20 +1.62%/57.8%）{len(amb)} 个：")
        for r in amb[:15]:
            print(f"   {r['name']:<12} 位置{r['pos120']:.2f} 5日净流入{r['a5']:+.2f}亿"
                  f"（当日{a5_txt(r['a5_rank'])}） {r['mark']}")
    if avd:
        print(f"\n⊘ 高位+资金强（最危险格子 fwd20 −8.88%/16.7%，回避）{len(avd)} 个：")
        for r in avd[:15]:
            print(f"   {r['name']:<12} 位置{r['pos120']:.2f} 5日净流入{r['a5']:+.2f}亿"
                  f"（当日{a5_txt(r['a5_rank'])}） {r['mark']}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch", action="store_true", help="抓 120 日历史并累积")
    ap.add_argument("--kind", default="t2", choices=["t2", "t3", "all"], help="板块类型")
    ap.add_argument("--limit", type=int, default=0, help="只抓前 N 个板块（调试）")
    ap.add_argument("--report", action="store_true", help="只读本地打印")
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--sector", help="逗号分隔，只看指定板块")
    ap.add_argument("--export", action="store_true", help="导出个股级板块位置映射")
    ap.add_argument("--upload", action="store_true", help="导出并上传 COS（APK 拉取）")
    ap.add_argument("--no-upload", action="store_true",
                    help="只本地出报表，不推 COS（2026-11-08 起默认自动上传）")
    ap.add_argument("--members", action="store_true",
                    help="抓板块成分（覆盖率≈全市场；--limit 调试时默认不抓）")
    a = ap.parse_args()
    if a.fetch:
        do_fetch(kind=a.kind, limit=a.limit,
                 members=(a.members or not a.limit))
    # 一律用本地 hist 重算（秒级），避免读到过期快照
    st = build()
    report(st, top=a.top, sectors=a.sector)
    # 2026-11-08 用户口径：远程「板块资金流强度」一直下载失败，根因是守护/定时任务
    # 跑本脚本时都不带 --upload，COS 上根本没有对象（APK 拿到 404）。
    # 改为正常收盘跑就自动导出 + 上传；--report（只读本地）/ --no-upload 仍不联网。
    # 未配置 COS 时 upload() 内部会打印「COS 未配置，跳过上传」，不影响本地报表。
    auto_upload = (not a.no_upload) and (not a.report)
    if a.export or a.upload or auto_upload:
        export_map(st)
    if a.upload or auto_upload:
        upload()


if __name__ == "__main__":
    main()
