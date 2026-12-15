# -*- coding: utf-8 -*-
"""选股「选到跌的票」归因分析（2026-12-15 用户口径）。

用户口径：「如果准确率低，自我研究自我分析一下，为啥选到跌的票，
是跟大盘有关还是跟板块有关系」。

本脚本吃 `usecase_bt_accuracy.py` 的**锚点明细**（partial jsonl），对每一笔
已成交交易做归因，回答两个问题：
  ① 亏钱的那批票，是不是**大盘环境**决定的？
  ② 还是**所属板块**决定的？

## 归因维度（全部只看买入日及之前的数据 → 无未来函数）

**大盘维度**（`market_env.state3` 同口径，跌透/中线/强势）：
  - `mkt`：大盘三态（跌透 / 中线 / 强势）
  - `mkt20`：上证 20 日涨幅分桶（<−10% / −10~0 / 0~10 / >10%）
  - `idx4`：四大指数方向（上证/科创50/创业板/深成 多数向上？up/down/mixed）

**板块维度**（`sector_gate.sector_series` 等权日涨幅，本地日K）：
  - `sec`：该票所属行业
  - `sec20`：板块 20 日等权涨幅分桶（<−10% / −10~0 / 0~10 / >10%）
  - `sec_rel`：个股 20 日 − 板块 20 日（跑赢/跑输板块）
  - `sec_rel5`：个股 5 日 − 板块 5 日

**个股维度**（控制变量）：
  - `pos60`：买入日收盘在 60 日区间的位置（0=最低 100=最高）
  - `score`：该笔的引擎打分（若明细里有）

## 输出
1. 分桶胜率表：大盘三态 × 板块 20 日四档 → n / 胜率 / 均收益 / PF
2. **赔钱归因**：亏损单里，各维度「处于不利档」的比例 vs 盈利单
3. **单变量显著性**：每个维度单独分桶的胜率差（找最强解释变量）
4. 结论段：自动判定「大盘为主 / 板块为主 / 个股为主 / 混合」

用法：
    python smalltools/bt/loss_attribution.py --partial data/backtest/accuracy/_partial_xxx.jsonl
产物：data/stats/loss_attribution.json
"""
import argparse
import datetime
import json
import os
import re
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

import kline.kline_store as KS          # noqa: E402

OUT = os.path.join(ROOT, "data", "stats", "loss_attribution.json")

# 四大指数（口径与 AGENTS.md 一致）
FOUR_IDX = ["sh000001", "sh000688", "sz399006", "sz399001"]


# ── 工具 ────────────────────────────────────────────────────────────
def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _clean(snaps):
    """剔除脏点（close<=0 / 日涨跌>21%）——与回测同口径。"""
    out, prev = [], None
    for s in snaps:
        c = _f(s.get("close"))
        if c <= 0:
            prev = None
            continue
        if prev and prev > 0 and abs(c / prev - 1.0) > 0.21:
            prev = None
            continue
        out.append(s)
        prev = c
    return out


def _bucket(v, edges=(-10.0, 0.0, 10.0)):
    """按固定阈值分桶：edges 升序。"""
    if v is None:
        return "NA"
    for i, e in enumerate(edges):
        if v < e:
            return ["<<%g" % e, "%g~%g" % (edges[i - 1] if i else -999, e)][-1] if i else "<%g" % e
    return ">%g" % edges[-1]


def _bucket4(v):
    """四档：<−10% / −10~0 / 0~10 / >10%。"""
    if v is None:
        return "NA"
    if v < -10.0:
        return "1_<-10%"
    if v < 0.0:
        return "2_-10~0%"
    if v < 10.0:
        return "3_0~10%"
    return "4_>10%"


def _pos60(closes, i):
    """收盘在近 60 日区间位置（0~100）。"""
    if i < 0 or i >= len(closes):
        return None
    win = closes[max(0, i - 59):i + 1]
    if len(win) < 2:
        return None
    lo, hi = min(win), max(win)
    if hi <= lo:
        return 50.0
    return (closes[i] - lo) / (hi - lo) * 100.0


