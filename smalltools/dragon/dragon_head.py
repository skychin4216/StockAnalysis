# -*- coding: utf-8 -*-
"""龙头节点选股（依据 `E:\\Android\\思路\\龙头节点选股方案.md`，2026-11-05 落码）

方案四步走 → 全部变成可计算函数：

    第 1 步 情绪周期  emotion_series()  —— 现在该不该出手（天花板）
    第 2 步 板块强度  sector_series()   —— 钱在哪条线（战场）
    第 3 步 龙头打分  score_events()    —— 谁是龙头 / 谁只是跟风（人选）
    第 4 步 坏节点    bad_node()        —— 什么时候走（离场）

打分表（满分 10，口径与方案 §3.2 一致，全部用日线可算，无未来函数）：
    A 技术突破 3 分：放量突破 60 日前高 / 阳线实体占比 / 次日不跌回
    B 情绪领先 4 分（权重最高）：板块内第一 / 有带动性 / 分歧日抗跌 / 量能充分
    C 板块配合 3 分：主线三条硬标准 / 梯队完整 / 细分方向一致
    一票否决：连续一字板无换手

★「真龙头」判定（用户 2026-11-05 口径，本模块的核心增补）：
    大市值老龙头不一定在下一波启动（筹码复杂、套牢盘多、成交量小），
    所以真龙头 = 打分够 + 情绪强 + **不是滞涨老龙头** + 有换手 + 不在业绩披露期。
    板块内排序时**真龙头永远排第一位**（空间龙/高度板不排第一）。

★ 短线应用（用户口径：均线粘合很难选，要结合 一字板/两板/三板）：
    short_pick() = 龙头分 + 连板梯队（1/2/3 板 + 换手） + 均线粘合（辅助加分）
    输出「次日计划」：低吸价 / 打板条件 / 放弃理由。

数据边界（诚实说明）：
    · 宇宙 = data/kline_store.json 全池（725 只，双创核心 + ETF/机构池），
      **不是全 A 股 5400 只**，涨停家数只能用「池内比例」换算，故阈值走比例不走绝对家数。
    · 板块归属 = data/picks/hot_sector_pool.json（ETF 成分）+ data/etf_holdings.json，
      覆盖约 5 成池子；无板块的票只参与技术分，不参与情绪/板块分。
    · 资金流无历史（只有当日缓存），用「量价资金代理」= 成交额 × 涨幅符号代替主力净流入。
    · 流通市值取腾讯实时快照（静态），用作「老龙头/中军」分层的近似。

用法：
    python smalltools/dragon/dragon_head.py                 # 今日龙头名单（PC 终端）
    python smalltools/dragon/dragon_head.py --json          # 机器可读
    python smalltools/dragon/dragon_head.py --date 2026-11-05
"""
from __future__ import annotations

import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import warnings
from datetime import datetime

import numpy as np

ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from kline import kline_store as K # noqa: E402

DATA = os.path.join(ROOT, "data")
OUT_JSON = os.path.join(DATA, "dragon_head.json")
META_CACHE = os.path.join(DATA, "dragon_meta.json")
SECTOR_CACHE = os.path.join(DATA, "dragon_sector_map.json")

INDEX_CODE = "sh000001"
WARMUP = 120          # 需要 120 根以上日线才参与打分
HORIZONS = (1, 3, 5, 10)

warnings.filterwarnings("ignore", category=RuntimeWarning)


# ════════════════════════════════════════════════════════════════
# 基础工具
# ════════════════════════════════════════════════════════════════

def limit_thr(code: str) -> float:
    """涨停阈值（%，留 0.3 余量）：主板 9.7 / 双创 19.5 / 北交所 29.5。"""
    c = code.lower()
    if c.startswith(("sz300", "sz301", "sh688", "sh689")):
        return 19.5
    if c.startswith("bj"):
        return 29.5
    return 9.7


def is_main_board(code: str) -> bool:
    """薄包装：口径单一事实源 = `util.stock_filter.is_main_board`（2026-12-13 统一）。

    旧实现是 `not code.startswith(('sz300','sz301','sh688','sh689','bj'))`，
    传裸六位码（300750/301xxx）时前缀匹配不到 → 创业板票被当主板放行。
    """
    from util.stock_filter import is_main_board as _f
    return _f(code)


def _roll_prior_max(M: np.ndarray, win: int) -> np.ndarray:
    """out[i, t] = max(M[i, t-win:t])（**不含当日**，避免用未来/自身）。"""
    n, nd = M.shape
    out = np.full((n, nd), np.nan, dtype=np.float32)
    if nd <= win:
        return out
    for i in range(n):
        a = M[i]
        sw = np.lib.stride_tricks.sliding_window_view(a, win)   # shape (nd-win+1, win)
        out[i, win:] = np.nanmax(sw[: nd - win], axis=1)
    return out


def _roll_prior_mean(M: np.ndarray, win: int) -> np.ndarray:
    n, nd = M.shape
    out = np.full((n, nd), np.nan, dtype=np.float32)
    if nd <= win:
        return out
    for i in range(n):
        a = M[i]
        sw = np.lib.stride_tricks.sliding_window_view(a, win)
        out[i, win:] = np.nanmean(sw[: nd - win], axis=1)
    return out


# ════════════════════════════════════════════════════════════════
# 板块归属 / 流通市值
# ════════════════════════════════════════════════════════════════

