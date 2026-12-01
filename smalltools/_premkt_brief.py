#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""早盘策略简报（可复用脚本，2026-09-22）。

## 为什么要有它

原先「早盘简报」是我手工写的一篇 markdown（`data/_premkt_brief_2026-09-22.md`），
**计划任务没法复用**。本脚本把它变成可重复执行的一条命令：

    python smalltools/_premkt_brief.py            # 生成 + 推送
    python smalltools/_premkt_brief.py --dry      # 只生成不推送
    python smalltools/_premkt_brief.py --no-archive

## 数据来源（全部本机实测，不联网不臆造）

- 宏观哨兵    `_macro_sentinel.render_sentinel_lines()` → 美债10Y/30Y、USDJPY、WTI、费半
- WTI 日线    `_macro_sentinel_cache.json` 的 `wti_daily`（算多日涨跌幅）
- 隔夜美股    `_last_scan.json` 的 `us`（按涨幅排序取前若干）
- 板块资金    `_records/_holdings_flow_last.json`（有则带上，没有就略）

## 利好/利空映射（规则式，可审计，非 LLM 生成）

- WTI 5日跌幅 ≤ -5%   → 利好 航空/交运/化工中下游/汽车/消费；利空 石油石化/油服/煤炭
- WTI 5日涨幅 ≥ +5%   → 反向
- 美债10Y ≥ 4.5%      → 利空 高估值成长/黄金/地产
- 费半 ≥ +2%          → 利好 半导体/AI算力链；≤ -2% 反向
- USDJPY ≥ 150        → 人民币承压，利好 出口链/纺织/家电

⚠️ 只做数据解读，不含政治人物/外交/地缘冲突内容。
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

CACHE = os.path.join(HERE, "_macro_sentinel_cache.json")
SCAN = os.path.join(HERE, "_last_scan.json")
ARCHIVE_DIR = os.path.join(ROOT, "docs", "premkt")


def _load_json(p):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _pct(a, b):
    """(b-a)/a 的百分数；数据缺失返回 None。"""
    try:
        a, b = float(a), float(b)
        if not a:
            return None
        return (b - a) / a * 100.0
    except Exception:
        return None


def collect():
    """采集宏观与隔夜数据。字段缺失一律返回 None，不抛异常。"""
    d = {"date": datetime.date.today().strftime("%Y-%m-%d")}

    # ① 宏观哨兵原始行（人可读的一行摘要）
    try:
        import _macro_sentinel as ms
        d["sentinel"] = "\n".join(ms.render_sentinel_lines())
    except Exception as e:  # noqa: BLE001
        d["sentinel"] = "（宏观哨兵不可用：%s）" % e

    cache = _load_json(CACHE)
    y10 = (cache.get("y10") or {}).get("value")
    y30 = (cache.get("y30") or {}).get("value")
    d["y10"], d["y30"] = y10, y30
    d["usdjpy"] = (cache.get("usdjpy") or {}).get("last")
    d["sox_pct"] = (cache.get("sox") or {}).get("pct")

    wti = cache.get("wti") or {}
    daily = cache.get("wti_daily") or {}
    d["wti"] = wti.get("last")
    if daily:
        days = sorted(daily.keys())
        d["wti_last_day"] = days[-1]
        d["wti_5d_pct"] = _pct(daily[days[-6]], daily[days[-1]]) if len(days) >= 6 \
            else _pct(daily[days[0]], daily[days[-1]])
        d["wti_prev"] = daily[days[-2]] if len(days) >= 2 else None

    # ② 隔夜美股（按涨幅前 8）
    scan = _load_json(SCAN)
    us = scan.get("us") or []
    d["us"] = sorted(us, key=lambda x: -(x.get("pct") or 0))[:8]
    return d