def _entry_date(item):
    """从 entry_reason 里抽买入日期（形如「... 2015-02-11 ...」）。"""
    er = str(item.get("entry_reason") or "")
    m = re.search(r"(20\d{2}-\d{2}-\d{2})", er)
    if m:
        return m.group(1)
    # 兜底：锚点本身（无日期信息时用锚点近似）
    return None


def _stat(recs):
    """recs = [ret,...] → n / 胜率 / 均值 / PF。"""
    if not recs:
        return {"n": 0, "win": 0.0, "mean": 0.0, "pf": 0.0}
    win = sum(1 for v in recs if v > 0)
    g = sum(v for v in recs if v > 0)
    l = -sum(v for v in recs if v < 0)
    return {"n": len(recs), "win": round(100.0 * win / len(recs), 1),
            "mean": round(sum(recs) / len(recs), 3),
            "pf": round(g / l, 2) if l > 0 else 0.0}


# ── 数据准备 ────────────────────────────────────────────────────────
class Ctx(object):
    """一次性准备：大盘指数、行业映射、板块序列缓存。"""

    def __init__(self, store):
        self.store = store
        self.snaps = {}          # secid -> 已清洗 snaps
        for sec, e in store.items():
            self.snaps[sec] = _clean(e.get("snaps") or [])
        self.ind = {}
        try:
            from util.industry_map import build_industry
            self.ind = build_industry() or {}
        except Exception:
            self.ind = {}
        # 板块成分（data/push_static.json 的 board_members，474 个板块）：
        # 覆盖 845/854 只（行业映射只有 271 只），一只票可属多个板块。
        self.boards = {}          # secid -> [板块名]
        self.board_members = {}   # 板块名 -> [secid]
        try:
            _p = os.path.join(ROOT, "data", "push_static.json")
            _d = json.load(open(_p, encoding="utf-8"))
            _items = ((_d.get("board_members") or {}).get("items") or {})
            for _b, _mem in _items.items():
                _mem = list(_mem or [])
                self.board_members[_b] = _mem
                for _m in _mem:
                    self.boards.setdefault(_m, []).append(_b)
        except Exception:
            pass
        self._rev = None
        self._sec_cache = {}
        self._board_cache = {}

    @staticmethod
    def secid(code):
        """裸 6 位代码 → secid（sh/sz + 代码）。"""
        c6 = "".join(ch for ch in str(code) if ch.isdigit())[-6:]
        if not c6:
            return ""
        pre = "sh" if c6[0] in ("6", "9") else "sz"
        return pre + c6

    @property
    def rev(self):
        if self._rev is None:
            rev = defaultdict(list)
            for c6, name in self.ind.items():
                if not c6 or not name:
                    continue
                pre = "sh" if str(c6)[0] in ("6", "9") or str(c6).startswith("688") else "sz"
                rev[name].append(pre + str(c6))
            self._rev = rev
        return self._rev

    def board_ret(self, board, date, n=20):
        """板块等权 n 日涨幅%（成分来自 push_static board_members，本地日K，无未来函数）。"""
        if not board:
            return None
        key = ("B", board, date, n)
        if key in self._board_cache:
            return self._board_cache[key]
        members = self.board_members.get(board) or []
        per_day = defaultdict(list)
        for sid in members:
            sn = self.snaps.get(sid) or []
            if not sn:
                continue
            idx = None
            for i, s in enumerate(sn):
                if str(s.get("date"))[:10] <= date:
                    idx = i
                else:
                    break
            if idx is None or idx < 1:
                continue
            for i in range(max(1, idx - n), idx + 1):
                p0 = _f(sn[i - 1].get("close"))
                p1 = _f(sn[i].get("close"))
                if p0 > 0 and p1 > 0:
                    per_day[str(sn[i].get("date"))[:10]].append((p1 / p0 - 1) * 100)
        vals = []
        for d in sorted(per_day)[-n:]:
            vals.append(sum(per_day[d]) / len(per_day[d]))
        out = sum(vals) if len(vals) == n else (sum(vals) / len(vals) * n if vals else None)
        self._board_cache[key] = out
        return out

    def board_ret20(self, code, date, n=20):
        """个股所属板块等权涨幅的**中位数**%（一只票可属多个板块，取中位数抗单板块噪声）。"""
        sid = self.secid(code)
        boards = self.boards.get(sid) or []
        if not boards:
            return None, []
        vals = []
        for b in boards:
            r = self.board_ret(b, date, n)
            if r is not None:
                vals.append(r)
        if not vals:
            return None, boards
        vals.sort()
        mid = len(vals) // 2
        med = vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2.0
        return med, boards

    def slice_to(self, secid, date):
        """取 secid 截至 date（含）的 snaps 索引。"""
        sn = self.snaps.get(secid) or []
        if not sn or not date:
            return None, None
        idx = None
        for i, s in enumerate(sn):
            if str(s.get("date"))[:10] <= date:
                idx = i
            else:
                break
        if idx is None:
            return None, None
        return sn, idx

    def mkt_state(self, date):
        """大盘三态（state3 同口径，用上证）。"""
        try:
            from market.market_env import state3
            sn, i = self.slice_to("sh000001", date)
            if not sn or i is None or i < 60:
                return "NA", None, None
            st = state3(sn[:i + 1])
            closes = [_f(s.get("close")) for s in sn[:i + 1]]
            chg20 = (closes[i] / closes[i - 20] - 1) * 100 if i >= 20 and closes[i - 20] > 0 else None
            return st.get("label") or "NA", chg20, st.get("pos60")
        except Exception:
            return "NA", None, None

    def idx4(self, date):
        """四大指数方向：up / down / mixed。"""
        ups = 0
    # noqa: E306
        tot = 0
        for sec in FOUR_IDX:
            sn, i = self.slice_to(sec, date)
            if not sn or i is None or i < 21:
                continue
            closes = [_f(s.get("close")) for s in sn[:i + 1]]
            if closes[i - 20] <= 0:
                continue
            tot += 1
            if closes[i] > closes[i - 20]:
                ups += 1
        if not tot:
            return "NA"
        if ups == tot:
            return "up"
        if ups == 0:
            return "down"
        return "mixed"

    def sector_of(self, code):
        bare = "".join(ch for ch in str(code) if ch.isdigit())[-6:]
        return self.ind.get(bare) or ""

    def sector_ret(self, sector, date, n=20):
        """板块等权 n 日涨幅%（本地日K，无未来函数）。"""
        if not sector:
            return None
        key = (sector, date, n)
        if key in self._sec_cache:
            return self._sec_cache[key]
        members = self.rev.get(sector) or []
        per_day = defaultdict(list)
        for sid in members:
            sn = self.snaps.get(sid) or []
            if not sn:
                continue
            idx = None
            for i, s in enumerate(sn):
                if str(s.get("date"))[:10] <= date:
                    idx = i
                else:
                    break
            if idx is None or idx < 1:
                continue
            for i in range(max(1, idx - n), idx + 1):
                p0 = _f(sn[i - 1].get("close"))
                p1 = _f(sn[i].get("close"))
                if p0 > 0 and p1 > 0:
                    per_day[str(sn[i].get("date"))[:10]].append((p1 / p0 - 1) * 100)
        vals = []
        for d in sorted(per_day)[-n:]:
            vals.append(sum(per_day[d]) / len(per_day[d]))
        out = sum(vals) if len(vals) == n else (sum(vals) / len(vals) * n if vals else None)
        self._sec_cache[key] = out
        return out