def load_sector_map(refresh: bool = False) -> dict:
    """code -> [板块名]，来源 ETF 成分两处，结果缓存到 data/dragon_sector_map.json。"""
    if not refresh and os.path.isfile(SECTOR_CACHE):
        try:
            with open(SECTOR_CACHE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    out: dict[str, list] = {}

    def _add(bare: str, sec: str):
        if not bare or not sec:
            return
        for pre in ("sh", "sz", "bj"):
            pass
        code = _full(bare)
        out.setdefault(code, [])
        if sec not in out[code]:
            out[code].append(sec)

    # ① hot_sector_pool.json：{stocks: {bare: {sectors:[ETF名]}}}
    p1 = os.path.join(DATA, "picks", "hot_sector_pool.json")
    if os.path.isfile(p1):
        try:
            d = json.load(open(p1, "r", encoding="utf-8"))
            for bare, v in (d.get("stocks") or {}).items():
                for s in (v.get("sectors") or []):
                    _add(bare, s)
        except Exception:
            pass
    # ② etf_holdings.json：{etf: {name, stocks:[{code,name}]}}
    p2 = os.path.join(DATA, "etf_holdings.json")
    if os.path.isfile(p2):
        try:
            d = json.load(open(p2, "r", encoding="utf-8"))
            for etf, v in (d.items() if isinstance(d, dict) else []):
                if not isinstance(v, dict):
                    continue
                sec = v.get("name") or (v.get("sector") or "")
                if isinstance(sec, str) and sec and not sec.endswith("ETF"):
                    sec = sec + "ETF"
                for st in (v.get("stocks") or []):
                    if isinstance(st, dict):
                        _add(str(st.get("code") or ""), sec or etf)
        except Exception:
            pass
    # ③ 东财 f100 行业（全 A 覆盖，主口径）：行业名放第 0 位，ETF 标签作为细分补充
    try:
        for code, m in refresh_meta().items():
            ind = (m.get("ind") or "").strip()
            if not ind:
                continue
            rest = [s for s in out.get(code, []) if s != ind]
            out[code] = [ind] + rest
    except Exception:
        pass
    try:
        with open(SECTOR_CACHE, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False)
    except Exception:
        pass
    return out


def _full(bare: str) -> str:
    s = str(bare).strip().lower()
    if len(s) > 6:
        return s
    if len(s) != 6 or not s.isdigit():
        return s
    if s[0] in "56":
        return "sh" + s
    if s[0] in "013":
        return "sz" + s
    return "bj" + s


EM_URL = "https://push2delay.eastmoney.com/api/qt/clist/get"
EM_FS = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"      # 沪深京 A 股全量
EM_FIELDS = "f12,f14,f100,f20,f21"                # 代码/名称/所属行业/总市值/流通市值
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
      "Referer": "https://quote.eastmoney.com/"}
PX = {"http": None, "https": None}


def _num(v) -> float:
    """东财字段可能是 '-' / '' / None（停牌/无值），统一转 float。"""
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def refresh_meta(force: bool = False) -> dict:
    """code -> {name, ind(东财所属行业), total_yi, float_yi}。全 A 约 5500 只，一天缓存。

    一次接口拿全市场「代码 + 名称 + 所属行业 + 市值」，行业覆盖 100%（比 ETF 成分 193 只强太多），
    是「板块配合」打分与「老龙头/中军」分层的口径来源。失败时回退到旧缓存，不抛异常。
    """
    today = datetime.now().strftime("%Y-%m-%d")
    if not force and os.path.isfile(META_CACHE):
        try:
            d = json.load(open(META_CACHE, "r", encoding="utf-8"))
            if d.get("date") == today and d.get("meta") and d.get("complete", True):
                return d["meta"]
        except Exception:
            pass
    # 断点续传：PARTIAL 缓存已有 N 只 → 从第 N//100+1 页继续（接口按 f12 排序，分页稳定）
    out, total, cached = {}, 0, {}
    try:
        cd = json.load(open(META_CACHE, "r", encoding="utf-8"))
        if cd.get("date") == today:
            cached = cd.get("meta") or {}
            total = int(cd.get("total") or 0)
    except Exception:
        cached = {}
    try:
        import requests
        out = dict(cached)
        page = len(cached) // 100 + 1 if cached else 1
        while page <= 60:
            p = {"pn": page, "pz": 100, "po": 1, "np": 1, "fltt": 2, "invt": 2,
                 "fid": "f12", "fs": EM_FS, "fields": EM_FIELDS}
            d = None
            for _try in range(3):
                try:
                    r = requests.get(EM_URL, params=p, headers=UA, timeout=10, proxies=PX)
                    d = (r.json() or {}).get("data") or {}
                    break
                except Exception:
                    continue        # 东财偶发连接超时 → 单页重试 3 次，不整体清零
            if not d:
                break
            total = int(d.get("total") or total or 0)
            diff = d.get("diff") or []
            if not diff:
                break
            for x in diff:
                code = _full(str(x.get("f12") or ""))
                if len(code) < 8:
                    continue
                out[code] = {
                    "name": x.get("f14") or "",
                    "ind": (x.get("f100") or "").strip(),
                    "total_yi": round(_num(x.get("f20")) / 1e8, 1),
                    "float_yi": round(_num(x.get("f21")) / 1e8, 1),
                }
            if len(diff) < 100 or (total and len(out) >= total):
                break
            page += 1
    except Exception:
        pass
    complete = bool(total and len(out) >= total * 0.95)
    if out:
        try:
            json.dump({"date": today, "total": total, "complete": complete, "meta": out},
                      open(META_CACHE, "w", encoding="utf-8"), ensure_ascii=False)
        except Exception:
            pass
        return out
    # 网络失败 → 回退旧缓存（不限日期）
    try:
        return json.load(open(META_CACHE, "r", encoding="utf-8")).get("meta") or {}
    except Exception:
        return {}


def load_mcap(refresh: bool = False) -> dict:
    """code -> 流通市值(亿)。来自东财全量快照（覆盖全 A），失败回退腾讯实时。"""
    meta = refresh_meta(force=refresh)
    out = {c: m["float_yi"] for c, m in meta.items() if m.get("float_yi")}
    if out:
        return out
    try:
        from sector import sector_quote as SQ 
    except Exception:
        return {}
    try:
        q = SQ.quotes([(c, "", 0) for c in K.load_store().keys()])
        return {k: float(v.get("float_yi") or v.get("mcap_yi"))
                for k, v in q.items() if (v.get("float_yi") or v.get("mcap_yi"))}
    except Exception:
        return {}


