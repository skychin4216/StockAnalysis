# -*- coding: utf-8 -*-
"""监管异动代理标记（2026-12-08 用户方案 A：离线可算，不依赖公告接口）。

## 用途
用户口径：「有一些龙头纯炒作，但经过卡异动之后有可能向上突破」——需要在「股池」和
「股池→埋伏」里把**被监管/异动关注的票**标黄（名称后加黄色 ❗），提示它不是普通票：
买它要接受「随时可能被交易所问询/异动核查」的风险；反过来，卡完异动还能突破的往往是真龙头。

## 判据（代理指标，全部用本地日K，无未来函数）
| 维度 | 阈值 | 说明 |
|---|---|---|
| 涨跌停次数 | 近 5 日 ≥2 次 | 主板 ±9.8% / 创业科创 ±19.8% / ST ±4.8% |
| 单日换手 | 任一日 >15% | snap.turnover（%），缺失则跳过 |
| 5 日振幅 | (最高-最低)/最低 >40% | 爆炒/闪崩特征 |
| 连续异动 | 连涨 ≥3 且近 3 日累计 >+20% | 龙虎榜常客的代理（无榜单数据源） |

任一条命中 → `abnormal=True`，`tags` 列出命中项。

## 产物
`data/picks/_abnormal_flags.json`：{code: {abnormal, tags, date}}，供 PC 推送表/APK 股池与埋伏页读。

用法：
  python smalltools/screen/abnormal_flag.py            # 重算并落盘
  from screen.abnormal_flag import flags_of            # 现算（不落盘）
"""
from __future__ import print_function

import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

OUT = os.path.join(_ROOT, "data", "picks", "_abnormal_flags.json")

LIMIT_MAIN = 9.8
LIMIT_GEM = 19.8
LIMIT_ST = 4.8


def _limit_of(code, name):
    b = str(code)[2:]
    nm = str(name or "")
    if "ST" in nm.upper():
        return LIMIT_ST
    if b.startswith(("300", "301", "688", "689")):
        return LIMIT_GEM
    return LIMIT_MAIN


def _pct(snaps, i):
    if i <= 0:
        return 0.0
    p0 = float(snaps[i - 1].get("close") or 0)
    p1 = float(snaps[i].get("close") or 0)
    return ((p1 / p0 - 1) * 100) if p0 > 0 and p1 > 0 else 0.0


def flags_of(code, snaps, name=""):
    """单只 → (abnormal: bool, tags: list)。"""
    rows = [x for x in (snaps or []) if float(x.get("close") or 0) > 0]
    if len(rows) < 6:
        return False, []
    lim = _limit_of(code, name)
    tags = []
    # ① 近 5 日涨跌停次数
    n_lim = 0
    for i in range(len(rows) - 5, len(rows)):
        if abs(_pct(rows, i)) >= lim - 0.6:
            n_lim += 1
    if n_lim >= 2:
        tags.append("5日%d次涨跌停" % n_lim)
    # ② 单日换手 >15%
    hi_to = 0.0
    for x in rows[-5:]:
        try:
            hi_to = max(hi_to, float(x.get("turnover") or 0))
        except (TypeError, ValueError):
            pass
    if hi_to > 15:
        tags.append("换手%.0f%%" % hi_to)
    # ③ 5 日振幅 >40%
    hi = max(float(x.get("high") or x["close"]) for x in rows[-5:])
    lo = min(float(x.get("low") or x["close"]) for x in rows[-5:])
    if lo > 0 and (hi - lo) / lo * 100 > 40:
        tags.append("5日振幅%.0f%%" % ((hi - lo) / lo * 100))
    # ④ 连涨≥3 且近3日累计>+20%（龙虎榜代理）
    up = 0
    for i in range(len(rows) - 1, 0, -1):
        if _pct(rows, i) > 0:
            up += 1
        else:
            break
    cum3 = (float(rows[-1]["close"]) / float(rows[-4]["close"]) - 1) * 100 \
        if len(rows) >= 4 and float(rows[-4]["close"]) > 0 else 0.0
    if up >= 3 and cum3 > 20:
        tags.append("连涨%d日+%.0f%%" % (up, cum3))
    return (len(tags) > 0), tags


def build(store=None, top=0):
    """全池重算并落盘。top>0 时只算最近活跃的 top 只（默认全池）。"""
    try:
        from kline.kline_store import load_store
        st = store or load_store()
    except Exception as e:  # noqa: BLE001
        print("加载 K 线失败：%s" % e)
        return {}
    out = {}
    for code, ent in (st or {}).items():
        e = ent if isinstance(ent, dict) else {"snaps": ent}
        snaps = e.get("snaps") or []
        if not snaps:
            continue
        ok, tags = flags_of(code, snaps, e.get("name") or "")
        if ok:
            out[code] = {"abnormal": True, "tags": tags,
                         "date": str(snaps[-1].get("date") or "")}
    try:
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump({"ts": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
                       "n": len(out), "items": out}, f, ensure_ascii=False)
    except OSError as e:
        print("写入失败：%s" % e)
    print("异动标记：%d 只 → %s" % (len(out), OUT))
    return out


if __name__ == "__main__":
    build()