# ── 主流程 ──────────────────────────────────────────────────────────
def analyze(rows, ctx, verbose=True):
    """rows = 明细锚点列表 → 逐笔归因。"""
    recs = []
    for r in rows:
        anchor = str(r.get("anchor") or "")
        for ttype, items in (r.get("types") or {}).items():
            for it in items or []:
                ret = _f(it.get("ret"))
                code = it.get("code") or ""
                ed = _entry_date(it) or anchor
                rec = {"type": ttype, "code": code, "name": it.get("name") or "",
                       "ret": ret, "anchor": anchor, "entry_date": ed,
                       "win": ret > 0, "days": it.get("days"), "reason": it.get("reason"),
                       "scheme": it.get("scheme")}
                # 大盘
                label, chg20, _p60 = ctx.mkt_state(ed)
                rec["mkt"] = label
                rec["mkt20"] = chg20
                rec["mkt20_b"] = _bucket4(chg20)
                rec["idx4"] = ctx.idx4(ed)
                # 板块
                sec = ctx.sector_of(code)
                rec["sec"] = sec or "NA"
                sret = ctx.sector_ret(sec, ed, 20) if sec else None
                rec["sec20"] = sret
                rec["sec20_b"] = _bucket4(sret)
                # 板块成分维度（覆盖 845/854，替代行业映射的 271 只覆盖）
                bret, boards = ctx.board_ret20(code, ed, 20)
                rec["sec_board"] = boards[0] if boards else "NA"
                rec["sec_board_n"] = len(boards)
                rec["sec20_board"] = bret
                rec["sec20_board_b"] = _bucket4(bret)
                # 个股
                pre = "sh" if code.startswith(("sh6", "sh9")) else "sz"
                sn, i = ctx.slice_to(pre + code[2:] if code[:2] in ("sh", "sz") else code, ed)
                closes = [_f(s.get("close")) for s in sn[:i + 1]] if sn and i is not None else []
                rec["pos60"] = _pos60(closes, len(closes) - 1) if closes else None
                if closes and len(closes) > 20:
                    st20 = (closes[-1] / closes[-21] - 1) * 100
                else:
                    st20 = None
                rec["stk20"] = st20
                # 相对板块
                if st20 is not None and sret is not None:
                    rec["rel20"] = st20 - sret
                else:
                    rec["rel20"] = None
                # pos60 分档（追高程度）
                p60 = rec["pos60"]
                if p60 is None:
                    rec["pos60_b"] = "NA"
                elif p60 < 30:
                    rec["pos60_b"] = "1_极低0-30"
                elif p60 < 60:
                    rec["pos60_b"] = "2_中低30-60"
                elif p60 < 85:
                    rec["pos60_b"] = "3_偏高60-85"
                else:
                    rec["pos60_b"] = "4_贴顶85-100"
                recs.append(rec)
    return recs