def load_names() -> dict:
    """code -> 名称（东财全量快照）。"""
    return {c: m.get("name") or "" for c, m in refresh_meta().items()}


# ════════════════════════════════════════════════════════════════
# 面板（矩阵化，回测/实盘共用）
# ════════════════════════════════════════════════════════════════

class Panel:
    """全池矩阵面板：行=代码，列=交易日。

    统一做数据卫生：close<=0（历史加法复权的负收盘）与 |涨跌|>21% 的坏点标 nan，
    避免 -300%/日 的假收益污染统计（口径同 `_phase_attr`）。
    """

    def __init__(self, start: str = "2018-01-01"):
        store = K.load_store()
        rows = []
        for code, v in store.items():
            if not isinstance(v, dict):
                continue
            sn = v.get("snaps") or []
            if len(sn) < WARMUP:
                continue
            rows.append((code, sn))
        rows.sort(key=lambda x: x[0])

        dates = sorted({x.get("date") for _, sn in rows for x in sn if x.get("date")})
        dpos = {d: i for i, d in enumerate(dates)}
        n, nd = len(rows), len(dates)

        C = np.full((n, nd), np.nan, dtype=np.float32)
        O = np.full((n, nd), np.nan, dtype=np.float32)
        H = np.full((n, nd), np.nan, dtype=np.float32)
        L = np.full((n, nd), np.nan, dtype=np.float32)
        V = np.full((n, nd), np.nan, dtype=np.float32)
        T = np.full((n, nd), np.nan, dtype=np.float32)   # 换手率（部分票有）
        self.codes = [c for c, _ in rows]
        for i, (_, sn) in enumerate(rows):
            for x in sn:
                d = x.get("date")
                t = dpos.get(d)
                if t is None:
                    continue
                C[i, t] = x.get("close") or np.nan
                O[i, t] = x.get("open") or np.nan
                H[i, t] = x.get("high") or np.nan
                L[i, t] = x.get("low") or np.nan
                V[i, t] = x.get("volume") or np.nan
                if x.get("turnover") is not None:
                    T[i, t] = x.get("turnover")

        # 涨跌幅（用 close 序列算，避免 changePct 缺失）
        CHG = np.full((n, nd), np.nan, dtype=np.float32)
        CHG[:, 1:] = (C[:, 1:] / C[:, :-1] - 1.0) * 100.0

        bad = (~np.isfinite(C)) | (C <= 0)
        oob = np.abs(CHG) > 21.0
        for M in (C, O, H, L, T):
            M[bad] = np.nan
        V[bad] = np.nan
        CHG[bad | oob] = np.nan

        self.dates = dates
        self.dpos = dpos
        self.C, self.O, self.H, self.L, self.V, self.T, self.CHG = C, O, H, L, V, T, CHG
        self.thr = np.array([limit_thr(c) for c in self.codes], dtype=np.float32)
        self.LU = CHG >= (self.thr[:, None] - 0.3)          # 涨停
        self.DN = CHG <= -(self.thr[:, None] - 0.3)         # 跌停
        self.STREAK = self._streak(self.LU)
        self.AMP = np.where(np.isfinite(H - L), (H - L) / np.where(C > 0, C, np.nan) * 100.0, np.nan)
        # A 相预计算（不含当日）
        self.H60 = _roll_prior_max(H, 60)
        self.V5 = _roll_prior_mean(V, 5)
        self.C3 = np.full((n, nd), np.nan, dtype=np.float32)   # 近3日涨幅%
        self.C3[:, 3:] = (C[:, 3:] / C[:, :-3] - 1.0) * 100.0
        self.C20 = np.full((n, nd), np.nan, dtype=np.float32)
        self.C20[:, 20:] = (C[:, 20:] / C[:, :-20] - 1.0) * 100.0
        self.start_idx = next((i for i, d in enumerate(dates) if d >= start), WARMUP)

    @staticmethod
    def _streak(lu: np.ndarray) -> np.ndarray:
        n, nd = lu.shape
        st = np.zeros((n, nd), dtype=np.int16)
        for t in range(1, nd):
            st[:, t] = np.where(lu[:, t], st[:, t - 1] + 1, 0)
        return st

    # 便捷取行
    def row(self, i: int) -> dict:
        return {
            "code": self.codes[i], "C": self.C[i], "O": self.O[i], "H": self.H[i],
            "L": self.L[i], "V": self.V[i], "T": self.T[i], "CHG": self.CHG[i],
            "LU": self.LU[i], "STREAK": self.STREAK[i], "AMP": self.AMP[i],
            "H60": self.H60[i], "V5": self.V5[i], "C3": self.C3[i], "C20": self.C20[i],
        }

    def index(self) -> dict:
        i = self.codes.index(INDEX_CODE) if INDEX_CODE in self.codes else None
        if i is None:
            return {"C3": np.zeros(len(self.dates)), "C5": np.zeros(len(self.dates)),
                    "CHG": np.zeros(len(self.dates))}
        r = self.row(i)
        c5 = np.full(len(self.dates), np.nan)
        c5[5:] = (self.C[i, 5:] / self.C[i, :-5] - 1.0) * 100.0
        return {"C3": np.nan_to_num(r["C3"]), "C5": np.nan_to_num(c5),
                "CHG": np.nan_to_num(r["CHG"])}


# ════════════════════════════════════════════════════════════════
# 第 1 步：情绪周期
# ════════════════════════════════════════════════════════════════

PHASES = ("冰点", "修复", "主升", "高潮", "分歧", "退潮")


