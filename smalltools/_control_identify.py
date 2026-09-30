# -*- coding: utf-8 -*-
"""
控盘识别（2026-09-30）
================================================================================
用途：对「四周期(三周期)+ETF全行业扫描+ETFtop5」选股方案产出的股票并集，
      逐只识别其参与性质（据 如何识别高控盘.txt 思路）：
        高控盘(单主力)      —— 小盘/微盘 + 筹码高度集中，单一主力能左右股价（我们想找的）
        机构票(多资金分散)  —— 大盘股，多家机构各自为战，按 txt 不算"控盘"
        游资主导            —— 小市值 + 高换手/涨停，快进快出（非控盘）
        多主力博弈(非控盘)  —— 高换手对峙+套牢重，两主力互掐
        无控盘(分散)
      并给出**加减分（不拦截）**，供下游 generate_orders 在总分上微调。

数据来源：
  - 候选并集：data/_inst_pool.json（五段选股产物，含三周期/ETF全行业/ETFtop5）
              + smalltools/_last_publish.json（prepared/groups/etf_holdings.top）
  - K线/量价：data/kline_store.json
  - 实时市值/换手：data/_market_snapshot.json
  - 机构持仓：data/_inst_holdings.json（pool[].n_funds，机构类股东数）
  - 筹码分布：smalltools/_chip_dist.compute（获利盘/套牢盘/主力成本）

识别逻辑（见 docs/选股思路/如何识别高控盘.md）：
  高控盘 = 小盘/微盘(<150亿) + 低换手+窄幅+OBV上扬+获利盘高+套牢低+主力成本在现价下方(筹码集中)
  机构票 = 市值≥1000亿 → 多家资金各自为战，非单一主力，按 txt 不算"控盘"
  游资   = 小市值(<150亿) + 高换手(>5%)/近60日≥2涨停/宽振幅(>12%) → 快进快出
  两主力互掐 = 高换手(>4%)但对峙(近5日|涨|<3%) + 套牢重(>40%) → 非控盘
输出：data/_control_identify.jsonl（code,name,label,score_delta,features,reasons）
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)  # 仓库根（data/ 在根目录）
sys.path.insert(0, HERE)
import _chip_dist  # noqa: E402

INST_TYPES = {"基金", "公募", "社保", "险资", "QFII", "北向", "国家队", "养老金", "信托", "私募", "外资"}

# 机构数映射：bare_code -> n_funds（来自 data/_inst_holdings.json 的 pool）
INST_NFUND = {}


def _load():
    store = json.load(open(os.path.join(ROOT, "data", "kline_store.json"), encoding="utf-8"))
    snap = json.load(open(os.path.join(ROOT, "data", "_market_snapshot.json"), encoding="utf-8"))
    inst = json.load(open(os.path.join(ROOT, "data", "_inst_holdings.json"), encoding="utf-8"))
    pool = json.load(open(os.path.join(ROOT, "data", "_inst_pool.json"), encoding="utf-8"))
    # 机构数映射
    INST_NFUND.clear()
    for rec in (inst.get("pool", []) or []):
        c = str(rec.get("code", ""))
        if c:
            INST_NFUND[c] = rec.get("n_funds", 0)
    return store, snap, inst, pool


def _inst_count(code):
    bare = code[2:] if code[:2] in ("sh", "sz", "bj") else code
    return INST_NFUND.get(bare, 0), 0


def classify(code, store, snap, inst):
    k = store.get(code)
    if not isinstance(k, dict):
        return None
    s = k.get("snaps")
    if not s or len(s) < 60:
        return None
    closes = [b["close"] for b in s]
    last = closes[-1]
    turns = [b.get("turnover", 0) for b in s[-20:] if b.get("turnover")]
    avg_turn = sum(turns) / len(turns) if turns else 0.0
    lo20 = min(b["low"] for b in s[-20:])
    hi20 = max(b["high"] for b in s[-20:])
    amp20 = (hi20 - lo20) / last * 100 if last else 0.0
    up_lim = sum(1 for b in s[-60:] if b.get("changePct", 0) >= 9.5)
    # OBV 斜率（近60日）
    obv = 0
    obvs = [0.0]
    for b in s[-60:]:
        obv += b.get("volume", 0) if b.get("changePct", 0) >= 0 else -b.get("volume", 0)
        obvs.append(obv)
    obv_slope = (obvs[-1] - obvs[0]) / (abs(obvs[0]) + 1e-9)
    # 筹码
    try:
        chip = _chip_dist.compute(s[-120:])
    except Exception:
        chip = {}
    profit = chip.get("profit_ratio")
    trapped = chip.get("trapped_ratio")
    main_above = chip.get("main_at_above_now")  # True=主力套牢
    mc = snap.get(code, {}).get("mv_total_yi")

    n_fund, _ = _inst_count(code)

    reasons = []
    # 控盘度（筹码集中度，0~6）
    ctrl = 0
    if avg_turn < 2.5:
        ctrl += 1; reasons.append("低换手(筹码锁定)")
    if amp20 < 10:
        ctrl += 1; reasons.append("窄幅整理")
    if obv_slope > 0:
        ctrl += 1; reasons.append("OBV上扬(吸筹)")
    if profit is not None and profit > 0.6:
        ctrl += 1; reasons.append("获利盘>60%%")
    if trapped is not None and trapped < 0.3:
        ctrl += 1; reasons.append("套牢<30%%")
    if main_above is False:
        ctrl += 1; reasons.append("主力成本在现价下方(获利持仓)")

    # 近5日走势（判断是否两主力互掐/对峙）
    chg5 = (closes[-1] / closes[-6] - 1) * 100 if len(closes) >= 6 else 0.0

    # 三类边界（据 如何识别高控盘.txt 思路）
    # 游资：小市值 + 高波动快进快出
    is_retail = (mc and mc < 150) and (avg_turn > 5 or up_lim >= 2 or amp20 > 12)
    # 两主力互掐：高换手但对峙（价格不动）+ 套牢重/筹码散 → 非控盘
    two_fight = (avg_turn > 4) and (abs(chg5) < 3) and (trapped is not None and trapped > 0.4)
    SMALL_CAP = 150  # 小盘/微盘阈值（高控盘通常在此区间，单一主力能左右股价）

    if mc and mc >= 1000:
        # 大盘/中大 = 机构票（多家资金各自为战），按 txt 不算"控盘"
        label, delta = "机构票(多资金分散)", +1
        reasons.append("大盘股=机构票，多家资金各自为战，非单一主力控盘")
    elif is_retail:
        label, delta = "游资主导", -2
        reasons.append("小市值+高波动→游资快进快出（非控盘）")
    elif two_fight:
        label, delta = "多主力博弈(非控盘)", 0
        reasons.append("高换手对峙+套牢重→两主力互掐，非控盘")
    elif mc and mc < SMALL_CAP and ctrl >= 4:
        # 小盘/微盘 + 筹码高度集中 = 单一主力吃货/锁仓（高控盘）
        label, delta = "高控盘(单主力)", +3
        reasons.append("小盘/微盘+筹码集中(控盘度%d/6)→单一主力能左右股价" % ctrl)
    elif ctrl >= 5 and (not mc or mc < 600):
        label, delta = "高控盘(单主力)", +3
        reasons.append("筹码高度集中(控盘度%d/6)→单一主力控盘" % ctrl)
    elif mc and mc < SMALL_CAP:
        label, delta = "无控盘(分散)", 0
        reasons.append("小盘但控盘度%d/6→游资/散户博弈，非控盘" % ctrl)
    else:
        label, delta = "无控盘(分散)", 0
        reasons.append("控盘度%d/6，无机构背书" % ctrl)

    return {
        "code": code, "name": k.get("name"),
        "mcap": round(mc) if mc else None,
        "avg_turn": round(avg_turn, 2), "amp20": round(amp20, 1),
        "up_lim60": up_lim, "obv_slope": round(obv_slope, 2),
        "profit": round(profit, 2) if profit is not None else None,
        "trapped": round(trapped, 2) if trapped is not None else None,
        "n_fund": n_fund, "ctrl": ctrl,
        "label": label, "score_delta": delta,
        "reasons": reasons,
    }


def _norm(c):
    c = str(c).strip().lower()
    if c.startswith(("sh", "sz", "bj")):
        return c
    if len(c) == 6 and c.isdigit():
        if c[0] in ("6", "8"):
            return "sh" + c
        if c[0] in ("0", "3"):
            return "sz" + c
        return c
    return c


def _union_codes():
    """四周期/三周期 prepared + DAG groups + ETF全行业/ETFtop5 候选并集（去重，跳过 ETF）。"""
    codes = []
    seen = set()

    def add(c):
        c = _norm(c)
        if not c or c.startswith(("sh5", "sz15", "sz16", "sh56")):
            return  # 跳过 ETF/LOF
        if c not in seen:
            seen.add(c)
            codes.append(c)

    lp = os.path.join(ROOT, "smalltools", "_last_publish.json")
    if os.path.exists(lp):
        try:
            pub = json.load(open(lp, encoding="utf-8"))
            for r in (pub.get("prepared", []) or []):
                add(r.get("secid"))
            for g in (pub.get("groups", {}) or {}).values():
                for r in (g or []):
                    add(r.get("secid"))
            for r in (pub.get("etf_holdings", {}).get("top", []) or []):
                add(r.get("code"))
        except Exception as e:
            print("read _last_publish err", e)
    pool = json.load(open(os.path.join(ROOT, "data", "_inst_pool.json"), encoding="utf-8"))
    for rec in (pool.get("rows", []) or []):
        add(rec.get("code"))
    return codes


def main():
    store, snap, inst, pool = _load()
    if "--small" in sys.argv:
        # 全小盘(<150亿)扫描：专门猎「高控盘(单主力)」小票（四周期/ETF 选股方案偏大盘，并集里多无此类的）
        codes = [c for c in store
                 if isinstance(store[c], dict) and store[c].get("snaps")
                 and (snap.get(c, {}).get("mv_total_yi") or 0) < 150]
        print("== 全小盘(<150亿)扫描模式 ==")
    else:
        codes = _union_codes()
    rows = []
    for c in codes:
        r = classify(c, store, snap, inst)
        if r:
            rows.append(r)
    rows.sort(key=lambda r: (-r["score_delta"], r["label"]))
    # 输出
    out = os.path.join(ROOT, "data", "_control_identify.jsonl")
    with open(out, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    # 汇总
    from collections import Counter
    cnt = Counter(r["label"] for r in rows)
    print("候选并集 %d 只 | 分类：" % len(rows))
    for lab, n in cnt.most_common():
        print("  %-22s %d" % (lab, n))
    print("\n明细（按加减分）：")
    for r in rows:
        print("| %-22s | %s | 市值%-5s | 换手%-5s | 振幅%-5s | 涨停%d | OBV%+.2f | 获利%s 套牢%s | 机构%d | %s | %s" % (
            r["name"], r["code"], r["mcap"], r["avg_turn"], r["amp20"], r["up_lim60"],
            r["obv_slope"], r["profit"], r["trapped"], r["n_fund"], r["label"],
            ("+%d" % r["score_delta"] if r["score_delta"] >= 0 else str(r["score_delta"]))))
    print("\n→ 已写 %s" % out)


if __name__ == "__main__":
    main()
