# -*- coding: utf-8 -*-
"""选股主表「实用列」单一事实源（2026-11-07 用户定稿，19 列）。

用户口径（两轮确认）：
  · 顺序 = 定位 5 → 机构/国家队 → 主力成本 → 新增 3(BB/WR/股息率) → 执行 5 → 质量 4
  · 「主力成本/底线」改名「主力成本」并提到机构/国家队之后
  · 「现价/入选价」改名「入选价」
  · 股息率虽稀疏但属选股筛选条件，留在前段不放末列
  · BB/WR 是「定价位 / 定买卖点」不是「判方向」：低位入手、高位卖提高收益；
    主表标注为执行参考，**不进打分**（5 日方向 AUC≈0.51，不能提胜率）

数据源全部复用已有产物，盘中零额外全市场计算：
  · `_pick_ledger.jsonl` 最近一轮 picks：名称/代码/来源/周期/入选价/低吸/高抛/入选理由
  · `round_tables/` 最新 CSV（36 列）：主力成本/机构股/国家队/BOLL/PE静/PB/净利%/ROE%/
    距60日高/所属ETF/备注 —— 与推送表同源，避免另算一套口径
  · `data/_dividend_watch.json`：股息率（高息池约 20 只，池外为「—」）
  · `data/kline_store.json`（只读候选票）：BB %b 数值 + WR(10)
  · `data/t_plans/*.json`：振幅% / 仓位建议

对外：`project(picks_doc)` → (header, rows)，供 `_push_bundle.pick_section()`、
邮件正文 HTML 表格、盘前合集 CSV、APK `push_latest.json items.picks` 共用。
`COLS` 是唯一列定义，改这里三端同步。
"""
from __future__ import annotations

import glob
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ROUND_DIR = os.path.join(HERE, "data", "round_tables")
DIV_JSON = os.path.join(ROOT, "data", "_dividend_watch.json")
TPLAN_DIR = os.path.join(ROOT, "data", "t_plans")

# 19 列定稿。列名保持稳定，APK RemoteControlPanel.localPick 按列名取值（不依赖顺序）。
COLS = [
    "名称", "代码", "分段/来源", "板块", "周期",          # 定位 5
    "机构/国家队",                                        # 紧跟定位 5
    "主力成本",                                           # 用户要求提到机构/国家队之后
    "BB(BOLL)", "WR(10)", "股息率%",                       # 新增 3（执行/买卖点参考）
    "入选价", "低吸", "高抛", "振幅%", "仓位建议/止损",      # 执行 5
    "距60日高", "基本面(PE/PB/净利/ROE)", "入选理由", "备注",  # 质量 4
]

DASH = "—"


def _load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _c6(x):
    return str(x or "").strip()[-6:]


def csv_meta():
    """最新 round_tables CSV → {6位码: {列名: 值}}。与推送表同源。"""
    # 合并最近几轮（最新优先），避免某一轮「盘外选股」只有 2 只时大面积空列。
    fs = sorted(glob.glob(os.path.join(ROUND_DIR, "*.csv")),
                key=os.path.getmtime, reverse=True)[:8]
    out = {}
    for path in fs:
        try:
            import _table_csv as tcsv
            secs = tcsv.read_csv(path) or []
        except Exception:  # noqa: BLE001
            continue
        for title, header, rows in secs:
            idx = {str(h).strip(): i for i, h in enumerate(header or [])}
            ci = idx.get("代码")
            if ci is None:
                continue
            for cells in rows or []:
                if ci >= len(cells):
                    continue
                code = _c6(cells[ci])
                if not code or code in out:
                    continue
                rec = {k: (cells[i].strip() if i < len(cells) else "")
                       for k, i in idx.items()}
                rec["分段"] = str(title or "")
                out[code] = rec
    return out


def div_map():
    d = _load_json(DIV_JSON, {}) or {}
    out = {}
    for r in (d.get("rows") or []):
        if not isinstance(r, dict):
            continue
        c6 = _c6(r.get("code"))
        v = r.get("div_yield")
        if c6 and isinstance(v, (int, float)):
            out[c6] = "%.2f" % float(v)
    return out


