# -*- coding: utf-8 -*-
"""多 Agent 深度复盘（quant-agent-deep-postmortem-framework v3 的 MVP 落地）。

严格遵循文档核心准则：
  · LLM 只做语义判断（假设生成 / 归因 / 质量评估），所有数值与状态判定由确定性代码完成；
  · 单变量、可证伪、可回滚：进化提案只输出「参数 + 旧值 + 新值 + 证伪条件」，不改代码；
  · 反事实对照由代码算（剔除某类样本后的收益），不信 LLM 口算。

对应文档分层的落地：
  1. 基座快照 ：台账 picks + kline_store 前向 1/3/5/10 日收益 + 超额（vs 上证 sh000001）
  2. 状态标签 ：确定性 regime（20 日趋势 / 波动率分位 / 成交额偏离），逐 asof 滚动，无未来函数
  3. 预归因   ：周期 x 状态 x regime x 距60高 分桶统计（胜率 / 均值 / 盈亏比）
  4. 反事实   ：regime 过滤 / 紧止损 / 只做最强周期 三条对照，全部用代码重算
  5. 多 Agent ：择时 / 选股 / 风控 / 反事实 四个归因官 -> AQA 置信度 -> SCL 链路自检 -> 进化提案
  6. 证据账本 ：data/_postmortem/ledger.jsonl
  7. 报告     ：docs/refer_docs/postmortem_YYYYMMDD.md

用法：
  python smalltools/_postmortem_agents.py --days 90
  python smalltools/_postmortem_agents.py --days 90 --llm auto
  python smalltools/_postmortem_agents.py --days 90 --llm auto --roles 择时,选股,风控,反事实,AQA,SCL,进化
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import urllib.request
from datetime import datetime

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SMALL = os.path.join(BASE, "smalltools")
if SMALL not in sys.path:
    sys.path.insert(0, SMALL)

LEDGER = os.path.join(BASE, "data", "selection_records", "engine_live", "_pick_ledger.jsonl")
APK_ORDERS = os.path.join(BASE, "data", "apk_picks", "orders.jsonl")
OUT_DIR = os.path.join(BASE, "data", "_postmortem")
DOC_DIR = os.path.join(BASE, "docs", "refer_docs")
BENCH = "sh000001"
PCT = chr(37)

# 进化层白名单：只允许动这些参数（对应文档「基座锁定、Agent 不可改风控/股票池」）
PARAM_WHITELIST = [
    "minScore", "wLaunch", "wPrior", "regimeGate", "stopLossPct", "maxHold",
    "entryTimingGate", "chasePos", "tQtyRatio",
]


# ═══════════════════════ 基座工具 ═══════════════════════

def _ensure_dir(p):
    if not os.path.isdir(p):
        os.makedirs(p)


def pct(x):
    return f"{x:.1f}{PCT}"


def now_tag():
    return datetime.now().strftime("%Y%m%d")


def load_store():
    import _kline_store
    return _kline_store.load_store() or {}


def snaps_of(store, code):
    d = store.get(code) or store.get(code.lower())
    if not d:
        return []
    return d.get("snaps") or d.get("bars") or []


def date_list(snaps):
    return [str(s.get("date") or "")[:10] for s in snaps]


def idx_on_or_after(snaps, asof):
    """asof 当天或之后的第一根下标（数据缺口时向前找）。"""
    ds = date_list(snaps)
    for i, d in enumerate(ds):
        if d >= asof:
            return i
    return -1


def fwd_ret(snaps, asof, n):
    """asof 之后第 n 根收盘相对 asof 当天收盘的收益（百分比）。数据不足返回 None。"""
    if not snaps:
        return None
    i = idx_on_or_after(snaps, asof)
    if i < 0:
        return None
    base = float(snaps[i].get("close") or 0.0)
    if base <= 0:
        return None
    j = i + n
    if j >= len(snaps):
        return None
    v = float(snaps[j].get("close") or 0.0)
    if v <= 0:
        return None
    return (v / base - 1.0) * 100.0


def stop_ret(snaps, asof, n=5, sl=-5.0):
    """带硬止损的前向收益：持有 n 根，期间最低价触发 sl 即以 sl 计（跳空按开盘价，更保守）。"""
    if not snaps:
        return None
    i = idx_on_or_after(snaps, asof)
    if i < 0:
        return None
    base = float(snaps[i].get("close") or 0.0)
    if base <= 0:
        return None
    last = min(i + n, len(snaps) - 1)
    for j in range(i + 1, last + 1):
        lo = float(snaps[j].get("low") or 0.0)
        op = float(snaps[j].get("open") or 0.0)
        if lo > 0 and lo <= base * (1.0 + sl / 100.0):
            fill = op if (op > 0 and op < base * (1.0 + sl / 100.0)) else base * (1.0 + sl / 100.0)
            return (fill / base - 1.0) * 100.0
    v = float(snaps[last].get("close") or 0.0)
    if v <= 0:
        return None
    return (v / base - 1.0) * 100.0


def mean(xs):
    xs = [x for x in xs if x is not None]
    return statistics.fmean(xs) if xs else 0.0


def winrate(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return 0.0
    return len([x for x in xs if x > 0]) * 100.0 / len(xs)


def pnl_ratio(xs):
    xs = [x for x in xs if x is not None]
    ups = [x for x in xs if x > 0]
    dns = [x for x in xs if x <= 0]
    if not ups or not dns:
        return 0.0
    return statistics.fmean(ups) / abs(statistics.fmean(dns))


# ═══════════════════════ 1. 快照 ═══════════════════════

PERIOD_MAP = {
    "ShortTermQuant": "短线", "MidTermQuant": "中线", "LongTermQuant": "长线",
    "UltraShortQuant": "超短",
}


def _load_engine_ledger(rows):
    if not os.path.exists(LEDGER):
        return
    with open(LEDGER, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            asof = str(rec.get("asof") or "")[:10]
            if not asof:
                continue
            state = rec.get("state") or ""
            for pk in (rec.get("picks") or []):
                code = str(pk.get("secid") or "").lower()
                if not code:
                    continue
                rows.append({
                    "asof": asof, "code": code,
                    "name": pk.get("name") or "",
                    "period": pk.get("period") or "",
                    "src": "pc_ledger",
                    "state": state,
                })


def _load_apk_orders(rows):
    """APK 选股台账（data/apk_picks/orders.jsonl，_apk_picks.py 归档）—— 与 PC 台账合并扩样本。"""
    if not os.path.exists(APK_ORDERS):
        return
    with open(APK_ORDERS, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            asof = str(rec.get("trade_date") or "")[:10]
            code = str(rec.get("stock_code") or "").lower()
            if not asof or not code:
                continue
            raw_period = str(rec.get("order_type") or "")
            rows.append({
                "asof": asof, "code": code,
                "name": rec.get("stock_name") or "",
                "period": PERIOD_MAP.get(raw_period, raw_period),
                "src": "apk_orders",
                "state": "",
                "score_at_buy": rec.get("score_at_buy"),
            })


def load_picks(days):
    rows = []
    _load_engine_ledger(rows)
    _load_apk_orders(rows)
    if not rows:
        return rows
    dates = sorted({r["asof"] for r in rows})
    keep = set(dates[-days:]) if days and days > 0 else set(dates)
    return [r for r in rows if r["asof"] in keep]


# ═══════════════════════ 2. 状态标签（确定性） ═══════════════════════

def regime_series(store, win=250):
    """逐交易日滚动生成大盘 regime：趋势(20日) / 波动(20日年化波动率的历史分位) / 流动性(成交额偏离)。

    全部只用截至当日的数据（expanding / rolling 窗口），无未来函数。
    """
    snaps = snaps_of(store, BENCH)
    ds = date_list(snaps)
    closes = [float(s.get("close") or 0.0) for s in snaps]
    vols = [float(s.get("volume") or 0.0) for s in snaps]
    out = {}
    for i in range(len(snaps)):
        if i < 21:
            continue
        c0 = closes[i - 20]
        if c0 <= 0 or closes[i] <= 0:
            continue
        trend20 = (closes[i] / c0 - 1.0) * 100.0
        rets = []
        for j in range(i - 19, i + 1):
            if closes[j - 1] > 0 and closes[j] > 0:
                rets.append(closes[j] / closes[j - 1] - 1.0)
        vol20 = (statistics.pstdev(rets) if len(rets) > 1 else 0.0) * (252 ** 0.5) * 100.0
        # 波动率分位：滚动窗口内的历史分位（近 win 根）
        lo = max(21, i - win)
        hist = []
        for k in range(lo, i + 1):
            if closes[k - 20] <= 0 or closes[k] <= 0:
                continue
            rr = []
            for j in range(k - 19, k + 1):
                if closes[j - 1] > 0 and closes[j] > 0:
                    rr.append(closes[j] / closes[j - 1] - 1.0)
            hist.append((statistics.pstdev(rr) if len(rr) > 1 else 0.0) * (252 ** 0.5) * 100.0)
        vpct = (len([h for h in hist if h <= vol20]) * 100.0 / len(hist)) if hist else 50.0
        base_vol = mean(vols[max(0, i - 19):i + 1])
        liq = (vols[i] / base_vol) if base_vol > 0 else 1.0

        trend = "上行" if trend20 > 5 else ("下行" if trend20 < -5 else "震荡")
        vol_state = "高波" if vpct >= 80 else "低波"
        liq_state = "放量" if liq >= 1.3 else ("缩量" if liq <= 0.7 else "正常")
        out[ds[i]] = {
            "trend": trend, "trend20": round(trend20, 2),
            "vol": vol_state, "volpct": round(vpct, 1),
            "liq": liq_state, "liq_ratio": round(liq, 2),
        }
    return out, ds


def nearest_regime(regime_map, dates, asof):
    """取 asof 当天或之前最近一个交易日的 regime。"""
    cand = [d for d in dates if d <= asof]
    if not cand:
        return {"trend": "未知", "vol": "未知", "liq": "未知", "volpct": 50.0, "liq_ratio": 1.0}
    return regime_map.get(cand[-1], {"trend": "未知", "vol": "未知", "liq": "未知",
                                     "volpct": 50.0, "liq_ratio": 1.0})


# ═══════════════════════ 3. 快照 + 预归因 ═══════════════════════

def build_snapshots(rows, store, regime_map, reg_dates):
    bench = snaps_of(store, BENCH)
    out = []
    for r in rows:
        sn = snaps_of(store, r["code"])
        if not sn:
            continue
        f1 = fwd_ret(sn, r["asof"], 1)
        f3 = fwd_ret(sn, r["asof"], 3)
        f5 = fwd_ret(sn, r["asof"], 5)
        f10 = fwd_ret(sn, r["asof"], 10)
        if f5 is None:
            continue
        b5 = fwd_ret(bench, r["asof"], 5)
        rg = nearest_regime(regime_map, reg_dates, r["asof"])
        # 距 60 日高（asof 当时，不含未来）
        i = idx_on_or_after(sn, r["asof"])
        dist60 = None
        if i >= 60:
            hi = max(float(x.get("close") or 0.0) for x in sn[i - 59:i + 1])
            c = float(sn[i].get("close") or 0.0)
            if hi > 0 and c > 0:
                dist60 = (c / hi - 1.0) * 100.0
        out.append({
            **r,
            "fwd1": f1, "fwd3": f3, "fwd5": f5, "fwd10": f10,
            "excess5": (f5 - b5) if b5 is not None else None,
            "stop5": stop_ret(sn, r["asof"], 5, -5.0),
            "dist60": dist60,
            "regime": rg,
        })
    return out


def bucket_table(snaps, group_keys):
    groups = {}
    for s in snaps:
        key = tuple(s.get(k) if k != "regime_trend" and k != "regime_vol"
                    else s["regime"].get(k.split("_")[1]) for k in group_keys)
        groups.setdefault(key, []).append(s["fwd5"])
    rows = []
    for key, vals in groups.items():
        if len(vals) < 3:
            continue
        rows.append({
            "key": list(key), "n": len(vals),
            "mean5": round(mean(vals), 3), "win5": round(winrate(vals), 1),
            "pnl_ratio": round(pnl_ratio(vals), 2),
        })
    rows.sort(key=lambda x: (-x["n"]))
    return rows


# ═══════════════════════ 4. 反事实对照（确定性） ═══════════════════════

def counterfactuals(snaps):
    out = {}
    base = [s["fwd5"] for s in snaps]
    out["baseline"] = {"n": len(base), "mean5": round(mean(base), 3), "win5": round(winrate(base), 1)}

    # A. 不在一「下行 + 高波」开仓
    keep = [s["fwd5"] for s in snaps
            if not (s["regime"].get("trend") == "下行" and s["regime"].get("vol") == "高波")]
    out["skip_bear_storm"] = {"n": len(keep), "mean5": round(mean(keep), 3), "win5": round(winrate(keep), 1)}

    # B. 只做 regime 均值为正的周期（用分桶自身决定，属样本内，仅作方向参考）
    per = {}
    for s in snaps:
        per.setdefault(s["period"], []).append(s["fwd5"])
    best = None
    for k, v in per.items():
        m = mean(v)
        if best is None or m > best[1]:
            best = (k, m)
    if best:
        keep2 = [s["fwd5"] for s in snaps if s["period"] == best[0]]
        out["only_best_period"] = {"period": best[0], "n": len(keep2),
                                   "mean5": round(mean(keep2), 3), "win5": round(winrate(keep2), 1)}

    # C. 紧止损 -5%（用日线 low 路径）
    stops = [s["stop5"] for s in snaps if s.get("stop5") is not None]
    out["stop_loss_5"] = {"n": len(stops), "mean5": round(mean(stops), 3), "win5": round(winrate(stops), 1)}

    # D. 只买距60日高 -20%~0（不追高、不接深跌）
    keep3 = [s["fwd5"] for s in snaps
             if s.get("dist60") is not None and -20.0 <= s["dist60"] <= 0.0]
    out["dist60_-20_0"] = {"n": len(keep3), "mean5": round(mean(keep3), 3), "win5": round(winrate(keep3), 1)}
    return out


# ═══════════════════════ 5. 多 Agent ═══════════════════════

ROLE_SYSTEM = {
    "择时": "你是A股择时复盘官。只基于给定统计做判断，不编造数字；输出必须可证伪。",
    "选股": "你是A股选股复盘官。关注选股特征（周期/距高/评分段）在什么状态下失效，只基于给定统计。",
    "风控": "你是A股风控复盘官。关注亏损集中度、止损/止盈纪律、单笔最差与胜率盈亏比，只基于给定统计。",
    "反事实": "你是反事实检验官。评估每个反事实对照是否成立（样本量是否够、是否样本内过拟合），只基于给定统计。",
}


def _llm(system, user, timeout=90):
    """走项目统一 ai_config（OpenAI 兼容 /chat/completions）。失败返回 None。"""
    try:
        sys.path.insert(0, os.path.join(BASE, "AutoQuant"))
        from autoquant import ai_config  # type: ignore
        prov = ai_config.resolve_provider()
        if not prov:
            print("[llm] 未解析到 provider（AutoQuant/autoquant/ai_config.py 里配 key）")
            return None
        base = (prov.get("base_url") or "").rstrip("/")
        key = prov.get("api_key") or ""
        # ai_config.get_provider() 的模型字段是 default_model（doubao 用 endpoint_id 顶替）
        model = prov.get("default_model") or prov.get("model") or ""
        if not base or not key or not model:
            print(f"[llm] provider 配置不全 base={bool(base)} key={bool(key)} model={bool(model)}")
            return None
        payload = {
            "model": model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        req = urllib.request.Request(
            base + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            obj = json.loads(resp.read().decode("utf-8"))
        return obj["choices"][0]["message"]["content"]
    except Exception as e:
        print(f"[llm] 调用失败: {e}")
        return None


def _json_of(text):
    if not text:
        return None
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[-1]
        if t.rstrip().endswith("```"):
            t = t.rstrip()[:-3]
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        return json.loads(t[i:j + 1])
    except Exception:
        return None


def rule_hypotheses(snaps, cf, buckets):
    """无 LLM 时的确定性假设生成（规则版，保证脚本零依赖可跑）。"""
    hyps = []
    bear = [s["fwd5"] for s in snaps
            if s["regime"].get("trend") == "下行" and s["regime"].get("vol") == "高波"]
    if len(bear) >= 5 and mean(bear) < 0:
        hyps.append({
            "claim": "「大盘下行 + 高波」区间开仓是主要亏损源",
            "evidence": [f"该区间 n={len(bear)} 均值 {mean(bear):.2f}{PCT} 胜率 {winrate(bear):.0f}{PCT}"],
            "alt": ["样本可能集中在同一次下跌（相关性高），并非普适"],
            "confidence": round(min(0.85, 0.4 + len(bear) / 100.0), 2),
        })
    best = cf.get("only_best_period")
    if best and best["n"] >= 5 and best["mean5"] > cf["baseline"]["mean5"] + 1.0:
        hyps.append({
            "claim": f"只做「{best['period']}」周期可显著改善期望",
            "evidence": [f"该周期 n={best['n']} 均值 {best['mean5']}{PCT} vs 基线 {cf['baseline']['mean5']}{PCT}"],
            "alt": ["周期优势可能来自这段时间的风格切换，不是稳定 alpha"],
            "confidence": 0.45,
        })
    if cf["stop_loss_5"]["n"] >= 5 and cf["stop_loss_5"]["mean5"] > cf["baseline"]["mean5"]:
        hyps.append({
            "claim": "紧止损(-5%)优于裸持有：亏损笔被封顶，期望反而更高",
            "evidence": [f"止损后均值 {cf['stop_loss_5']['mean5']}{PCT} vs 基线 {cf['baseline']['mean5']}{PCT}"],
            "alt": ["止损会降低胜率，若执行有滑点/情绪化，实际改善可能不成立"],
            "confidence": 0.55,
        })
    if cf["dist60_-20_0"]["n"] >= 5 and cf["dist60_-20_0"]["mean5"] > cf["baseline"]["mean5"]:
        hyps.append({
            "claim": "只在「距60日高 -20%~0」（不追高不接深跌）区间买入更好",
            "evidence": [f"该区间 n={cf['dist60_-20_0']['n']} 均值 {cf['dist60_-20_0']['mean5']}{PCT}"],
            "alt": ["该区间只是这段时间的市场状态代理，换 regime 可能失效"],
            "confidence": 0.4,
        })
    if not hyps:
        hyps.append({
            "claim": "样本内无稳定的负向共性：当前没有足够证据支持改参数",
            "evidence": [f"基线 n={cf['baseline']['n']} 均值 {cf['baseline']['mean5']}{PCT}"],
            "alt": ["样本量不足，结论可能是噪声"],
            "confidence": 0.3,
        })
    return hyps


def run_agents(brief, roles, use_llm):
    """多 agent 归因：择时/选股/风控/反事实 -> AQA -> SCL -> 进化提案。"""
    result = {"roles": {}, "hypotheses": [], "aqa": [], "scl": None, "experiments": []}
    if not use_llm:
        return result

    text = json.dumps(brief, ensure_ascii=False)
    for role in ["择时", "选股", "风控", "反事实"]:
        if role not in roles:
            continue
        user = (
            f"【角色】{role}复盘官\n【要求】输出 JSON："
            '{"hypotheses":[{"claim":"...","evidence":["..."],"alt":["我可能错在哪"],"confidence":0.0}]}\n'
            f"【统计摘要】{text}"
        )
        raw = _llm(ROLE_SYSTEM[role], user)
        obj = _json_of(raw)
        if obj and obj.get("hypotheses"):
            result["roles"][role] = obj["hypotheses"]
            for h in obj["hypotheses"]:
                h["source_role"] = role
            result["hypotheses"].extend(obj["hypotheses"])

    hyps = result["hypotheses"]
    if hyps and "AQA" in roles:
        user = (
            "【AQA 归因质量评估】对每条假设打分：置信度(0~1)、是否放行(pass/reject)、"
            "它最可能错在哪(alt_check)、需要什么证据才能升级(need)。\n"
            '输出 JSON：{"items":[{"idx":0,"confidence":0.6,"verdict":"pass","alt_check":"...","need":"..."}]}\n'
            f"【假设】{json.dumps(hyps, ensure_ascii=False)}\n【统计摘要】{text}"
        )
        obj = _json_of(_llm("你是归因质量评估器 AQA，只做证据审查，不给新假设。", user))
        if obj and obj.get("items"):
            result["aqa"] = obj["items"]

    if "SCL" in roles:
        user = (
            "【SCL 自我修正回路】检查这条链路本身是否可信：样本量、是否只在单一 regime、"
            "结论与数据是否矛盾、是否存在样本内循环。\n"
            '输出 JSON：{"problems":["..."],"chain_ok":true,"suggestion":"..."}\n'
            f"【统计摘要】{text}\n【假设】{json.dumps(hyps, ensure_ascii=False)}"
        )
        obj = _json_of(_llm("你是 SCL 链路自检官。", user))
        if obj:
            result["scl"] = obj

    if hyps and "进化" in roles:
        user = (
            "【进化提案官】把放行假设转成**单变量实验**：一次只改一个参数，给出旧值/新值/预期/证伪条件。\n"
            f"只允许这些参数：{json.dumps(PARAM_WHITELIST, ensure_ascii=False)}\n"
            '输出 JSON：{"experiments":[{"param":"minScore","old":65,"new":58,'
            '"why":"...","expect":"20日均值 +X","falsify":"若 n>=20 且均值下降>1则回滚","rollback":"改回 65"}]}\n'
            f"【假设】{json.dumps(hyps, ensure_ascii=False)}\n【统计摘要】{text}"
        )
        obj = _json_of(_llm("你是受控进化的提案官，不做数值计算。", user))
        if obj and obj.get("experiments"):
            for e in obj["experiments"]:
                if e.get("param") in PARAM_WHITELIST:
                    result["experiments"].append(e)
    return result


def rule_experiments(cf):
    exps = []
    if cf["stop_loss_5"]["n"] >= 5 and cf["stop_loss_5"]["mean5"] > cf["baseline"]["mean5"] + 0.3:
        exps.append({
            "param": "stopLossPct", "old": -8.0, "new": -5.0,
            "why": "紧止损封顶亏损笔，期望更高",
            "expect": f"5日均值 {cf['stop_loss_5']['mean5']}{PCT} vs 基线 {cf['baseline']['mean5']}{PCT}",
            "falsify": "若 20 笔以上实测均值低于基线，则回滚",
            "rollback": "stopLossPct 改回 -8",
        })
    if cf["skip_bear_storm"]["mean5"] > cf["baseline"]["mean5"] + 0.3:
        exps.append({
            "param": "regimeGate", "old": "coef", "new": "on",
            "why": "「下行+高波」区间剔除后期望改善",
            "expect": f"均值 {cf['skip_bear_storm']['mean5']}{PCT} vs 基线 {cf['baseline']['mean5']}{PCT}",
            "falsify": "若开仓数降到基线的一半以下且均值无改善，则回滚",
            "rollback": "regimeGate 改回 coef",
        })
    return exps


# ═══════════════════════ 6. 报告 / 账本 ═══════════════════════

def write_ledger(brief, hyps, aqa, scl, exps):
    _ensure_dir(OUT_DIR)
    p = os.path.join(OUT_DIR, "ledger.jsonl")
    rec = {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "tag": now_tag(),
        "baseline": brief["counterfactual"]["baseline"],
        "hypotheses": hyps,
        "aqa": aqa,
        "scl": scl,
        "experiments": exps,
    }
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return p


def write_apk_json(tag, cf, hyps, exps, report_path):
    """APK 统计页「多Agent复盘」读这份摘要（远程 → 下载 → 多Agent复盘）。"""
    _ensure_dir(os.path.join(BASE, "data"))
    cf_rows = []
    for key, label in [("baseline", "基线（全部照做）"), ("skip_bear_storm", "跳过「下行+高波」"),
                       ("only_best_period", "只做最强周期"), ("stop_loss_5", "紧止损 -5%"),
                       ("dist60_-20_0", "只买距高 -20%~0")]:
        v = cf.get(key)
        if not v:
            continue
        cf_rows.append({"label": (label + ("（" + v["period"] + "）" if v.get("period") else "")),
                        "n": v["n"], "mean5": v["mean5"], "win5": v["win5"]})
    out = {
        "tag": tag,
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "baseline": cf.get("baseline") or {},
        "counterfactual": cf_rows,
        "hypotheses": [{"claim": h.get("claim"), "confidence": h.get("confidence"),
                        "evidence": h.get("evidence") or []} for h in hyps],
        "experiments": [{"param": e.get("param"), "old": str(e.get("old")), "new": str(e.get("new")),
                         "expect": e.get("expect"), "falsify": e.get("falsify")} for e in exps],
        "report": os.path.relpath(report_path, BASE).replace("\\", "/"),
    }
    p = os.path.join(BASE, "data", "postmortem.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    return p


def upload_apk_json():
    """把 data/postmortem.json 传到 COS（key=postmortem.json），供 APK 远程下载。"""
    try:
        import cos_utils
        cfg = cos_utils.load_cloud_config()
        if not cos_utils.configured(cfg):
            print("COS 未配置，跳过上传")
            return
        p = os.path.join(BASE, "data", "postmortem.json")
        if not os.path.exists(p):
            print("postmortem.json 不存在，跳过上传")
            return
        with open(p, "rb") as f:
            body = f.read()
        host = "%s.cos.%s.myqcloud.com" % (cfg["bucket"], cfg["region"])
        st, _, _ = cos_utils.request(
            cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
            "put", "/postmortem.json",
            http_headers={"host": host, "Content-Type": "application/json"},
            body=body)
        print("COS 上传 postmortem.json -> HTTP", st)
    except Exception as e:
        print("上传失败:", e)


def write_report(tag, brief, buckets, cf, hyps, aqa, scl, exps, ledger_path):
    _ensure_dir(DOC_DIR)
    p = os.path.join(DOC_DIR, f"postmortem_{tag}.md")
    L = []
    L.append(f"# 深度复盘 {tag}（多 Agent · v3 框架 MVP）")
    L.append("")
    L.append("> 生成：`smalltools/_postmortem_agents.py`　数值全部由代码计算，LLM 仅做语义归因。")
    L.append("")
    L.append("## 一、样本与基线")
    b = cf["baseline"]
    L.append(f"- 样本：{b['n']} 笔（近 {brief['days']} 个交易日台账）")
    L.append(f"- 5 日均值：{b['mean5']}{PCT}　胜率：{b['win5']}{PCT}")
    L.append("")
    L.append("## 二、状态分桶（周期 x 趋势 x 波动）")
    L.append("")
    L.append("| 周期 | 趋势 | 波动 | n | 5日均值 | 胜率 | 盈亏比 |")
    L.append("|---|---|---|---|---|---|---|")
    for r in buckets[:20]:
        k = r["key"]
        L.append(f"| {k[0]} | {k[1]} | {k[2]} | {r['n']} | {r['mean5']}{PCT} | {r['win5']}{PCT} | {r['pnl_ratio']} |")
    L.append("")
    L.append("## 三、反事实对照（代码重算）")
    L.append("")
    L.append("| 方案 | n | 5日均值 | 胜率 |")
    L.append("|---|---|---|---|")
    for key, label in [("baseline", "基线（全部照做）"), ("skip_bear_storm", "跳过「下行+高波」"),
                       ("only_best_period", "只做最强周期"), ("stop_loss_5", "紧止损 -5%"),
                       ("dist60_-20_0", "只买距高 -20%~0")]:
        v = cf.get(key)
        if not v:
            continue
        extra = f"（{v['period']}）" if v.get("period") else ""
        L.append(f"| {label}{extra} | {v['n']} | {v['mean5']}{PCT} | {v['win5']}{PCT} |")
    L.append("")
    L.append("## 四、归因假设（多 Agent）")
    if not hyps:
        L.append("（本次未启用 LLM，且规则未生成假设）")
    for i, h in enumerate(hyps):
        L.append(f"{i + 1}. **{h.get('claim')}**　置信度 {h.get('confidence')}　来源 {h.get('source_role', '规则')}")
        for e in (h.get("evidence") or []):
            L.append(f"   - 证据：{e}")
        for a in (h.get("alt") or []):
            L.append(f"   - 我可能错在：{a}")
    L.append("")
    L.append("## 五、AQA 归因质量评估")
    if not aqa:
        L.append("（未启用 AQA）")
    for it in aqa:
        L.append(f"- #{it.get('idx')} {it.get('verdict')} 置信度 {it.get('confidence')}　需补证据：{it.get('need')}")
    L.append("")
    L.append("## 六、SCL 链路自检")
    if not scl:
        L.append("（未启用 SCL）")
    else:
        for pb in (scl.get("problems") or []):
            L.append(f"- ⚠ {pb}")
        L.append(f"- 结论：chain_ok={scl.get('chain_ok')}　建议：{scl.get('suggestion')}")
    L.append("")
    L.append("## 七、进化提案（单变量实验，需人工确认后执行）")
    if not exps:
        L.append("（无提案）")
    for e in exps:
        L.append(f"- `{e.get('param')}`：{e.get('old')} → {e.get('new')}　原因：{e.get('why')}")
        L.append(f"  - 预期：{e.get('expect')}　证伪：{e.get('falsify')}　回滚：{e.get('rollback')}")
    L.append("")
    L.append(f"## 八、证据账本\n\n`{ledger_path}`（每轮追加，可回填实验结果）")
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(L))
    return p


TASK_NAME = "StockAnalysis_Postmortem"


def _task_cmd():
    return f'"{sys.executable}" "{os.path.join(SMALL, "_postmortem_agents.py")}" --days 120 --llm auto'


def task_action(action):
    """Windows 计划任务：每日 15:35（收盘复盘之后）自动跑一次多 Agent 复盘。"""
    import subprocess
    if action == "install":
        args = ["schtasks", "/Create", "/F", "/SC", "DAILY", "/ST", "15:35", "/TN", TASK_NAME, "/TR", _task_cmd()]
    elif action == "remove":
        args = ["schtasks", "/Delete", "/F", "/TN", TASK_NAME]
    else:
        args = ["schtasks", "/Query", "/TN", TASK_NAME]
    try:
        r = subprocess.run(args, capture_output=True, text=True, encoding="gbk", errors="ignore")
        print((r.stdout or "").strip())
        if r.stderr:
            print((r.stderr or "").strip())
        return r.returncode
    except Exception as e:
        print("schtasks 调用失败:", e)
        return 1


def main():
    ap = argparse.ArgumentParser(description="多 Agent 深度复盘（v3 框架 MVP）")
    ap.add_argument("--install-task", action="store_true", help="注册每日 15:35 计划任务")
    ap.add_argument("--remove-task", action="store_true", help="删除计划任务")
    ap.add_argument("--task-status", action="store_true", help="查看计划任务状态")
    ap.add_argument("--days", type=int, default=90, help="只取最近 N 个交易日的台账（默认 90）")
    ap.add_argument("--upload", action="store_true", help="把 data/postmortem.json 上传 COS（APK 远程下载用）")
    ap.add_argument("--llm", default="off", choices=["off", "auto", "on"], help="off=只跑规则；auto=有 key 才调")
    ap.add_argument("--roles", default="择时,选股,风控,反事实,AQA,SCL,进化", help="启用的 agent 角色")
    args = ap.parse_args()

    if args.install_task:
        return task_action("install")
    if args.remove_task:
        return task_action("remove")
    if args.task_status:
        return task_action("status")

    roles = [x.strip() for x in args.roles.split(",") if x.strip()]
    store = load_store()
    rows = load_picks(args.days)
    if not rows:
        print("台账为空，无法复盘")
        return 2
    regime_map, reg_dates = regime_series(store)
    snaps = build_snapshots(rows, store, regime_map, reg_dates)
    if not snaps:
        print("无可用样本（kline_store 缺对应票）")
        return 2

    buckets = bucket_table(snaps, ["period", "regime_trend", "regime_vol"])
    cf = counterfactuals(snaps)
    brief = {
        "days": args.days,
        "baseline": cf["baseline"],
        "buckets": buckets[:12],
        "counterfactual": cf,
        "regime_dist": {
            k: len([s for s in snaps if s["regime"].get("trend") == k])
            for k in ["上行", "震荡", "下行"]
        },
    }

    use_llm = args.llm in ("auto", "on")
    if args.llm == "auto":
        probe = _llm("只回一个字符：OK", "连通性测试", timeout=20)
        if not probe:
            print("[llm] 不可用 → 退化为规则归因")
            use_llm = False

    ag = run_agents(brief, roles, use_llm)
    hyps = ag["hypotheses"] or rule_hypotheses(snaps, cf, buckets)
    exps = ag["experiments"] or rule_experiments(cf)

    ledger_path = write_ledger(brief, hyps, ag["aqa"], ag["scl"], exps)
    tag = now_tag()
    rep = write_report(tag, brief, buckets, cf, hyps, ag["aqa"], ag["scl"], exps, ledger_path)
    apk_json = write_apk_json(tag, cf, hyps, exps, rep)
    if args.upload:
        upload_apk_json()

    print(f"样本 {len(snaps)} 笔 ｜ 基线 5日均值 {cf['baseline']['mean5']}{PCT} 胜率 {cf['baseline']['win5']}{PCT}")
    print(f"假设 {len(hyps)} 条 ｜ 实验提案 {len(exps)} 条")
    print(f"账本 {ledger_path}")
    print(f"报告 {rep}")
    print(f"APK 摘要 {apk_json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