def bucket_report(recs, key, title):
    """单维度分桶报告。"""
    g = defaultdict(list)
    for r in recs:
        g[r.get(key)].append(r["ret"])
    out = {}
    print("\n── %s ──" % title)
    print("%-14s %6s %8s %9s %7s" % ("桶", "n", "胜率", "均收益", "PF"))
    for k in sorted(g, key=lambda x: str(x)):
        s = _stat(g[k])
        out[str(k)] = s
        print("%-14s %6d %7.1f%% %+8.2f%% %7.2f" % (str(k), s["n"], s["win"], s["mean"], s["pf"]))
    return out


DIM_TITLES = (("mkt", "大盘三态"), ("mkt20_b", "上证20日涨幅"),
              ("idx4", "四大指数方向"), ("sec20_b", "板块20日涨幅"),
              ("sec20_board_b", "板块成分20日涨幅"), ("pos60_b", "个股pos60"))


def _buckets_quiet(recs, key):
    g = defaultdict(list)
    for r in recs:
        g[r.get(key)].append(r["ret"])
    return {str(k): _stat(v) for k, v in g.items()}


def type_dims(recs):
    """**分周期**维度分桶。

    四个周期持有期差 50 倍（短线均持 2.8 日 / 长线 156.6 日），
    「买入日 pos60」「板块 20 日涨幅」在长线里含义完全不同 → 混算会得出
    互相矛盾的结论，必须分周期看。
    """
    out = {}
    for t in sorted({r["type"] for r in recs}):
        sub = [r for r in recs if r["type"] == t]
        d = {"overall": _stat([r["ret"] for r in sub])}
        for k, _title in DIM_TITLES:
            d[k] = _buckets_quiet(sub, k)
        # 关键对比：极低 vs 贴顶 / 板块冷 vs 热
        def _gap(key, a_, b_):
            s1 = _stat([r["ret"] for r in sub if r.get(key) == a_])
            s2 = _stat([r["ret"] for r in sub if r.get(key) == b_])
            return {"gap_pp": round(s1["win"] - s2["win"], 1), "n_a": s1["n"], "n_b": s2["n"],
                    "win_a": s1["win"], "win_b": s2["win"], "mean_a": s1["mean"],
                    "mean_b": s2["mean"]}
        d["gaps"] = {
            "pos60_极低vs贴顶": _gap("pos60_b", "1_极低0-30", "4_贴顶85-100"),
            "mkt_跌透vs强势": _gap("mkt", "跌透", "强势"),
            "mkt20_冷vs热": _gap("mkt20_b", "1_<-10%", "4_>10%"),
            "sec20_冷vs热": _gap("sec20_b", "1_<-10%", "4_>10%"),
            "sec_board_冷vs热": _gap("sec20_board_b", "1_<-10%", "4_>10%"),
        }
        out[t] = d
    return out


