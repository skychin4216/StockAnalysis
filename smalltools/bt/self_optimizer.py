# -*- coding: utf-8 -*-
"""回测自分析 + 自动寻优引擎（self-optimizer，2026-12-16）。

## 解决什么问题

用户口径（Q0）：「回测的时候自我分析，自己去搜索最优质的算法，自我不断地迭代优化，
提高准确率，筛除噪点，提高盈亏比」。

本脚本把这件事做成**可复现的闭环**，而不是人工拍参数：

    诊断（哪个维度有区分度）
      → 假设生成（该维度上"什么方向"可能筛掉噪声）
        → 网格搜索（组合级 + 双口径，谁真有增量）
          → 贪心迭代（把通过的闸门叠上去，再搜一轮，直到收敛）
            → 落盘（data/stats + data/stats_archive + 手册章节）

## 三条硬纪律（都是本项目已经踩过的坑，写死在代码里）

1. **组合级验证，不是信号级**。
   信号级 A/B（剔掉坏票后逐笔统计）会骗人：生产是「每轮取前 N 只」，
   剔掉一只会被**下一只补位**，补位票可能同样差。
   → 本脚本一律在「生产同款 scan_short + top5 重排」上评估（口径同
   `smalltools/wbo/wbo_pos60_gate_prod_bt.py`）。

2. **双口径同向才算数**。
   收盘口径（fwd5）与峰值口径（peak5 / 兑现≥3%）必须**同时**改善。
   只改善其中一个 = 挑好看的口径，不是真增量。

3. **不删票不加负增量**。
   靠"少买"提升胜率是自欺（胜率上去但总收益下来）。
   → 组合口径用「每锚点 top5 收益**和**」（未填满视为现金 0），
   与「平均选中数 coverage」同时看；coverage 明显下降（=仓位被悄悄砍掉）
   的假设一律不采纳。

另外两条口径纪律：
- **无未来函数**：所有特征只用买入日（asof）及之前的数据；候选池按 asof 切片扫描。
- **消前视**：生产会读 `data/picks/resonance_ambush.json`（当天生成的文件）加 20 分，
  回测时属于前视偏差 → 采集期间临时置空该文件（`--keep-resonance` 可关闭）。

## 用法

    # 全流程（诊断 + 搜索 + 迭代 + 落盘）
    python smalltools/bt/self_optimizer.py --start 2008-01-01 --step 15 --rounds 3

    # 快速冒烟（少锚点）
    python smalltools/bt/self_optimizer.py --start 2020-01-01 --step 60 --rounds 1

产物：
    data/stats/self_optimizer.json            完整结果（诊断/搜索/迭代全量）
    data/stats_archive/self_optimizer.json    机器可读副本（含 conclusion）
"""

from __future__ import print_function

import argparse
import datetime
import gc
import json
import os
import statistics
import sys
import time
from bisect import bisect_right
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import kline.kline_store as KS          # noqa: E402
from wbo import wbo_short as W           # noqa: E402

OUT = os.path.join(ROOT, "data", "stats", "self_optimizer.json")
ARCHIVE_DIR = os.path.join(ROOT, "data", "stats_archive")
AMBUSH_FILE = os.path.join(ROOT, "data", "picks", "resonance_ambush.json")

FOUR_IDX = ["sh000001", "sh000688", "sz399006", "sz399001"]

# 生产默认档位（wbo_short.py 内的默认值，抄一份做基线校验）
PROD_SCHEMES = "A"
PROD_CHASE = "report"       # 连涨追高：标注扣 15 分
PROD_COOLDOWN = "on"       # 卖出信号冷却：硬否决
PROD_POS60 = "off"         # 贴顶闸：已证伪，默认 off
BASE_PENALTY = 15          # 生产 report 口径的扣分


# ══════════════════════════════════════════════════════════════════════
# 1. 特征层（bisect 版，无未来函数）
# ══════════════════════════════════════════════════════════════════════