def emotion_series(P: Panel) -> list:
    """逐日情绪读数 + 六阶段判定。

    绝对家数换成**池内比例**（池子 725 只 ≈ 全市场 5400 的 13%，比例可比）：
        涨停 < 0.55%（≈全市场 30 家）冰点；> 1.1%（≈60 家）主升；> 1.85%（≈100 家）高潮。
    """
    nd = len(P.dates)
    valid = np.isfinite(P.CHG)
    vcnt = valid.sum(axis=0).astype(np.float32)
    vcnt[vcnt == 0] = 1
    lu = P.LU.sum(axis=0).astype(np.float32) / vcnt * 100.0     # 涨停占比 %
    dn = P.DN.sum(axis=0).astype(np.float32) / vcnt * 100.0
    up = (P.CHG > 0).sum(axis=0).astype(np.float32) / vcnt * 100.0
    height = P.STREAK.max(axis=0).astype(np.int16)
    amt = np.nansum(P.V * P.C, axis=0)
    amt_ratio = np.ones(nd, dtype=np.float32)
    amt_ratio[1:] = np.where(amt[:-1] > 0, amt[1:] / amt[:-1], 1.0)
    # 昨涨停股今日表现（亏钱效应温度计）
    lu_prev = np.zeros(nd, dtype=np.float32)
    lu_prev[1:] = np.zeros(nd - 1, dtype=np.float32)
    for t in range(1, nd):
        prev = P.LU[:, t - 1]
        n_prev = int(prev.sum())
        if n_prev >= 3:
            lu_prev[t] = np.nanmean(np.where(prev, P.CHG[:, t], np.nan))

    out = []
    for t in range(nd):
        lr, hr = float(lu[t]), int(height[t])
        prev_perf = float(lu_prev[t])
        if lr >= 1.85 and prev_perf > 0.3:
            ph = "高潮"
        elif lr >= 1.10 and hr >= 4 and prev_perf > -0.8:
            ph = "主升"
        elif hr >= 4 and prev_perf < -1.0:
            ph = "分歧"
        elif lr < 0.45 and hr <= 2:
            ph = "退潮" if prev_perf < -1.5 else "冰点"
        elif prev_perf > 0 and lr >= 0.55:
            ph = "修复"
        else:
            ph = "分歧"
        out.append({
            "date": P.dates[t], "phase": ph, "lu_pct": round(lr, 2),
            "dn_pct": round(float(dn[t]), 2), "up_pct": round(float(up[t]), 1),
            "height": hr, "amt_ratio": round(float(amt_ratio[t]), 3),
            "prev_lu_perf": round(prev_perf, 2),
        })
    return out


def can_attack(emo: dict) -> tuple:
    """出手闸门（三档）。方案 §1 是「涨停>60家 且 跌停<5家 且 高度≥4」的一刀切，
    但 1901 个交易日里「主升」只占 2.3%（43 天）→ 一刀切等于一年只做几天。
    回测（§39.3-7）证明「粘合低吸 / 真龙头不追高」在非主升期仍有正期望，
    所以这里改成：周期决定**仓位档位**，不是决定开不开工。

    返回 (mode, reason)，mode ∈ ok(5~8成) / small(2~3成，只做低吸) / no(0~1成)。
    """
    hot = emo["lu_pct"] >= 1.10 and emo["height"] >= 4 and emo["dn_pct"] <= 0.9
    ph = emo["phase"]
    if hot and ph in ("主升", "修复"):
        return "ok", "可出手（%s期：涨停 %.2f%% / 高度 %d 板）" % (ph, emo["lu_pct"], emo["height"])
    if ph in ("冰点", "退潮"):
        return "no", "空仓观察（%s期：涨停 %.2f%% / 高度 %d 板，回测该阶段 T+5 仅 %+.2f%%）" % (
            ph, emo["lu_pct"], emo["height"], 0.53 if ph == "冰点" else 1.03)
    return "small", "小仓试错（%s期：只做均线粘合低吸 / 真龙头回踩，不追板；涨停 %.2f%% / 高度 %d 板）" % (
        ph, emo["lu_pct"], emo["height"])


# ════════════════════════════════════════════════════════════════
# 第 2 步：板块强度
# ════════════════════════════════════════════════════════════════

def sector_series(P: Panel, smap: dict) -> dict:
    """sector -> {成员索引, 逐日: up_ratio/med_chg/lu_cnt/height/ret3/ret5/amt_ratio}"""
    idx_by_sec: dict[str, list] = {}
    pos = {c: i for i, c in enumerate(P.codes)}
    for code, secs in smap.items():
        i = pos.get(code)
        if i is None:
            continue
        for s in secs:
            idx_by_sec.setdefault(s, []).append(i)
    out = {}
    for sec, idxs in idx_by_sec.items():
        if len(idxs) < 3:
            continue
        ii = np.array(sorted(set(idxs)))
        chg = P.CHG[ii]
        valid = np.isfinite(chg)
        cnt = valid.sum(axis=0).astype(np.float32)
        cnt[cnt == 0] = 1
        out[sec] = {
            "idx": ii,
            "n": int(len(ii)),
            "up_ratio": (chg > 0).sum(axis=0).astype(np.float32) / cnt,
            "med_chg": np.nan_to_num(np.nanmedian(chg, axis=0)),
            "lu_cnt": P.LU[ii].sum(axis=0).astype(np.float32),
            "height": P.STREAK[ii].max(axis=0).astype(np.int16),
            "ret3": np.nan_to_num(np.nanmean(P.C3[ii], axis=0)),
            "ret5": np.nan_to_num(np.nanmean(
                np.concatenate([np.full((len(ii), 5), np.nan),
                                (P.C[ii, 5:] / P.C[ii, :-5] - 1.0) * 100.0], axis=1), axis=0)),
            "amt_ratio": np.nan_to_num(np.nansum(P.V[ii] * P.C[ii], axis=0)),
        }
    return out