def print_type_dims(by_type):
    print("\n══ 分周期维度对比（持有期不同，必须分周期看）══")
    for t, d in by_type.items():
        o = d["overall"]
        print("\n【%s】n=%d 胜率%.1f%% 均值%+.2f%% PF%.2f" % (t, o["n"], o["win"], o["mean"], o["pf"]))
        for name, g in d["gaps"].items():
            print("   %-22s %+6.1fpp  (n=%d vs %d | 胜%.1f%% vs %.1f%% | 均%+.2f%% vs %+.2f%%)"
                  % (name, g["gap_pp"], g["n_a"], g["n_b"], g["win_a"], g["win_b"],
                     g["mean_a"], g["mean_b"]))


def cross_report(recs):
    """大盘三态 × 板块 20 日四档 交叉表。"""
    g = defaultdict(list)
    for r in recs:
        g[(r.get("mkt"), r.get("sec20_b"))].append(r["ret"])
    print("\n── 大盘三态 × 板块20日 交叉（胜率/均收益/n）──")
    mks = ["跌透", "中线", "强势", "NA"]
    bks = ["1_<-10%", "2_-10~0%", "3_0~10%", "4_>10%", "NA"]
    print("%-8s" % "大盘\\板块" + "".join("%-22s" % b for b in bks))
    out = {}
    for mk in mks:
        row = "%-8s" % mk
        for bk in bks:
            s = _stat(g.get((mk, bk), []))
            out["%s|%s" % (mk, bk)] = s
            row += "%-22s" % ("%d/%.0f%%/%+.1f" % (s["n"], s["win"], s["mean"]))
        print(row)
    return out