def plan_map():
    fs = sorted(glob.glob(os.path.join(TPLAN_DIR, "*.json")))
    doc = _load_json(fs[-1], {}) if fs else {}
    out = {}
    for secid, p in (doc.get("plans") or {}).items():
        if not isinstance(p, dict) or p.get("error"):
            continue
        adv = p.get("pos_advice") or {}
        out[_c6(secid)] = {
            "振幅%": ("%.2f" % float(p["amp_pct"])) if p.get("amp_pct") is not None else "",
            "低吸": "/".join(str(x) for x in (p.get("buy_tiers") or [])[:3]),
            "高抛": "/".join(str(x) for x in (p.get("sell_tiers") or [])[:3]),
            "仓位建议/止损": str(adv.get("action_cn") or adv.get("line")
                                 or adv.get("action") or adv.get("advice") or "")
                             if isinstance(adv, dict) else "",
        }
    return out


def _bb_wr(closes):
    """BOLL %b 与 WR(10)（项目口径：WR = (HHV10-C)/(HHV10-LLV10)*100，越大越超跌）。"""
    bb = wr = None
    try:
        import _signal_lib as sl
        lo, mid, up = sl._boll(closes, 20, 2)
        if lo is not None and up is not None and up > lo:
            bb = (closes[-1] - lo) / (up - lo) * 100.0
    except Exception:  # noqa: BLE001
        pass
    try:
        w = closes[-10:]
        hh, ll = max(w), min(w)
        if hh > ll:
            wr = (hh - closes[-1]) / (hh - ll) * 100.0
    except Exception:  # noqa: BLE001
        pass
    return bb, wr


def _tech_map(codes):
    """只取候选票的日K算 BB %b / WR(10) / T-1 低吸高抛档，不扫全池。

    2026-11-07 用户口径：BB/WR 是「定买卖点」不是判方向。新选中的票还没有
    t_plans（那是持仓票次日计划），所以这里用 `_t_range.predict_range` +
    `tiers()` 现算 T-1 区间档位补进「低吸/高抛」列，让主表当天就能挂单。
    """
    out = {}
    if not codes:
        return out
    try:
        import _kline_store as ks
        store = ks.load_store() or {}
    except Exception:  # noqa: BLE001
        return out
    for full, item in store.items():
        c6 = _c6(full)
        if c6 not in codes:
            continue
        snaps = (item or {}).get("snaps") or []
        win = snaps[-120:]
        closes = [float(s["close"]) for s in win
                  if isinstance(s, dict) and s.get("close") and float(s["close"]) > 0]
        if len(closes) < 20:
            continue
        bb, wr = _bb_wr(closes)
        buy, sell = [], []
        try:
            import _t_range as tr
            rng = tr.predict_range(win, market_shift=0.0)
            if rng and rng.get("pred_low") and rng.get("pred_high"):
                t = tr.tiers(rng, 3)
                buy, sell = t.get("buy_tiers") or [], t.get("sell_tiers") or []
        except Exception:  # noqa: BLE001
            pass
        out[c6] = (bb, wr, buy, sell)
    return out


def _fund(rec):
    """基本面 4 项合成 1 列（保持 19 列；CSV 全量里仍是分列）。"""
    vals = []
    for k, lab in (("PE静", "PE"), ("PB", "PB"), ("净利%", "净利"), ("ROE%", "ROE")):
        v = (rec.get(k) or "").strip()
        if v and v != DASH:
            vals.append("%s %s" % (lab, v))
    return " / ".join(vals) or DASH


def _inst_nat(rec):
    a = (rec.get("机构股") or "").strip()
    b = (rec.get("国家队") or "").strip()
    return " / ".join(x for x in (a, b) if x and x != DASH) or DASH