def main_lines(S: dict, idx: dict, t: int, top: int = 3) -> list:
    """主线三条硬标准：广度>80% + 近3日跑赢大盘 + 量价资金代理为正。"""
    cand = []
    for sec, s in S.items():
        if s["n"] < 3:
            continue
        up = float(s["up_ratio"][t])
        ret3 = float(s["ret3"][t])
        ex3 = ret3 - float(idx["C3"][t])
        lu = float(s["lu_cnt"][t])
        h = int(s["height"][t])
        # 广度(放宽到 0.7：池内样本少) + 持续(3日超额>0) + 资金代理(中位涨幅>0)
        score = 0
        if up >= 0.70:
            score += 1
        if ex3 > 0:
            score += 1
        if float(s["med_chg"][t]) > 0:
            score += 1
        if lu >= 3:
            score += 1
        if h >= 3:
            score += 1
        cand.append({"sector": sec, "n": s["n"], "up_ratio": round(up, 3),
                     "med_chg": round(float(s["med_chg"][t]), 2),
                     "ret3": round(ret3, 2), "ex3": round(ex3, 2),
                     "lu_cnt": int(lu), "height": h,
                     "main": score >= 4, "score": score})
    cand.sort(key=lambda x: (-x["score"], -x["ex3"]))
    return cand[:top]


# ════════════════════════════════════════════════════════════════
# 第 3 步：龙头打分
# ════════════════════════════════════════════════════════════════

def _sector_of(P: Panel, smap: dict, i: int) -> str:
    secs = smap.get(P.codes[i]) or []
    return secs[0] if secs else ""


def _pre_score_at(P: Panel, i: int, t: int) -> tuple:
    """预封板龙头打分（limit_streak3_pattern，2026-12-21）：返回 (score, reasons)。"""
    try:
        from leader import limit_streak3_pattern as _LSP
        snaps = []
        lo_k = max(0, t - 69)
        for k in range(lo_k, t + 1):
            c = float(P.C[i, k])
            if not np.isfinite(c) or c <= 0:
                continue
            o = float(P.O[i, k]); h = float(P.H[i, k]); l = float(P.L[i, k]); v = float(P.V[i, k])
            snaps.append({
                "date": P.dates[k],
                "open": o if np.isfinite(o) else c,
                "high": h if np.isfinite(h) else c,
                "low": l if np.isfinite(l) else c,
                "close": c,
                "volume": v if np.isfinite(v) else 0.0,
            })
        if len(snaps) < 30:
            return 0.0, []
        sc, why, _ = _LSP.score_now(snaps, code=P.codes[i], name="")
        return sc, why
    except Exception:
        return 0.0, []