class FeatureKit(object):
    """按 asof 切片的特征计算器。

    一次性把 store 压成「每票：日期数组 + 收盘数组 + 最高数组」，
    之后所有查询走 bisect —— 比每次线性扫快 1~2 个数量级，
    300+ 锚点 × 几十候选的板/个股特征才跑得动。
    """

    def __init__(self, store):
        self.store = store
        self.dates = {}     # code -> [date str]
        self.close = {}     # code -> [float]
        self.high = {}      # code -> [float]
        self.name = {}
        for code, ent in (store or {}).items():
            sn = ent.get("snaps") or []
            ds, cs, hs = [], [], []
            for s in sn:
                c = s.get("close")
                if not c or float(c) <= 0:
                    continue
                ds.append(str(s.get("date"))[:10])
                cs.append(float(c))
                h = s.get("high")
                hs.append(float(h) if h else float(c))
            if len(ds) < 30:
                continue
            self.dates[code] = ds
            self.close[code] = cs
            self.high[code] = hs
            self.name[code] = ent.get("name") or ""
        # 板块成分：push_static.board_members（474 板块，覆盖 845/854 只）
        self.boards_of = {}      # code -> [板块名]
        self.members = {}        # 板块名 -> [code]
        try:
            p = os.path.join(ROOT, "data", "push_static.json")
            with open(p, encoding="utf-8") as f:
                doc = json.load(f)
            items = ((doc.get("board_members") or {}).get("items") or {})
            for b, mem in items.items():
                mem = [m for m in (mem or []) if m in self.dates]
                if not mem:
                    continue
                self.members[b] = mem
                for m in mem:
                    self.boards_of.setdefault(m, []).append(b)
        except Exception:                                     # noqa: BLE001
            pass
        self._mkt_cache = {}
        self._board_cache = {}

    # ── 基础切片 ────────────────────────────────────────────────────
    def idx(self, code, asof):
        ds = self.dates.get(code)
        if not ds:
            return -1
        return bisect_right(ds, asof) - 1

    def ret_n(self, code, asof, n):
        """asof（含）往前 n 日涨幅 %。数据不足返回 None。"""
        i = self.idx(code, asof)
        cs = self.close.get(code) or []
        if i < n:
            return None
        p0 = cs[i - n]
        if not p0 or p0 <= 0:
            return None
        return (cs[i] / p0 - 1) * 100.0

    # ── 大盘 ────────────────────────────────────────────────────────
    def mkt(self, asof):
        """大盘三态 + 上证20日涨幅（state3 同口径）。"""
        if asof in self._mkt_cache:
            return self._mkt_cache[asof]
        out = ("NA", None)
        try:
            from market.market_env import state3
            i = self.idx("sh000001", asof)
            if i >= 25:
                sn = [{"close": c} for c in self.close["sh000001"][:i + 1]]
                st = state3(sn)
                out = (st.get("label") or "NA", st.get("chg20"))
        except Exception:                                     # noqa: BLE001
            pass
        self._mkt_cache[asof] = out
        return out

    def idx4_up(self, asof):
        """四大指数中 20 日向上的个数（0~4）。"""
        n = 0
        tot = 0
        for code in FOUR_IDX:
            r = self.ret_n(code, asof, 20)
            if r is None:
                continue
            tot += 1
            if r > 0:
                n += 1
        return n if tot == 4 else None

    # ── 板块 ────────────────────────────────────────────────────────
    def board_ret20(self, code, asof):
        """个股所属板块 20 日等权涨幅（多板块取中位数）+ 板块名。"""
        key = (code, asof)
        if key in self._board_cache:
            return self._board_cache[key]
        boards = self.boards_of.get(code) or []
        vals = []
        for b in boards:
            r = self._board_ret(b, asof, 20)
            if r is not None:
                vals.append(r)
        if not vals:
            self._board_cache[key] = (None, boards)
            return self._board_cache[key]
        vals.sort()
        mid = len(vals) // 2
        med = vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2.0
        self._board_cache[key] = (med, boards)
        return self._board_cache[key]

    def _board_ret(self, board, asof, n):
        mem = self.members.get(board) or []
        rs = []
        for m in mem:
            r = self.ret_n(m, asof, n)
            if r is not None:
                rs.append(r)
        if not rs:
            return None
        return sum(rs) / len(rs)

    # ── 个股 ────────────────────────────────────────────────────────
    def pos60(self, code, asof):
        """asof 收盘在近 60 日收盘区间的位置 0~100（与 wbo_short._pos60_range 同口径）。"""
        i = self.idx(code, asof)
        cs = self.close.get(code) or []
        if i < 0:
            return None
        w = cs[max(0, i - 59):i + 1]
        if len(w) < 10:
            return None
        lo, hi = min(w), max(w)
        if hi <= lo:
            return 50.0
        return (cs[i] - lo) / (hi - lo) * 100.0


# ══════════════════════════════════════════════════════════════════════
# 2. 候选采集（生产同款 scan_short，asof 切片）
# ══════════════════════════════════════════════════════════════════════

def _clean_store(store, asof, keep=600):
    """按 asof 切片（无未来函数），每票只保留最近 keep 根。"""
    out = {}
    for code, ent in store.items():
        sn = [s for s in (ent.get("snaps") or [])
              if s.get("close") and str(s.get("date") or "") <= asof][-keep:]
        if len(sn) >= 90:
            out[code] = {"name": ent.get("name"), "snaps": sn}
    return out


def _fwd(store, code, asof, days=5):
    """asof 收盘买入 → 后 days 根收盘收益% + 期间最高涨幅%；脏点返回 (None, None)。"""
    snaps = [s for s in ((store.get(code) or {}).get("snaps") or []) if s.get("close")]
    idx = next((i for i, s in enumerate(snaps) if str(s.get("date") or "") == asof), None)
    if idx is None or idx + days >= len(snaps):
        return None, None
    win = snaps[idx:idx + days + 1]
    cs = [float(s["close"]) for s in win]
    if any(c <= 0 for c in cs):
        return None, None
    for a, b in zip(cs, cs[1:]):
        if abs(b / a - 1) > 0.21:
            return None, None
    ret = (cs[-1] / cs[0] - 1) * 100
    hs = [float(s.get("high") or s.get("close") or 0) for s in snaps[idx:idx + days + 1]]
    peak = (max(hs) / cs[0] - 1) * 100 if hs and cs[0] > 0 else None
    return ret, peak


def _trading_dates(store, start, end=None):
    snaps = (store.get("sh000001") or {}).get("snaps") or []
    return [str(s["date"]) for s in snaps
            if s.get("close") and str(s.get("date") or "") >= start
            and (end is None or str(s.get("date") or "") <= end)]


class _AmbushBlock(object):
    """采集期间临时置空 resonance_ambush.json（消前视），退出时还原。"""

    def __init__(self, enabled):
        self.enabled = enabled and os.path.isfile(AMBUSH_FILE)
        self.bak = None

    def __enter__(self):
        if self.enabled:
            try:
                with open(AMBUSH_FILE, encoding="utf-8") as f:
                    self.bak = f.read()
                with open(AMBUSH_FILE, "w", encoding="utf-8") as f:
                    json.dump({"groups": []}, f)
            except Exception:                                 # noqa: BLE001
                self.enabled = False
                self.bak = None
        return self

    def __exit__(self, *exc):
        if self.enabled and self.bak is not None:
            try:
                with open(AMBUSH_FILE, "w", encoding="utf-8") as f:
                    f.write(self.bak)
            except Exception:                                 # noqa: BLE001
                pass
        return False