# ── 2026-11-07「所有股票表统一 19 列」通用投影 ───────────────────────────
# 用户口径：推送 / 持仓 / 巡诊 / 做T 等所有股票表对外展示统一按 COLS 19 列。
# 但归档 CSV（36 列）是 csv_meta() 的数据源，**不能砍** → 采用
# 「19 列展示 + 36 列归档双轨」：归档原样保留，展示出口统一走下面两个函数。
# 按**列名/别名**取值而非位置，故 17 列旧版表 / 36 列新版表 / dict 台账都能吃。
ALIASES = {
    "名称": ["名称", "股票名称", "证券名称", "简称", "标的", "品种", "name", "sec_name", "stock_name"],
    "代码": ["代码", "证券代码", "标的代码", "secid", "code", "stock_code", "bare"],
    "分段/来源": ["分段/来源", "分段", "来源", "src", "source"],
    "板块": ["板块", "board", "行业", "所属板块", "所属ETF", "sector"],
    "周期": ["周期", "周期/做T", "period"],
    "机构/国家队": ["机构/国家队", "机构"],
    "主力成本": ["主力成本", "主力成本/底线"],
    "BB(BOLL)": ["BB(BOLL)", "BOLL", "BB", "bb"],
    "WR(10)": ["WR(10)", "WR", "wr"],
    "股息率%": ["股息率%", "股息率", "div_yield"],
    "入选价": ["入选价", "现价/入选价", "现价", "今日", "price", "close",
             "buy_price", "entry", "cost"],
    "低吸": ["低吸", "低吸区", "buy_tiers"],
    "高抛": ["高抛", "高抛区", "sell_tiers"],
    "振幅%": ["振幅%", "振幅体制", "振幅", "amp_pct"],
    "仓位建议/止损": ["仓位建议/止损", "仓位建议", "操作", "应对", "advice", "action_cn"],
    "距60日高": ["距60日高", "距60高", "距60日高%", "dd60"],
    "基本面(PE/PB/净利/ROE)": ["基本面(PE/PB/净利/ROE)", "基本面"],
    "入选理由": ["入选理由", "依据", "logic", "reason", "tags"],
    "备注": ["备注", "note", "notes"],
}


def _v(v):
    if v is None:
        return ""
    if isinstance(v, (list, tuple)):
        return "/".join(str(x) for x in v[:3])
    if isinstance(v, float):
        return ("%.2f" % v).rstrip("0").rstrip(".")
    if isinstance(v, bool):
        return "是" if v else "否"
    return str(v).strip()


def _cell(rec, col):
    def g(keys):
        for k in keys:
            s = _v(rec.get(k))
            if s and s not in ("None", DASH, "-", "--"):
                return s
        return ""

    if col == "代码":
        s = g(ALIASES[col])
        return _c6(s) if s and s != DASH else DASH
    if col == "机构/国家队":
        d = g(ALIASES[col])
        if d:
            return d
        return " / ".join(x for x in (g(["机构股"]), g(["国家队"]))
                          if x and x != DASH) or DASH
    if col == "基本面(PE/PB/净利/ROE)":
        d = g(ALIASES[col])
        if d:
            return d
        parts = []
        for keys, lab in ((["PE静", "pe"], "PE"), (["PB", "pb"], "PB"),
                          (["净利%"], "净利"), (["ROE%"], "ROE")):
            v = g(keys)
            if v:
                parts.append("%s %s" % (lab, v))
        return " / ".join(parts) or DASH
    return g(ALIASES[col]) or DASH


# 已被 19 列（含合成列）消费掉的源列名：extra_to_note 时不再重复塞进备注。
_MAPPED = set(k for keys in ALIASES.values() for k in keys) | {
    "机构股", "国家队", "PE静", "PB", "净利%", "ROE%", "pe", "pb"}


def from_records(records, section="", extra_to_note=False):
    """dict 列表（情报 picks / 持仓 / 巡诊 / APK 台账）→ (COLS, rows[19])。"""
    out = []
    for r in records or []:
        if not isinstance(r, dict):
            continue
        rec = dict(r)
        if section and not _v(rec.get("分段/来源")):
            rec["分段/来源"] = section
        line = [_cell(rec, c) for c in COLS]
        if extra_to_note:
            extra = ["%s:%s" % (k, _v(v)) for k, v in rec.items()
                     if k not in _MAPPED and _v(v) and _v(v) != DASH]
            if extra:
                line[-1] = ((line[-1] if line[-1] != DASH else "")
                            + " | ".join(extra))
        out.append(line)
    return list(COLS), out


def from_table(header, rows, section="", extra_to_note=False):
    """(header, rows[list]) 表格（17/36 列归档 CSV、APK section）→ (COLS, rows[19])。

    extra_to_note=True 时把 19 列之外的原列以「列名:值」并进备注，便于
    持仓/风控/巡诊这类特有列不丢信息地统一到 19 列展示视图。
    """
    hdr = [str(h).strip() for h in (header or [])]
    out = []
    for cells in rows or []:
        rec = {hdr[i]: (cells[i] if i < len(cells) else "")
               for i in range(len(hdr))}
        if section:
            rec.setdefault("分段", section)
        line = [_cell(rec, c) for c in COLS]
        if extra_to_note:
            extra = ["%s:%s" % (h, _v(rec[h])) for h in hdr
                     if h not in _MAPPED and _v(rec.get(h)) and _v(rec[h]) != DASH]
            if extra:
                line[-1] = (line[-1] if line[-1] != DASH else "") + " | ".join(extra)
        out.append(line)
    return list(COLS), out