def score_at(P: Panel, S: dict, idx: dict, smap: dict, mcap: dict, i: int, t: int,
             confirm: bool = True) -> dict | None:
    """给 (票 i, 交易日 t) 打分。confirm=False 时不看 T+1（实盘可知口径）。"""
    r = P.row(i)
    c, o, h, l, v = r["C"][t], r["O"][t], r["H"][t], r["L"][t], r["V"][t]
    if not (np.isfinite(c) and np.isfinite(o) and np.isfinite(h) and np.isfinite(l)):
        return None
    chg = float(r["CHG"][t]) if np.isfinite(r["CHG"][t]) else 0.0
    thr = float(P.thr[i])
    amp = float(r["AMP"][t]) if np.isfinite(r["AMP"][t]) else 0.0
    streak = int(r["STREAK"][t])
    v5 = float(r["V5"][t]) if np.isfinite(r["V5"][t]) else np.nan
    h60 = float(r["H60"][t]) if np.isfinite(r["H60"][t]) else np.nan

    # ── A 技术突破 3 分 ──
    tech, tnote = 0, []
    if np.isfinite(h60) and np.isfinite(v5) and v5 > 0:
        if c >= h60 and v >= 2.0 * v5:
            tech += 1
            tnote.append("放量破60日高")
        elif c >= h60:
            tnote.append("破60日高但量不足")
    body = (c - o) / (h - l) if h > l else 0.0
    upper = (h - c) / (h - l) if h > l else 1.0
    if body >= 0.70 and upper <= 0.15:
        tech += 1
        tnote.append("实体强/上影短")
    if confirm and t + 1 < len(P.dates):
        nxt_c = r["C"][t + 1]
        if np.isfinite(nxt_c) and nxt_c >= l:
            tech += 1
            tnote.append("次日不跌回")

    # ── 一票否决：连续一字板无换手 ──
    veto = bool(streak >= 2 and amp <= 1.5)

    # ── B 情绪领先 4 分 ──
    emo, enote = 0, []
    sec = _sector_of(P, smap, i)
    ss = S.get(sec)
    rank_in_sec = None
    if ss is not None:
        members = ss["idx"]
        row_chg = P.CHG[members, t]
        order = np.argsort(-np.nan_to_num(row_chg, nan=-1e9))
        # 本票在板块内的当日涨幅排名（1 = 最强）
        try:
            loc = list(members).index(i)
            rank_in_sec = int(np.where(order == loc)[0][0]) + 1
        except ValueError:
            rank_in_sec = None
        if rank_in_sec == 1:
            emo += 1
            enote.append("板块内第一")
        follow = int(np.nansum(row_chg >= 5.0))
        if follow >= 3 and (rank_in_sec or 99) <= 2:
            emo += 1
            enote.append("带%d只跟涨" % follow)
        s3, c3 = float(ss["ret3"][t]), float(r["C3"][t]) if np.isfinite(r["C3"][t]) else 0.0
        if s3 < 0 and c3 > s3:
            emo += 1
            enote.append("分歧日抗跌")
        if np.isfinite(v5) and v5 > 0 and v >= 1.0 * v5 and amp > 2.0:
            emo += 1
            enote.append("量能充分")
    else:
        emo = 0
        enote.append("无板块归属")

    # ── C 板块配合 3 分 ──
    bsc, bnote = 0, []
    if ss is not None:
        up = float(ss["up_ratio"][t])
        ex3 = float(ss["ret3"][t]) - float(idx["C3"][t])
        if up >= 0.70 and ex3 > 0 and float(ss["med_chg"][t]) > 0:
            bsc += 1
            bnote.append("主线")
        if float(ss["lu_cnt"][t]) >= 3 and int(ss["height"][t]) >= 3:
            bsc += 1
            bnote.append("梯队完整")
        if (rank_in_sec or 99) <= 3:
            bsc += 1
            bnote.append("领涨方向一致")

    # ── 真龙头修正（用户口径）──
    flags, adjust = [], 0
    mc = mcap.get(P.codes[i])
    c20 = float(r["C20"][t]) if np.isfinite(r["C20"][t]) else 0.0
    if mc and mc >= 1200 and ss is not None:
        med20 = float(np.nanmedian(P.C20[ss["idx"], t])) if len(ss["idx"]) else 0.0
        if c20 < med20:
            adjust -= 1
            flags.append("老龙头滞涨(市值%.0f亿/20日%.1f%%<板块%.1f%%)" % (mc, c20, med20))
    if np.isfinite(v5) and v5 > 0 and v < 0.8 * v5:
        adjust -= 1
        flags.append("缩量(量比%.2f)" % (v / v5))
    month = int(P.dates[t][5:7]) if len(P.dates[t]) >= 7 else 0
    in_report_season = month in (4, 8, 10)
    if in_report_season:
        flags.append("业绩披露期(只做超短)")

    # 2026-12-21：预封板龙头特征（首次涨停前5~10日：ret5/ret10/ma_bull/big_yang5/lu_prev60等）
    pre_score, pre_why = _pre_score_at(P, i, t)
    pre_bonus = 1 if pre_score >= 85 else 0
    if pre_score >= 75:
        flags.append("预封板特征强(%.0f)" % pre_score)
    total = tech + emo + bsc
    adj = total + adjust + pre_bonus
    true_dragon = bool(
        adj >= 7 and emo >= 3 and not veto and amp >= 2.0
        and (np.isfinite(v5) and v5 > 0 and v >= 1.2 * v5)
        and not any(f.startswith("老龙头滞涨") for f in flags)
        and not in_report_season
    )
    return {
        "code": P.codes[i], "date": P.dates[t], "sector": sec,
        "chg": round(chg, 2), "streak": streak, "amp": round(amp, 2),
        "tech": tech, "emo": emo, "sector_pts": bsc, "adjust": adjust,
        "total": total, "adj": adj, "veto": veto,
        "pre_score": pre_score, "pre_why": pre_why, "pre_bonus": pre_bonus,
        "true_dragon": true_dragon, "rank_in_sector": rank_in_sec,
        "mcap_yi": mc, "c20": round(c20, 1),
        "notes": " / ".join(tnote + enote + bnote + flags),
        "flags": flags,
        "kind": ("真龙头" if true_dragon else
                 "空间龙(高度板)" if streak >= 3 else
                 "跟风" if total <= 5 else "备选"),
    }


# ════════════════════════════════════════════════════════════════
# 第 4 步：坏节点（离场）
# ════════════════════════════════════════════════════════════════

def bad_node(P: Panel, S: dict, smap: dict, i: int, t: int) -> dict:
    """三条离场信号：压力位受阻 / 跟风身份降级 / 量能不足。命中 1 减半仓、2 减到≤5%、3 清仓。"""
    r = P.row(i)
    c, h, l, v = r["C"][t], r["H"][t], r["L"][t], r["V"][t]
    v5 = float(r["V5"][t]) if np.isfinite(r["V5"][t]) else np.nan
    h60 = float(r["H60"][t]) if np.isfinite(r["H60"][t]) else np.nan
    hits, why = 0, []
    chg = float(r["CHG"][t]) if np.isfinite(r["CHG"][t]) else 0.0
    # ① 压力位受阻：近前高 + 放量但不涨 / 长上影
    if np.isfinite(h60) and np.isfinite(v5) and v5 > 0:
        near_high = c >= h60 * 0.99
        big_vol = v >= 1.5 * v5
        upper = (h - c) / (h - l) if h > l else 0.0
        if near_high and big_vol and (chg <= 1.0 or upper >= 0.5):
            hits += 1
            why.append("压力位受阻/放量滞涨")
    # ② 跟风身份降级：板块还在涨，它跑输板块
    sec = _sector_of(P, smap, i)
    ss = S.get(sec)
    if ss is not None:
        s_med = float(ss["med_chg"][t])
        if s_med > 1.0 and chg < s_med - 3.0:
            hits += 1
            why.append("跟风降级(板块%.1f%% 它%.1f%%)" % (s_med, chg))
    # ③ 量能不足：价涨量缩 / 破 MA5
    if np.isfinite(v5) and v5 > 0 and chg > 0 and v < 0.7 * v5:
        hits += 1
        why.append("量价背离")
    elif t >= 5:
        ma5 = float(np.nanmean(r["C"][t - 4: t + 1]))
        if np.isfinite(ma5) and c < ma5:
            hits += 1
            why.append("破MA5")
    action = {0: "持有", 1: "减半仓", 2: "减到≤5%", 3: "清仓"}.get(hits, "清仓")
    return {"hits": hits, "action": action, "why": why}


# ════════════════════════════════════════════════════════════════
# 短线应用：连板梯队 + 均线粘合
# ════════════════════════════════════════════════════════════════