def judge(d):
    """规则式利好/利空映射 → (利好列表, 利空列表)。"""
    bull, bear = [], []
    p5 = d.get("wti_5d_pct")
    if p5 is not None:
        if p5 <= -5:
            bull += ["航空/交运（航油占成本 30–40%，弹性最大）",
                     "化工中下游/汽车/消费（原油是原料与成本）"]
            bear += ["石油石化/油服（油价链直接承压）", "煤炭（替代能源同向）"]
        elif p5 >= 5:
            bear += ["航空/交运（燃油成本上行）", "化工中下游"]
            bull += ["石油石化/油服", "煤炭"]

    y10 = d.get("y10")
    if y10 is not None and y10 >= 4.5:
        bear += ["高估值成长/长久期资产（贴现率抬升）", "黄金/贵金属（实际利率高）",
                 "地产/高负债"]

    sox = d.get("sox_pct")
    if sox is not None:
        if sox >= 2:
            bull.append("半导体/AI算力链（费半 %+.2f%%，外盘板块级共振）" % sox)
        elif sox <= -2:
            bear.append("半导体/AI算力链（费半 %+.2f%%，外盘共振向下）" % sox)

    usdjpy = d.get("usdjpy")
    if usdjpy is not None and usdjpy >= 150:
        bull.append("出口链/纺织/家电（USDJPY %.1f，人民币承压利好出口）" % usdjpy)

    # 去重且保序
    def _dedup(xs):
        seen, out = set(), []
        for x in xs:
            if x not in seen:
                seen.add(x)
                out.append(x)
        return out

    return _dedup(bull), _dedup(bear)


def render(d):
    bull, bear = judge(d)
    L = []
    L.append("【宏观（实测）】")
    L.append(d.get("sentinel") or "（无）")
    if d.get("wti") is not None:
        seg = "WTI %.2f" % d["wti"]
        if d.get("wti_5d_pct") is not None:
            seg += "（5日 %+.2f%%）" % d["wti_5d_pct"]
        L.append(seg)
    L.append("美债10Y %s / 30Y %s；USDJPY %s；费半 %s%%"
             % (d.get("y10"), d.get("y30"), d.get("usdjpy"), d.get("sox_pct")))

    if d.get("us"):
        L.append("")
        L.append("【隔夜美股·涨幅前 8】")
        for s in d["us"]:
            L.append("  %-10s %+6.2f%%  %.2f" % (
                (s.get("name") or "")[:10], s.get("pct") or 0, s.get("price") or 0))

    L.append("")
    L.append("【利好方向】")
    L.extend(("  · " + x) for x in bull) if bull else L.append("  · （无明确利好）")
    L.append("【利空方向】")
    L.extend(("  · " + x) for x in bear) if bear else L.append("  · （无明确利空）")

    L.append("")
    L.append("【风险提示】油价下跌须区分供给端（利好下游）还是需求端（利空一切）；"
             "若隔夜外盘科技上涨、风险偏好升，则偏供给因素。单一隔夜情绪可能一日游，"
             "以成交量确认为准。")
    L.append("本文为数据分析，不构成投资建议。")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="早盘策略简报（生成 + 推送 + 归档）")
    ap.add_argument("--dry", action="store_true", help="只生成，不推送")
    ap.add_argument("--no-archive", action="store_true", help="不写归档文件")
    a = ap.parse_args()

    d = collect()
    text = render(d)
    title = "🌅 早盘策略简报 %s" % d["date"]

    print("=" * 60)
    print(title)
    print("=" * 60)
    print(text)
    print("=" * 60)

    if not a.no_archive:
        try:
            os.makedirs(ARCHIVE_DIR, exist_ok=True)
            p = os.path.join(ARCHIVE_DIR, "%s.md" % d["date"])
            with open(p, "w", encoding="utf-8") as f:
                f.write("# %s\n\n%s\n" % (title, text))
            print("归档 -> %s" % p)
        except Exception as e:  # noqa: BLE001
            print("归档失败（不影响推送）: %s" % e)

    if a.dry:
        print("--dry：未推送")
        return 0
    try:
        import push_channel as PC
        # 微信纯文本：去掉 markdown 装饰
        body = re.sub(r"\n{3,}", "\n\n", text.replace("**", "").replace("---", ""))
        ok = PC.push(title, body[:3800], PC.load_notify_cfg(), kind="intel")
        print("推送结果:", ok)
        return 0 if ok else 1
    except Exception as e:  # noqa: BLE001
        print("推送失败: %s: %s" % (type(e).__name__, e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