def collect(a):
    """跑生产同款扫描，采集每个候选的「特征 + 结果」快照。

    返回 {"rows": [...], "anchors": [...]}。
    每行 = 一个候选在某个锚点上的完整信息（供离线多假设评估复用）。
    """
    store = KS.load_store()
    kit = FeatureKit(store)
    # 固定全池，不用「当前埋伏池」文件（那是今天的快照 → 前视偏差）
    W.pool_codes = lambda st, *args, **kw: [
        (c, "all") for c in st
        if c.startswith(("sh", "sz")) and not c.startswith(("sh000", "sz399"))]
    # 采集用干净基础分：闸门差异留到离线评估里做
    os.environ["WBO_SELL_COOLDOWN"] = a.sell_mode
    os.environ["WBO_CHASE_GATE"] = "off"
    os.environ["WBO_POS60_GATE"] = "off"
    os.environ["WBO_SCHEMES"] = a.schemes

    dates = _trading_dates(store, a.start, a.end)
    anchors = dates[::max(1, a.step)]
    rows = []
    t0 = time.time()
    with _AmbushBlock(not a.keep_resonance):
        for n, asof in enumerate(anchors, 1):
            sl = _clean_store(store, asof, a.keep)
            try:
                picks = W.scan_short(sl, asof=asof, max_items=a.max_items, main_board=True)
            except Exception as e:                            # noqa: BLE001
                print("[%d/%d] %s 扫描异常 %s" % (n, len(anchors), asof, e), flush=True)
                del sl
                gc.collect()
                continue
            mkt, mkt20 = kit.mkt(asof)
            for p in picks:
                code = p.get("code")
                ex = p.get("extra") or {}
                ret, peak = _fwd(store, code, asof, a.hold)
                stk20 = kit.ret_n(code, asof, 20)
                bret, boards = kit.board_ret20(code, asof)
                rows.append({
                    "asof": asof,
                    "code": code,
                    "name": p.get("name") or kit.name.get(code, ""),
                    "score": float(p.get("score") or 0),
                    "scheme": str(ex.get("wbo_scheme") or ""),
                    "pool_source": str(ex.get("pool_source") or ""),
                    "chase_hit": bool(ex.get("chase_hit")),
                    "res_strong": bool(ex.get("res_strong")),
                    "pos60_sig": ex.get("pos60_sig"),
                    "sig_date": str(ex.get("wbo_signal_date") or ""),
                    # 离线特征
                    "mkt": mkt,
                    "mkt20": mkt20,
                    "idx4_up": kit.idx4_up(asof),
                    "stk20": stk20,
                    "board20": bret,
                    "rel20": (stk20 - bret) if (stk20 is not None and bret is not None) else None,
                    "pos60_buy": kit.pos60(code, asof),
                    "n_boards": len(boards),
                    # 结果
                    "fwd5": ret,
                    "peak5": peak,
                })
            del sl
            gc.collect()
            if n % 20 == 0 or n == len(anchors):
                print("[%d/%d] %s 候选 %d  %.0fs" % (n, len(anchors), asof, len(rows),
                                                    time.time() - t0), flush=True)
    return {"rows": rows, "anchors": anchors}


# ══════════════════════════════════════════════════════════════════════
# 3. 诊断：哪个维度真的有区分度
# ══════════════════════════════════════════════════════════════════════