def ma_glue(P: Panel, i: int, t: int) -> float:
    """均线粘合度（%）：MA5/10/20/60 的极差 / 均值，越小越粘合。"""
    if t < 60:
        return np.nan
    c = P.C[i]
    mas = []
    for w in (5, 10, 20, 60):
        v = np.nanmean(c[t - w + 1: t + 1])
        if np.isfinite(v):
            mas.append(float(v))
    if len(mas) < 4:
        return np.nan
    m = np.mean(mas)
    return float((max(mas) - min(mas)) / m * 100.0) if m > 0 else np.nan


def short_plan(P: Panel, S: dict, smap: dict, mcap: dict, idx: dict, t: int,
               max_n: int = 8) -> list:
    """短线候选：龙头分 ≥6 且（连板 1~3 板）或（粘合 + 板块主线）；给出次日计划。

    用户口径：纯均线粘合很难选到，必须结合 一字板/两板/三板。
    所以「板数」是主排序，「粘合」只做辅助加分，不单独入选。
    """
    out = []
    phase = PHASE_OF.get(id(P), None)
    for i in range(len(P.codes)):
        chg = P.CHG[i, t]
        if not np.isfinite(chg) or chg < 5.0:
            continue
        sc = score_at(P, S, idx, smap, mcap, i, t, confirm=False)
        if sc is None or sc["veto"]:
            continue
        glue = ma_glue(P, i, t)
        # ── 优先级：按 2019-2026 全样本回测（69,829 事件）的实测强弱排 ──
        #   均线粘合≤4%：T+5 +2.03%/胜51.3%/盈亏比1.69/期内最低-5.04%  ← 最强可执行买点
        #   真龙头：T+5 +1.28%/胜49.3%  ← 强于跟风(+1.06%)
        #   连板2板：T+5 -0.31%/胜41.6%、3板+ 期内最低 -11.1%  ← 追高扣分
        prio = float(sc["adj"])
        prio += float(sc.get("pre_score") or 0.0) / 50.0   # 0~2 分：预封板特征强优先
        if np.isfinite(glue) and glue <= 4.0:
            prio += 2.0
        if sc["true_dragon"]:
            prio += 1.5
        if sc["streak"] >= 2:
            prio -= 1.5          # 回测：2板追进去期望为负，3板回撤-11%
        if sc["adj"] < 5 and sc["streak"] < 2 and not (np.isfinite(glue) and glue <= 4.0):
            continue
        c, l = float(P.C[i, t]), float(P.L[i, t])
        plan = "低吸(不打高开)" if (np.isfinite(glue) and glue <= 4.0) else (
            "轻仓打板(只看主升期)" if sc["streak"] >= 1 else "低吸")
        out.append({
            **{k: sc[k] for k in ("code", "sector", "chg", "streak", "amp", "total",
                                  "adj", "true_dragon", "kind", "notes", "mcap_yi",
                                  "pre_score", "pre_bonus")},
            "glue": None if not np.isfinite(glue) else round(glue, 2),
            "prio": round(prio, 2),
            "plan": plan,
            "low_buy": round(c * 0.97, 2),
            "stop": round(min(l, c * 0.95), 2),
        })
    out.sort(key=lambda x: (-x["prio"], -x["adj"]))
    return out[:max_n]


PHASE_OF: dict = {}      # id(Panel) -> 当日情绪阶段（pick/short_plan 共享，避免重复算）

POS_BY_PHASE = {
    "冰点": "0~1 成（只观察，等修复）",
    "退潮": "0 成（空仓，不参与反抽）",
    "修复": "2~3 成（小仓试错，只做粘合低吸）",
    "主升": "5~8 成（主战场，回测 T+5 +5.9%/胜 59%）",
    "高潮": "只减不加（回测 T+5 仅 +0.85%，别在这里加仓）",
    "分歧": "2~3 成（只留核心，跟风先走）",
}


# ════════════════════════════════════════════════════════════════
# 今日龙头名单（实盘入口）
# ════════════════════════════════════════════════════════════════

def pick(date: str = None, top_sec: int = 3, top_leader: int = 5,
         with_quote: bool = True) -> dict:
    P = Panel()
    smap = load_sector_map()
    mcap = load_mcap() if with_quote else {}
    S = sector_series(P, smap)
    idx = P.index()
    emos = emotion_series(P)
    t = (P.dpos.get(date) if date else None)
    if t is None or t < WARMUP:
        t = len(P.dates) - 1
    d = P.dates[t]
    stance, why = can_attack(emos[t])
    atk = (stance == "ok")
    mains = main_lines(S, idx, t, top=top_sec)
    PHASE_OF[id(P)] = emos[t]["phase"]

    leaders = []
    for i in range(len(P.codes)):
        chg = P.CHG[i, t]
        if not np.isfinite(chg) or chg < 5.0:
            continue
        sc = score_at(P, S, idx, smap, mcap, i, t, confirm=False)
        if sc is None:
            continue
        bad = bad_node(P, S, smap, i, t)
        sc["bad"] = bad
        glue = ma_glue(P, i, t)
        sc["glue"] = None if not np.isfinite(glue) else round(glue, 2)
        leaders.append(sc)
    # 板块内排序：真龙头 → 分数 → 连板（用户要求：龙头放所在板块第一位）
    leaders.sort(key=lambda x: (x["sector"], not x["true_dragon"], -x["adj"], -x["streak"]))
    by_sec: dict[str, list] = {}
    for x in leaders:
        by_sec.setdefault(x["sector"] or "（无板块）", []).append(x)
    for sec in by_sec:
        by_sec[sec] = by_sec[sec][:top_leader]
    # 只保留「主线板块」的榜（其余板块当日没有战场意义，列出来只是噪音）
    main_names = [m["sector"] for m in mains if m["main"]] or [m["sector"] for m in mains]
    by_sec = {k: v for k, v in by_sec.items() if k in main_names}

    # 2026-12-21：预封板观察池（尚未涨停/涨幅温和，但预封板特征强 → 可能成为下一只多板龙头）
    pre_watch = []
    for i in range(len(P.codes)):
        chg_i = P.CHG[i, t]
        if not np.isfinite(chg_i) or chg_i < -3.0 or chg_i > 9.0:
            continue
        ps, pwhy = _pre_score_at(P, i, t)
        if ps >= 80:
            pre_watch.append({"code": P.codes[i], "chg": round(float(chg_i), 2),
                              "pre_score": ps, "pre_why": pwhy})
    pre_watch.sort(key=lambda x: -x["pre_score"])
    pre_watch = pre_watch[:10]

    short = short_plan(P, S, smap, mcap, idx, t, max_n=8)
    names = load_names() if with_quote else {}
    for x in leaders:
        x["name"] = names.get(x["code"], "")
    for x in short:
        x["name"] = names.get(x["code"], "")

    res = {
        "asof": d, "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "emotion": emos[t], "stance": stance, "can_attack": atk, "attack_reason": why,
        "pos_advice": POS_BY_PHASE.get(emos[t]["phase"], ""),
        "main_sectors": mains,
        "leaders_by_sector": by_sec,
        "short_picks": short,
        "prelimit_watch": pre_watch,
        "universe": len(P.codes),
        "sector_coverage": sum(1 for c in P.codes if smap.get(c)),
    }
    return res