def loss_profile(recs):
    """亏损单 vs 盈利单 的维度分布对比（找最强区分变量）。"""
    wins = [r for r in recs if r["win"]]
    loss = [r for r in recs if not r["win"]]
    print("\n── 亏损单 vs 盈利单 维度分布（区分度）──")
    print("%-12s %-22s %-22s %8s" % ("维度", "亏损单分布", "盈利单分布", "区分度"))
    out = {}
    for key in ("mkt", "mkt20_b", "idx4", "sec20_b", "sec20_board_b", "pos60_b"):
        cw = Counter(r.get(key) for r in loss)
        cwin = Counter(r.get(key) for r in wins)
        nl = max(1, len(loss))
        nw = max(1, len(wins))
        keys = sorted(set(list(cw) + list(cwin)), key=str)
        # 区分度 = 各桶「亏损占比 − 盈利占比」的最大绝对差
        diffs = []
        for k in keys:
            pl = 100.0 * cw.get(k, 0) / nl
            pw = 100.0 * cwin.get(k, 0) / nw
            diffs.append((abs(pl - pw), k, pl, pw))
        diffs.sort(reverse=True)
        d, k, pl, pw = diffs[0]
        print("%-12s %-22s %-22s %8.1fpp" % (
            key, ("%s=%.0f%%" % (k, pl)), ("%s=%.0f%%" % (k, pw)), d))
        out[key] = {"worst_bucket": k, "loss_pct": round(pl, 1), "win_pct": round(pw, 1),
                    "gap_pp": round(d, 1),
                    "loss_dist": {str(x): cw.get(x, 0) for x in keys},
                    "win_dist": {str(x): cwin.get(x, 0) for x in keys}}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--partial", default=None, help="锚点明细 jsonl（可多份，逗号分隔）")
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--top-sec", type=int, default=8, help="列出亏损最多的板块")
    a = ap.parse_args(argv)

    files = (a.partial or "").split(",") if a.partial else []
    files = [f.strip() for f in files if f.strip()]
    if not files:
        import glob
        files = sorted(glob.glob(os.path.join(ROOT, "data", "backtest", "accuracy",
                                             "_partial_2026-12-15*.jsonl")))
    rows = []
    seen = set()
    for f in files:
        if not os.path.isfile(f):
            continue
        for line in open(f, encoding="utf-8"):
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except Exception:
                continue
            key = r.get("anchor")
            if key in seen:
                continue
            seen.add(key)
            rows.append(r)
    rows.sort(key=lambda r: str(r.get("anchor") or ""))
    print("明细 %d 锚点（%s）" % (len(rows), " + ".join(os.path.basename(f) for f in files[:4])))

    store = KS.load_store()
    ctx = Ctx(store)
    recs = analyze(rows, ctx)
    print("归因交易 %d 笔" % len(recs))
    if not recs:
        return 1

    overall = _stat([r["ret"] for r in recs])
    print("总体：n=%d 胜率%.1f%% 均值%+.2f%% PF%.2f" % (
        overall["n"], overall["win"], overall["mean"], overall["pf"]))

    rep = {
        "built_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "anchors": len(rows), "files": [os.path.basename(f) for f in files],
        "overall": overall,
        "by_type": {t: _stat([r["ret"] for r in recs if r["type"] == t])
                    for t in sorted({r["type"] for r in recs})},
    }
    for key, title in (("mkt", "大盘三态"), ("mkt20_b", "上证20日涨幅"),
                       ("idx4", "四大指数方向"), ("sec20_b", "板块20日涨幅"),
                       ("sec20_board_b", "板块成分20日涨幅(全覆盖)"),
                       ("pos60_b", "个股pos60(追高程度)")):
        rep["by_" + key] = bucket_report(recs, key, title)
    rep["cross_mkt_sec"] = cross_report(recs)
    rep["loss_profile"] = loss_profile(recs)
    rep["by_type_dims"] = type_dims(recs)
    print_type_dims(rep["by_type_dims"])

    # 亏损最多的板块
    loss_by_sec = defaultdict(list)
    loss_by_board = defaultdict(list)
    for r in recs:
        if not r["win"]:
            loss_by_sec[r["sec"]].append(r)
            if r.get("sec_board") and r.get("sec_board") != "NA":
                loss_by_board[r["sec_board"]].append(r)
    worst = sorted(loss_by_sec.items(), key=lambda kv: len(kv[1]), reverse=True)[:a.top_sec]
    print("\n── 亏损最多的板块（n / 胜率 / 均值）──")
    rep["worst_sectors"] = []
    for sec, rs in worst:
        s = _stat([x["ret"] for x in rs])
        print("%-14s n=%-4d 胜率%.0f%% 均值%+.2f%%" % (sec, s["n"], s["win"], s["mean"]))
        rep["worst_sectors"].append({"sector": sec, **s})
    worst_b = sorted(loss_by_board.items(), key=lambda kv: len(kv[1]), reverse=True)[:a.top_sec]
    print("\n── 亏损最多的板块成分（push_static board_members，覆盖更全）──")
    rep["worst_boards"] = []
    for bd, rs in worst_b:
        s = _stat([x["ret"] for x in rs])
        print("%-16s n=%-4d 胜率%.0f%% 均值%+.2f%%" % (bd, s["n"], s["win"], s["mean"]))
        rep["worst_boards"].append({"board": bd, **s})

    # ── 自动结论 ──
    def bucket_gap(key, a_, b_):
        s1 = _stat([r["ret"] for r in recs if r.get(key) == a_])
        s2 = _stat([r["ret"] for r in recs if r.get(key) == b_])
        return s1["win"] - s2["win"], s1["n"], s2["n"]

    gaps = []
    g1 = bucket_gap("mkt", "跌透", "强势")
    gaps.append(("大盘三态(跌透 vs 强势)", g1[0], g1[1], g1[2]))
    g2 = bucket_gap("mkt20_b", "1_<-10%", "4_>10%")
    gaps.append(("上证20日(<-10% vs >10%)", g2[0], g2[1], g2[2]))
    g3 = bucket_gap("sec20_b", "1_<-10%", "4_>10%")
    gaps.append(("板块20日(<-10% vs >10%)", g3[0], g3[1], g3[2]))
    g4 = bucket_gap("idx4", "down", "up")
    gaps.append(("四大指数(down vs up)", g4[0], g4[1], g4[2]))
    g5 = bucket_gap("pos60_b", "1_极低0-30", "4_贴顶85-100")
    gaps.append(("个股pos60(极低 vs 贴顶)", g5[0], g5[1], g5[2]))
    g6 = bucket_gap("sec20_board_b", "1_<-10%", "4_>10%")
    gaps.append(("板块成分20日(<-10% vs >10%)", g6[0], g6[1], g6[2]))
    gaps.sort(key=lambda x: -abs(x[1]) if x[1] is not None else 0)
    print("\n── 变量区分度排行（胜率差，pp；正=前者更好）──")
    for name, gap, n1, n2 in gaps:
        print("%-28s %+6.1fpp  (n=%d vs %d)" % (name, gap if gap is not None else 0, n1, n2))
    rep["variable_gaps"] = [{"name": n, "win_gap_pp": g, "n_a": a_, "n_b": b_}
                            for n, g, a_, b_ in gaps]

    # 结论判定：大盘 vs 板块 vs 个股位置
    def _gap(prefix):
        for n, g, a_, b_ in gaps:
            if n.startswith(prefix):
                return g or 0
        return 0

    mkt_gap = _gap("大盘三态")
    sec_gap = _gap("板块20日")
    board_gap = _gap("板块成分20日")
    pos_gap = _gap("个股pos60")
    # 板块维度取两种口径的较大者（行业映射覆盖 271 只 / 板块成分覆盖 845 只）
    sec_gap_best = max(sec_gap, board_gap)
    cands = {"大盘": abs(mkt_gap), "板块": abs(sec_gap_best), "个股位置": abs(pos_gap)}
    top = max(cands, key=lambda k: cands[k])
    detail = "大盘%.1fpp / 板块%.1fpp（成分口径%.1fpp）/ 个股位置%.1fpp" % (
        mkt_gap, sec_gap, board_gap, pos_gap)
    if cands["个股位置"] >= max(cands["大盘"], cands["板块"]) * 1.3:
        verdict = ("**主因是「个股位置（追高）」**：%s。"
                   "「选到跌的票」实为选到涨太多的票 —— pos60 贴顶时胜率与期望最差；"
                   "大盘/板块是通过抬高选中票的 pos60（强势市场里选股被推到高位）间接起作用。" % detail)
    elif cands["大盘"] >= max(cands["板块"], cands["个股位置"]) * 1.3:
        verdict = ("**主因是大盘环境**：%s。"
                   "大盘状态区分度最高（强势大盘反而选出更多贴顶票）。" % detail)
    elif cands["板块"] >= max(cands["大盘"], cands["个股位置"]) * 1.3:
        verdict = ("**主因是板块**：%s。"
                   "板块 20 日强度区分度最高（板块已大涨时追进去最差）。" % detail)
    else:
        verdict = ("**三因素混合**：%s。"
                   "大盘、板块、个股位置区分度接近，说明「选到跌的票」是多因素叠加。" % detail)
    print("\n【结论】%s" % verdict)
    rep["verdict"] = verdict
    rep["verdict_parts"] = {"mkt_gap_pp": round(mkt_gap, 1),
                             "sec_gap_pp": round(sec_gap, 1),
                             "sec_board_gap_pp": round(board_gap, 1),
                             "pos60_gap_pp": round(pos_gap, 1),
                             "top": top}

    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1)
    print("产物 → %s" % a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