def _stat(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return {"n": 0, "mean": 0.0, "median": 0.0, "win_pct": 0.0, "pf": 0.0}
    g = sum(x for x in xs if x > 0)
    l = -sum(x for x in xs if x < 0)
    return {"n": len(xs), "mean": round(sum(xs) / len(xs), 3),
            "median": round(statistics.median(xs), 3),
            "win_pct": round(100.0 * sum(1 for x in xs if x > 0) / len(xs), 1),
            "pf": round(g / l, 2) if l > 0 else 99.9}


DIAG_DIMS = [
    ("mkt", "大盘三态", None),
    ("idx4_up", "四大指数向上个数", None),
    ("scheme", "档位", None),
    ("pool_source", "候选来源", None),
    ("chase_hit", "连涨追高", None),
    ("res_strong", "强共振", None),
    ("pos60_sig", "信号日pos60", [0, 20, 40, 60, 70, 80, 85, 90]),
    ("pos60_buy", "买入日pos60", [0, 20, 40, 60, 70, 80, 85, 90]),
    ("stk20", "个股20日涨幅", [-15, -5, 0, 5, 15, 25]),
    ("board20", "板块成分20日涨幅", [-15, -5, 0, 5, 15, 25]),
    ("rel20", "个股-板块20日", [-10, 0, 10, 20]),
    ("mkt20", "上证20日涨幅", [-10, 0, 10]),
]


def _bucket_of(val, edges):
    if val is None:
        return "NA"
    if edges is None:
        return str(val)
    lo = None
    for e in edges:
        if val < e:
            if lo is None:
                return "<%s" % e
            return "%s~%s" % (lo, e)
        lo = e
    return ">=%s" % edges[-1]


def diagnose(rows):
    """按维度分桶看区分度（候选层面，样本比成交层面大一个量级）。"""
    out = {}
    for key, title, edges in DIAG_DIMS:
        buckets = defaultdict(list)
        for r in rows:
            buckets[_bucket_of(r.get(key), edges)].append(r.get("fwd5"))
        b = {}
        for k, v in buckets.items():
            b[k] = _stat(v)
        # 区分度 = 最好桶 vs 最差桶 的胜率差 + PF 差
        live = [(k, s) for k, s in b.items() if s["n"] >= 8]
        spread = 0.0
        best = worst = None
        if len(live) >= 2:
            best = max(live, key=lambda kv: kv[1]["win_pct"])
            worst = min(live, key=lambda kv: kv[1]["win_pct"])
            spread = best[1]["win_pct"] - worst[1]["win_pct"]
        out[key] = {"title": title, "buckets": b, "spread_win_pp": round(spread, 1),
                    "best_bucket": best[0] if best else "",
                    "worst_bucket": worst[0] if worst else ""}
    return out


# ══════════════════════════════════════════════════════════════════════
# 4. 假设生成 + 离线评估（组合级 + 双口径）
# ══════════════════════════════════════════════════════════════════════

def hypotheses():
    """候选闸门假设池。

    每一类都同时生成两种作用方式：
      drop —— 硬剔除（补位效应会被组合口径如实计入）
      pen  —— 标注扣分（不删票，只影响排序）
    """
    H = []

    def add(hid, title, feat, pred, desc):
        H.append({"id": hid, "title": title, "feat": feat, "pred": pred, "desc": desc})

    # pos60（信号日 / 买入日）—— 追高
    for thr in (60, 70, 75, 80, 85, 90):
        add("pos60_sig>=%d" % thr, "信号日pos60>=%d" % thr, "pos60_sig",
            ("pos60_sig", ">=", thr), "信号日收盘贴近 60 日高点（追高）")
        add("pos60_buy>=%d" % thr, "买入日pos60>=%d" % thr, "pos60_buy",
            ("pos60_buy", ">=", thr), "买入日收盘贴近 60 日高点")
    # 个股 20 日涨幅（过热）
    for thr in (10, 15, 20, 25, 30):
        add("stk20>=%d" % thr, "个股20日涨幅>=%d%%" % thr, "stk20",
            ("stk20", ">=", thr), "买入前 20 日已大涨（动能过热）")
    # 板块过热（噪声源头）
    for thr in (10, 15, 20, 25):
        add("board20>=%d" % thr, "板块20日涨幅>=%d%%" % thr, "board20",
            ("board20", ">=", thr), "所属板块 20 日已大涨（板块拥挤）")
    # 个股跑赢板块过多（孤立拉升 → 回归）
    for thr in (10, 15, 20):
        add("rel20>=%d" % thr, "跑赢板块>=%d%%" % thr, "rel20",
            ("rel20", ">=", thr), "20 日大幅跑赢所属板块")
    # 大盘过热 / 过冷
    for thr in (5, 8, 10):
        add("mkt20>=%d" % thr, "上证20日涨幅>=%d%%" % thr, "mkt20",
            ("mkt20", ">=", thr), "大盘 20 日涨幅过大")
    # 档位
    for sc in ("A", "B", "C", "D", "E"):
        add("scheme=%s" % sc, "只保留%s档" % sc, "scheme",
            ("scheme", "==", sc), "只做单一档位")
    # 大盘三态
    for lb in ("强势", "跌透"):
        add("mkt=%s" % lb, "排除大盘%s" % lb, "mkt",
            ("mkt", "==", lb), "大盘处于%s" % lb)
    # 连涨追高 / 强共振
    add("chase", "排除连涨追高", "chase_hit", ("chase_hit", "==", True), "连涨≥3日追高")
    add("not_res", "排除非强共振", "res_strong", ("res_strong", "==", False), "无强共振背书")
    return H


def _match(row, pred):
    feat, op, val = pred
    x = row.get(feat)
    if x is None:
        return False
    if op == ">=":
        try:
            return float(x) >= float(val)
        except (TypeError, ValueError):
            return False
    if op == "<=":
        try:
            return float(x) <= float(val)
        except (TypeError, ValueError):
            return False
    if op == "==":
        if isinstance(val, bool):
            return bool(x) is val
        return str(x) == str(val)
    return False


def _rank(cands, gates, penalty):
    """生产同款排序：L3 龙头置顶 + 分数降序 + 同分按代码。

    gates = 已生效的 (drop 集合, pen 集合)
    penalty = 每条 pen 命中的扣分
    """
    drops, pens = gates
    kept = []
    for r in cands:
        if any(_match(r, p) for p in drops):
            continue
        sc = r["score"]
        if any(_match(r, p) for p in pens):
            sc -= penalty
        kept.append((sc, r))
    leaders = [x for x in kept if x[1].get("scheme") == "LEADER_L3"]
    rest = [x for x in kept if x[1].get("scheme") != "LEADER_L3"]
    rest.sort(key=lambda x: (-x[0], x[1].get("code") or ""))
    return [r for _, r in leaders] + [r for _, r in rest]


def _group(rows):
    """按 asof 分组（评估的公共入口，避免每次重建索引）。"""
    by_asof = defaultdict(list)
    for r in rows:
        by_asof[r["asof"]].append(r)
    return by_asof


def evaluate(rows, anchors, gates, top=5, index=None):
    """组合级评估：每锚点取 top（生产同款重排），算组合口径 + 峰值口径。

    组合口径用「选中票收益**和**」（未填满视为现金 0）——这是「等额投入组合」的真实收益，
    用平均数会让"少买票"虚假地抬高胜率（纪律 3）。

    index: 预先建好的 asof→候选表（可选，用于分段/分年度复验，避免重复建索引）。
    """
    by_asof = index if index is not None else _group(rows)
    drops, pens = gates
    base_gates = (list(drops), list(pens))
    n_sel = []
    sum_fwd = []
    sum_peak = []
    cash3 = []
    for asof in anchors:
        cs = by_asof.get(asof) or []
        if not cs:
            continue
        sel = _rank(cs, base_gates, BASE_PENALTY)[:top]
        if not sel:
            continue
        rs = [r["fwd5"] for r in sel if r.get("fwd5") is not None]
        if not rs:
            continue
        n_sel.append(len(sel))
        sum_fwd.append(sum(rs))
        pk = [r["peak5"] for r in sel if r.get("peak5") is not None]
        sum_peak.append(sum(pk) if pk else 0.0)
        cash3.append(100.0 * sum(1 for r in sel
                                 if r.get("peak5") is not None and r["peak5"] >= 3.0) / len(sel))
    if not sum_fwd:
        return None
    allrows = []
    for v in by_asof.values():
        allrows.extend(v)
    return {
        "anchors": len(sum_fwd),
        "port_sum_fwd5": round(sum(sum_fwd) / len(sum_fwd), 4),      # 组合口径（收盘）
        "port_sum_peak5": round(sum(sum_peak) / len(sum_peak), 4),  # 组合口径（峰值）
        "port_fwd5_mean": round(statistics.mean(sum_fwd), 4),
        "port_fwd5_median": round(statistics.median(sum_fwd), 4),
        "port_win_pct": round(100.0 * sum(1 for x in sum_fwd if x > 0) / len(sum_fwd), 1),
        "cash3_pct": round(sum(cash3) / len(cash3), 1),
        "coverage": round(sum(n_sel) / len(n_sel), 2),
        "trade": _stat([r["fwd5"] for r in allrows if r.get("fwd5") is not None]),
    }


# ── 防过拟合门槛（可调；写在代码里，避免"人来定"）────────────────────
YEAR_MIN = 8            # 至少要有 8 个有效年份才能谈"年度一致性"
YEAR_POS_RATIO = 0.6    # 正向年份占比门槛（60%）
YEAR_SHARE_MAX = 0.5    # 单一年份贡献占正向增量的最大占比（50%，超过=单年主导）
MIN_D_FWD = 0.20        # 组合口径(收盘)最小增量（每轮 5 只收益和，单位=百分点）
MIN_D_PEAK = 0.50       # 组合口径(峰值)最小增量（同样单位）


def _yearly_buckets(rows, anchors):
    """把锚点切成年度桶：[(年份, 该年锚点, 该年候选索引), ...]。"""
    by = _group(rows)
    out = []
    for y in sorted({a[:4] for a in anchors}):
        ay = [a for a in anchors if a.startswith(y)]
        if not ay:
            continue
        out.append((y, ay, {a: by.get(a) or [] for a in ay}))
    return out


def yearly_consistency(buckets, base_gates, test_gates, top=5, base_cache=None):
    """分年度一致性：逐年比较 base 与加了闸门后的组合口径。

    返回 {"pos_years", "total_years", "detail", "best_year", "best_delta", "share"}。
    防过拟合的第二道门槛：真实增量应在**多数年份**都成立，
    而不是靠个别年份（实测 pos60_buy>=80 的 2021 年单年贡献 +5.63 主导）。
    """
    pos = 0
    tot = 0
    detail = {}
    pos_sum = 0.0
    best_year = ""
    best_delta = 0.0
    for y, ay, idx in buckets:
        b = base_cache.get(y) if base_cache else None
        if b is None:
            b = evaluate(None, ay, base_gates, top, index=idx)
        c = evaluate(None, ay, test_gates, top, index=idx)
        if not b or not c:
            continue
        d = round((c.get("port_sum_fwd5") or 0) - (b.get("port_sum_fwd5") or 0), 4)
        tot += 1
        if d > 0:
            pos += 1
            pos_sum += d
        if d > best_delta:
            best_delta = d
            best_year = y
        detail[y] = {"base": b.get("port_sum_fwd5"), "cur": c.get("port_sum_fwd5"), "d": d}
    share = (best_delta / pos_sum) if pos_sum > 0 else 0.0
    return {
        "pos_years": pos,
        "total_years": tot,
        "detail": detail,
        "best_year": best_year,
        "best_delta": round(best_delta, 4),
        "pos_sum": round(pos_sum, 4),
        "share": round(share, 3),
    }


def _delta(base, cur):
    if not base or not cur:
        return None
    return {
        "d_port_sum_fwd5": round((cur["port_sum_fwd5"] or 0) - (base["port_sum_fwd5"] or 0), 4),
        "d_port_sum_peak5": round((cur["port_sum_peak5"] or 0) - (base["port_sum_peak5"] or 0), 4),
        "d_cash3_pct": round((cur["cash3_pct"] or 0) - (base["cash3_pct"] or 0), 1),
        "d_coverage": round((cur["coverage"] or 0) - (base["coverage"] or 0), 2),
        "d_port_win_pct": round((cur["port_win_pct"] or 0) - (base["port_win_pct"] or 0), 1),
    }


def verdict(base, cur, delta, mode, segs=None, yearly=None):
    """裁决：双口径同向 + 不删票不加负增量 + **分段稳健** + **年度一致** → PASS。

    segs:   {"前半": (base_metrics, cur_metrics), ...} 分段复验结果。
            2026-12-16 实测教训：全样本通过的闸门（pos60_buy>=80），
            在后半段(2017-2026)峰值口径反而恶化、单年(2021)贡献主导 → 过拟合。
            所以必须要求**各分段都不明显恶化**才采纳。
    yearly: 分年度一致性结果（正向年份数 / 有效年份数 / 单年贡献占比）。
            真实增量必须在多数年份成立，且不能靠单一年份吃全局。
    """
    reasons = []
    ok = True
    if delta is None:
        return False, ["无基线"]
    if delta["d_port_sum_fwd5"] <= 0:
        ok = False
        reasons.append("组合口径(收盘)无增量 %+0.4f" % delta["d_port_sum_fwd5"])
    if delta["d_port_sum_peak5"] <= 0:
        ok = False
        reasons.append("峰值口径无增量 %+0.4f" % delta["d_port_sum_peak5"])
    if delta["d_cash3_pct"] < 0:
        ok = False
        reasons.append("兑现≥3%% 下降 %+0.1fpp" % delta["d_cash3_pct"])
    if mode == "drop" and delta["d_coverage"] < -0.5:
        ok = False
        reasons.append("coverage 下降 %+0.2f（靠少买票抬高胜率）" % delta["d_coverage"])
    if (cur.get("anchors") or 0) < 30:
        ok = False
        reasons.append("有效锚点不足 30")
    # 最小增量幅度：全样本"微正"多为噪声（实测 pos60_buy>=80 峰值仅 +0.06 = 脆弱）
    if delta["d_port_sum_fwd5"] < MIN_D_FWD:
        ok = False
        reasons.append("组合口径增量过小 %+0.4f（门槛 %.2f）"
                       % (delta["d_port_sum_fwd5"], MIN_D_FWD))
    if delta["d_port_sum_peak5"] < MIN_D_PEAK:
        ok = False
        reasons.append("峰值口径增量过小 %+0.4f（门槛 %.2f）"
                       % (delta["d_port_sum_peak5"], MIN_D_PEAK))
    # 分段稳健性：各段不得明显恶化（收盘口径恶化 > 0.5 或峰值口径恶化 > 5% 相对值即否决）
    if segs:
        for sname, (sb, sc) in segs.items():
            if not sb or not sc:
                continue
            df = (sc.get("port_sum_fwd5") or 0) - (sb.get("port_sum_fwd5") or 0)
            dp = (sc.get("port_sum_peak5") or 0) - (sb.get("port_sum_peak5") or 0)
            bp = sb.get("port_sum_peak5") or 0
            if df < -0.5:
                ok = False
                reasons.append("%s段收盘口径恶化 %+0.4f" % (sname, df))
            elif bp and dp < -abs(bp) * 0.05:
                ok = False
                reasons.append("%s段峰值口径恶化 %+0.4f（超基线5%%）" % (sname, dp))
    # 年度一致性：多数年份正向 + 不能单年主导
    if yearly is not None:
        ty = yearly.get("total_years") or 0
        py = yearly.get("pos_years") or 0
        if ty < YEAR_MIN:
            ok = False
            reasons.append("有效年份不足 %d（只有 %d 年）" % (YEAR_MIN, ty))
        else:
            if py < YEAR_POS_RATIO * ty:
                ok = False
                reasons.append("年度一致性不足 %d/%d 正向年份（门槛 %.0f%%）"
                               % (py, ty, YEAR_POS_RATIO * 100))
            if (yearly.get("share") or 0) > YEAR_SHARE_MAX:
                ok = False
                reasons.append("单年主导 %s 贡献占比 %.0f%%（上限 %.0f%%）"
                               % (yearly.get("best_year") or "-",
                                  (yearly.get("share") or 0) * 100, YEAR_SHARE_MAX * 100))
    if ok:
        reasons.append("双口径同向 + 不删票 + 分段稳健 + 年度一致")
    return ok, reasons


def split_segments(anchors):
    """按锚点切三段（防过拟合）：前半 / 后半 / 近端。

    2026-12-16 实测教训：pos60_buy>=80 全样本通过（组合 +0.23→+0.99），
    但后半段(2017-2026)峰值口径恶化、近端(2021-2026)不通过，
    且分年度看 2021 年单年贡献 +5.63 主导 → 典型过拟合。
    引擎必须内建分段门槛，不能只看全样本。
    """
    if not anchors:
        return {}
    mid = anchors[len(anchors) // 2]
    near = "2021-01-01"
    return {
        "前半": [a for a in anchors if a <= mid],
        "后半": [a for a in anchors if a >= mid],
        "近端": [a for a in anchors if a >= near],
    }


def search(rows, anchors, base_gates, hyp_pool, top=5, penalty=BASE_PENALTY,
           segments=None):
    """在候选池上离线评估全部假设（每条假设都从当前基线出发单独评估）。

    segments: {"前半": [asof...], ...} → 每个假设额外做分段复验，纳入裁决。
    """
    base = evaluate(rows, anchors, base_gates, top)
    full_index = _group(rows)
    # 分段基线（各段的 base）
    seg_base = {}
    seg_rows = {}
    for sname, alist in (segments or {}).items():
        aset = set(alist)
        sub = [r for r in rows if r["asof"] in aset]
        seg_rows[sname] = (sub, alist)
        seg_base[sname] = evaluate(sub, alist, base_gates, top)
    # 年度基线（防过拟合第二道门槛）
    buckets = _yearly_buckets(rows, anchors)
    ybase = {y: evaluate(None, ay, base_gates, top, index=idx)
             for y, ay, idx in buckets}
    results = []
    for h in hyp_pool:
        for mode in ("drop", "pen"):
            drops, pens = base_gates
            if mode == "drop":
                g = (list(drops) + [h["pred"]], list(pens))
            else:
                g = (list(drops), list(pens) + [h["pred"]])
            cur = evaluate(None, anchors, g, top, index=full_index)
            if not cur:
                continue
            d = _delta(base, cur)
            # 分段复验
            segs = {}
            for sname, (sub, alist) in seg_rows.items():
                sc = evaluate(sub, alist, g, top)
                if sc and seg_base.get(sname):
                    segs[sname] = (seg_base[sname], sc)
            # 年度一致性复验
            yr = yearly_consistency(buckets, base_gates, g, top, base_cache=ybase)
            ok, reasons = verdict(base, cur, d, mode, segs, yr)
            results.append({
                "hyp": h, "mode": mode,
                "metrics": cur, "delta": d,
                "segments": {k: {"base": v[0], "cur": v[1],
                                 "delta": _delta(v[0], v[1])}
                             for k, v in segs.items()},
                "yearly": {"pos_years": yr["pos_years"], "total_years": yr["total_years"],
                           "share": yr["share"], "best_year": yr["best_year"],
                           "best_delta": yr["best_delta"]},
                "pass": ok, "reasons": reasons,
            })
    # 排序：先按通过，再按组合口径增量
    results.sort(key=lambda r: (1 if r["pass"] else 0,
                                r["delta"]["d_port_sum_fwd5"] if r["delta"] else -9,
                                r["delta"]["d_port_sum_peak5"] if r["delta"] else -9),
                 reverse=True)
    return base, results


def _top_candidates(results, n=12):
    """把搜索结果压成紧凑表（供人工复核"哪条最接近通过、被哪条门槛否决"）。"""
    out = []
    for x in results[:n]:
        out.append({
            "id": x["hyp"]["id"], "mode": x["mode"],
            "d_fwd": x["delta"]["d_port_sum_fwd5"],
            "d_peak": x["delta"]["d_port_sum_peak5"],
            "d_cash3": x["delta"]["d_cash3_pct"],
            "d_cov": x["delta"]["d_coverage"],
            "seg": {k: (v.get("delta") or {}) for k, v in (x.get("segments") or {}).items()},
            "yearly": x.get("yearly"),
            "pass": x["pass"], "reasons": x["reasons"]})
    return out


def iterate(rows, anchors, base_gates, hyp_pool, rounds=3, top=5, segments=None):
    """贪心迭代：每轮选一条通过的假设叠上去，再搜下一轮，直到没有新的通过项。"""
    applied = {"drops": list(base_gates[0]), "pens": list(base_gates[1])}
    applied_ids = []
    round_log = []
    for r in range(1, max(1, rounds) + 1):
        g = (applied["drops"], applied["pens"])
        base, results = search(rows, anchors, g, hyp_pool, top, segments=segments)
        passed = [x for x in results if x["pass"]
                  and x["hyp"]["id"] not in applied_ids]
        if not passed:
            round_log.append({"round": r, "picked": None,
                              "note": "无新通过假设 → 收敛", "base": base,
                              "top_candidates": _top_candidates(results)})
            break
        pick = passed[0]
        if pick["mode"] == "drop":
            applied["drops"].append(pick["hyp"]["pred"])
        else:
            applied["pens"].append(pick["hyp"]["pred"])
        applied_ids.append(pick["hyp"]["id"])
        round_log.append({
            "round": r,
            "picked": {"id": pick["hyp"]["id"], "title": pick["hyp"]["title"],
                       "mode": pick["mode"], "desc": pick["hyp"]["desc"]},
            "base": base,
            "metrics": pick["metrics"],
            "delta": pick["delta"],
            "segments": pick.get("segments"),
            "yearly": pick.get("yearly"),
            "top_candidates": _top_candidates(results),
        })
    final = evaluate(rows, anchors, (applied["drops"], applied["pens"]), top)
    return applied, applied_ids, round_log, final


# ══════════════════════════════════════════════════════════════════════
# 5. 落盘
# ══════════════════════════════════════════════════════════════════════

def _conclusion(base, final, applied_ids):
    if not final:
        return "无有效锚点，未得出结论"
    if not applied_ids:
        return ("在 %d 锚点上，%d 条候选假设全部未通过「双口径同向 + 不删票 + 分段稳健 + "
                "年度一致(≥%.0f%%年份正向、无单年主导)」门槛 → 当前生产参数已接近本数据下的"
                "局部最优，不建议新增闸门"
                % (final.get("anchors") or 0, len(hypotheses()) * 2, YEAR_POS_RATIO * 100))
    return ("贪心迭代采纳 %d 条闸门：%s；组合口径(收盘) %+0.4f → %+0.4f，"
            "峰值口径 %+0.4f → %+0.4f，兑现≥3%% %.1f%% → %.1f%%"
            % (len(applied_ids), " + ".join(applied_ids),
               base.get("port_sum_fwd5") or 0, final.get("port_sum_fwd5") or 0,
               base.get("port_sum_peak5") or 0, final.get("port_sum_peak5") or 0,
               base.get("cash3_pct") or 0, final.get("cash3_pct") or 0))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2008-01-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--step", type=int, default=15, help="锚点间隔（交易日）")
    ap.add_argument("--hold", type=int, default=5, help="前向持有根数")
    ap.add_argument("--top", type=int, default=5, help="每轮取前 N 只（生产同款）")
    ap.add_argument("--max-items", type=int, default=50, help="每锚点候选上限（供离线重排）")
    ap.add_argument("--keep", type=int, default=600, help="每票保留最近 K 线根数")
    ap.add_argument("--rounds", type=int, default=3, help="贪心迭代轮数")
    ap.add_argument("--schemes", default=PROD_SCHEMES, help="WBO 档位（生产默认 A）")
    ap.add_argument("--sell-mode", default=PROD_COOLDOWN, help="卖出冷却档（生产 on）")
    ap.add_argument("--keep-resonance", action="store_true",
                    help="保留 resonance_ambush 加分（默认置空消前视）")
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--from-json", default=None,
                    help="复用已有产物的 rows（离线重跑搜索，不重新采集，省 15 分钟）")
    a = ap.parse_args(argv)

    print("══ 回测自分析 + 自动寻优 ══")
    print("窗口 %s ~ %s｜锚点间隔 %d｜档位 %s｜top%d｜持有 %d 根"
          % (a.start, a.end or "今", a.step, a.schemes, a.top, a.hold))
    t0 = time.time()
    if a.from_json:
        with open(a.from_json, encoding="utf-8") as f:
            doc = json.load(f)
        rows = doc.get("rows") or []
        anchors = doc.get("anchors_list") or sorted({r["asof"] for r in rows})
        print("复用 %s：%d 锚点 / %d 候选（跳过采集）"
              % (a.from_json, len(anchors), len(rows)))
    else:
        pack = collect(a)
        rows, anchors = pack["rows"], pack["anchors"]
        print("采集完成：%d 锚点 / %d 候选  %.0fs" % (len(anchors), len(rows), time.time() - t0))
    if not rows:
        print("无候选，退出")
        return 1

    diag = diagnose(rows)
    print("\n── 诊断：维度区分度（候选层面 fwd5）──")
    for key, title, _e in DIAG_DIMS:
        d = diag[key]
        if not d["buckets"]:
            continue
        print("  %-16s 区分度 %5.1fpp  最好=%s 最差=%s" % (
            title, d["spread_win_pp"], d["best_bucket"] or "-", d["worst_bucket"] or "-"))

    hyp_pool = hypotheses()
    base_gates = ([], [])
    segments = split_segments(anchors)
    print("\n── 分段复验窗口（防过拟合）──")
    for sname, alist in segments.items():
        print("  %-6s 锚点 %d 个（%s ~ %s）"
              % (sname, len(alist), alist[0] if alist else "-",
                 alist[-1] if alist else "-"))
    print("\n── 搜索 + 迭代 ──")
    applied, applied_ids, round_log, final = iterate(
        rows, anchors, base_gates, hyp_pool, rounds=a.rounds, top=a.top,
        segments=segments)
    base = evaluate(rows, anchors, base_gates, a.top)
    for rl in round_log:
        p = rl.get("picked")
        if not p:
            print("  轮 %d：%s" % (rl["round"], rl.get("note")))
            tc = rl.get("top_candidates") or []
            if tc:
                print("        最接近通过的假设（全部被门槛否决）：")
                for x in tc[:6]:
                    y = x.get("yearly") or {}
                    print("          %-16s[%-4s] 组合 %+0.4f / 峰值 %+0.4f / 兑现%+0.1fpp "
                          "/ 覆盖%+0.2f｜年度 %d/%d 正向(单年占比%.0f%%)"
                          % (x["id"], x["mode"], x["d_fwd"], x["d_peak"], x["d_cash3"],
                             x["d_cov"], y.get("pos_years") or 0, y.get("total_years") or 0,
                             (y.get("share") or 0) * 100))
                    print("              否决：%s" % " / ".join(x["reasons"]))
            continue
        d = rl["delta"]
        print("  轮 %d：采纳 %-22s [%s]  组合 %+0.4f / 峰值 %+0.4f / 兑现%+0.1fpp / 覆盖%+0.2f"
              % (rl["round"], p["id"], p["mode"], d["d_port_sum_fwd5"],
                 d["d_port_sum_peak5"], d["d_cash3_pct"], d["d_coverage"]))
        for sname, sv in (rl.get("segments") or {}).items():
            sd = sv.get("delta") or {}
            print("        %-4s段 组合 %+0.4f / 峰值 %+0.4f / 兑现%+0.1fpp"
                  % (sname, sd.get("d_port_sum_fwd5", 0), sd.get("d_port_sum_peak5", 0),
                     sd.get("d_cash3_pct", 0)))
        yv = rl.get("yearly") or {}
        if yv:
            print("        年度 %d/%d 正向｜单年最大 %s %+0.4f（占 %.0f%%）"
                  % (yv.get("pos_years") or 0, yv.get("total_years") or 0,
                     yv.get("best_year") or "-", yv.get("best_delta") or 0,
                     (yv.get("share") or 0) * 100))

    concl = _conclusion(base, final, applied_ids)
    print("\n══ 结论 ══\n%s" % concl)

    doc = {
        "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "name": "回测自分析 + 自动寻优（self-optimizer）",
        "cmd": ("python smalltools/bt/self_optimizer.py --start %s --step %d --rounds %d "
                "--schemes %s" % (a.start, a.step, a.rounds, a.schemes)),
        "window": {"start": a.start, "end": anchors[-1] if anchors else "",
                   "step_trading_days": a.step, "hold": a.hold, "top": a.top,
                   "schemes": a.schemes, "sell_mode": a.sell_mode,
                   "keep_resonance": bool(a.keep_resonance)},
        "anchors": len(anchors),
        "anchors_list": anchors,
        "candidates": len(rows),
        "n_hypotheses": len(hyp_pool) * 2,
        "gate_thresholds": {
            "year_min": YEAR_MIN, "year_pos_ratio": YEAR_POS_RATIO,
            "year_share_max": YEAR_SHARE_MAX,
            "min_d_fwd": MIN_D_FWD, "min_d_peak": MIN_D_PEAK,
        },
        "segments": {k: {"anchors": len(v), "start": v[0] if v else "",
                         "end": v[-1] if v else ""} for k, v in segments.items()},
        "base": base,
        "final": final,
        "applied_gates": applied_ids,
        "conclusion": concl,
        "diagnose": diag,
        "rounds": round_log,
        "hypotheses": hyp_pool,
        "rows": rows,
    }
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("\n产物 → %s" % a.out)
    if os.path.isdir(ARCHIVE_DIR):
        ap_path = os.path.join(ARCHIVE_DIR, "self_optimizer.json")
        with open(ap_path, "w", encoding="utf-8") as f:
            json.dump({k: v for k, v in doc.items() if k != "rows"},
                      f, ensure_ascii=False, indent=1)
        print("归档 → %s" % ap_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