def render(res: dict) -> str:
    L = []
    e = res["emotion"]
    L.append("🐉 龙头节点选股 %s" % res["asof"])
    L.append("① 情绪周期：%s ｜ 涨停 %.2f%% / 跌停 %.2f%% / 高度 %d板 / 昨涨停表现 %.2f%% / 量能 %.2f"
             % (e["phase"], e["lu_pct"], e["dn_pct"], e["height"], e["prev_lu_perf"], e["amt_ratio"]))
    icon = {"ok": "✅", "small": "⚠", "no": "⛔"}.get(res.get("stance"), "·")
    L.append("   出手闸门：%s ｜ %s" % (icon, res["attack_reason"]))
    L.append("   仓位建议：%s" % res.get("pos_advice", ""))
    L.append("② 主线板块：")
    for s in res["main_sectors"]:
        L.append("   %s %s ｜ 上涨占比 %.0f%% ｜ 3日超额 %+.2f%% ｜ 涨停 %d ｜ 高度 %d ｜ 综合 %d"
                 % ("★" if s["main"] else "·", s["sector"], s["up_ratio"] * 100,
                    s["ex3"], s["lu_cnt"], s["height"], s["score"]))
    L.append("③ 龙头榜（真龙头排第一）：")
    for sec, lst in res["leaders_by_sector"].items():
        if not lst:
            continue
        L.append("   【%s】" % sec)
        for k, x in enumerate(lst):
            mark = "🐉真龙头" if x["true_dragon"] else x["kind"]
            nm = x["name"] or x["code"]
            g = x.get("glue")
            L.append("     %d. %s %s %s ｜ 分 %d(技%d/情%d/板%d) ｜ 粘合%s ｜ %+0.2f%% ｜ %d板 ｜ 离场:%s"
                     % (k + 1, nm, x["code"][-6:], mark, x["adj"], x["tech"], x["emo"],
                        x["sector_pts"], "-" if g is None else "%.1f%%" % g, x["chg"],
                        x["streak"], x["bad"]["action"]))
    L.append("④ 短线候选（回测排序：粘合低吸 > 真龙头 > 打板追高）：")
    if not res["short_picks"]:
        L.append("   （今日无符合条件标的）")
    for k, x in enumerate(res["short_picks"]):
        L.append("   %d. %s %s ｜ 优先级 %.1f ｜ %d板 ｜ 粘合 %s ｜ 低吸 %.2f ｜ 止损 %.2f ｜ %s"
                 % (k + 1, x["name"] or x["code"], x["code"][-6:], x["prio"], x["streak"],
                    "-" if x["glue"] is None else "%.1f%%" % x["glue"],
                    x["low_buy"], x["stop"], x["plan"]))
    pw = res.get("prelimit_watch") or []
    if pw:
        L.append("⑤ 预封板观察池（首次涨停前5~10日特征强，尚未涨停/涨幅温和）：")
        for k, x in enumerate(pw[:10]):
            L.append("   %d. %s %s ｜ 预封板分 %d ｜ 今日%+.2f%% ｜ %s"
                     % (k + 1, x["code"], "", x["pre_score"], x["chg"],
                        "/".join((x.get("pre_why") or [])[:4])))
    L.append("（回测 2019-2026 / 69829 事件：情绪主升 T+5 +5.87% 胜58.6% ｜ 粘合≤4% +2.03% 胜51.3% ｜ "
             "真龙头 +1.28% ｜ 打分≥8 追高 +0.28% 胜45% ｜ 连板2板 -0.31%）")
    L.append("（宇宙 %d 只，其中有板块归属 %d 只）" % (res["universe"], res["sector_coverage"]))
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--save", action="store_true", default=True)
    ap.add_argument("--no-quote", action="store_true")
    ap.add_argument("--push", action="store_true", help="推送到微信/APK 中继")
    a = ap.parse_args()
    res = pick(a.date, with_quote=not a.no_quote)
    try:
        with open(OUT_JSON, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, default=str)
    except Exception:
        pass
    if a.json:
        print(json.dumps(res, ensure_ascii=False, default=str))
    else:
        print(render(res))
    if a.push:
        ok = push(render(res))
        print("推送:", "成功" if ok else "失败")


def push(text: str, title: str = "🐉龙头节点选股") -> bool:
    """推送到微信 + APK 中继（复用项目统一 push_channel）。"""
    try:
        from push import push_channel 
        cfg = push_channel.load_notify_cfg()
        return bool(push_channel.push(title, text, cfg))
    except Exception as e:
        print("推送失败:", e)
        return False


if __name__ == "__main__":
    main()