def project(picks_doc):
    """账本最近一轮 picks → (COLS, rows[19])。"""
    doc = picks_doc or {}
    picks = [p for p in (doc.get("picks") or [])[:80] if isinstance(p, dict)]
    codes = {_c6(p.get("secid") or p.get("code")) for p in picks}
    meta, divs, plans = csv_meta(), div_map(), plan_map()
    bw = _tech_map(codes)

    try:
        import _account_labels as al
    except ImportError:
        import importlib
        al = importlib.import_module("smalltools._account_labels")

    hold_sector = {}
    for h in (_load_json(os.path.join(ROOT, "data", "_holdings.json"), []) or []):
        if isinstance(h, dict):
            hold_sector[_c6(h.get("code"))] = str(h.get("sector") or "")

    rows = []
    for p in picks:
        c6 = _c6(p.get("secid") or p.get("code"))
        rec = meta.get(c6, {})
        plan = p.get("plan") or {}
        buy = plan.get("buy_tiers") or p.get("buy_tiers") or []
        sell = plan.get("sell_tiers") or p.get("sell_tiers") or []
        pl = plans.get(c6, {})
        bb, wr, buy0, sell0 = bw.get(c6, (None, None, [], []))
        boll_txt = (rec.get("BOLL") or "").strip()
        bb_parts = []
        if boll_txt and boll_txt != DASH:
            bb_parts.append(boll_txt)
        if bb is not None:
            bb_parts.append("%%b %.0f" % bb)   # %b>100 表示已突破上轨
        bb_cell = " ".join(bb_parts) or DASH
        try:
            acc = al.label(al.accounts_of_code(c6)[0])
        except Exception:  # noqa: BLE001
            acc = "main"
        rows.append([
            str(p.get("name") or rec.get("股票名称") or ""),
            c6,
            str(p.get("src") or p.get("source") or rec.get("分段") or ""),
            (rec.get("所属ETF") or "").strip() or hold_sector.get(c6, "") or DASH,
            str(p.get("period") or rec.get("周期/做T") or ""),
            _inst_nat(rec),
            (rec.get("主力成本") or "").strip() or DASH,
            bb_cell,
            ("%.1f" % wr) if wr is not None else DASH,
            divs.get(c6, DASH),
            str(p.get("close") or p.get("price") or p.get("entry")
                or p.get("buy_price") or rec.get("今日") or ""),
            pl.get("低吸") or "/".join(str(x) for x in buy[:3])
            or "/".join(str(x) for x in buy0[:3]) or DASH,
            pl.get("高抛") or "/".join(str(x) for x in sell[:3])
            or "/".join(str(x) for x in sell0[:3]) or DASH,
            pl.get("振幅%", "") or (rec.get("振幅体制") or ""),
            pl.get("仓位建议/止损") or DASH,
            (rec.get("距60日高") or rec.get("距60高") or "").strip() or DASH,
            _fund(rec),
            _reason_of(p),
            (rec.get("备注") or "").strip() or str(doc.get("state") or acc),
        ])
    return list(COLS), rows


def _reason_of(p):
    src = str(p.get("src") or p.get("source") or "")
    tags = str(p.get("tags") or p.get("reason") or "")
    if "auction" in src or "竞价" in tags:
        return "竞价龙头"
    if "reso" in tags or "共振" in tags:
        return "主力共振"
    if "dag" in src:
        return "DAG共振"
    if "round" in src:
        return "轮次选股"
    return tags[:20] if tags else "量价入选"


def main():
    import argparse
    ap = argparse.ArgumentParser(description="选股主表实用列（单一事实源）")
    ap.add_argument("--demo", action="store_true", help="用账本最近一轮演示输出")
    a = ap.parse_args()
    print("COLS(%d): %s" % (len(COLS), " | ".join(COLS)))
    if a.demo:
        import _push_bundle as PB
        h, r = project(PB._latest_ledger())
        print("rows:", len(r))
        for row in r[:3]:
            print(" | ".join(str(x)[:18] for x in row))


if __name__ == "__main__":
    main()
