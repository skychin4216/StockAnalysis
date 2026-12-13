# -*- coding: utf-8 -*-
"""消息等级 S/A/B/C（2026-12-13 用户口径「行情里的消息总结成等级」）。

单一事实源：本文件 `grade_of()` ↔ APK `news/NewsGrade.kt::of()`，**判据必须两处同改**。

打分 = 入库强度 impact_strength + 可执行性（明确个股 / 板块 / 标签数 / 关键事件词）
       + 来源权威度 + 时效衰减；分档 S≥88 / A≥72 / B≥55 / C<55。

用法：
    python -m smalltools.news.news_grade            # 对 data/daily_macro_news.json 打一遍看看
    python -m smalltools.news.news_grade --json     # 输出 JSON
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

HARD_KEYS = [
    "降准", "降息", "加息", "涨停", "跌停", "重组", "并购", "退市", "暴雷", "违约",
    "业绩预增", "业绩预亏", "停产", "复产", "制裁", "关税", "出口管制", "重大合同",
    "中标", "回购", "增持", "减持", "停牌", "复牌", "突发", "重磅",
]
AUTH_SOURCES = [
    "xinhua", "新华", "eastmoney", "东财", "tonghuashun", "同花顺", "cninfo", "巨潮",
    "wsj", "华尔街见闻", "reuters", "路透", "bloomberg", "彭博", "fed", "美联储",
]


def _tags(tags) -> list[str]:
    if isinstance(tags, (list, tuple)):
        return [str(t).strip() for t in tags if str(t).strip()]
    return [t.strip() for t in str(tags or "").split(",") if t.strip()]


def score_of(n: dict, today: datetime.date | None = None) -> int:
    today = today or datetime.date.today()
    s = int(n.get("impact_strength") or n.get("impactStrength") or 50)
    s = max(0, min(100, s))
    if str(n.get("stock_code") or n.get("stockCode") or "").strip():
        s += 8
    if str(n.get("sector") or "").strip():
        s += 4
    if len(_tags(n.get("tags"))) >= 3:
        s += 3
    title = str(n.get("title") or "")
    s += min(18, sum(1 for k in HARD_KEYS if k in title) * 6)
    src = (str(n.get("source") or "") + " " + str(n.get("source_url") or n.get("sourceUrl") or "")).lower()
    if any(a in src for a in AUTH_SOURCES):
        s += 5
    age = 0
    ds = str(n.get("news_date") or n.get("newsDate") or "")[:10]
    try:
        age = (today - datetime.date.fromisoformat(ds)).days
    except Exception:
        age = 0
    if age <= 0:
        s += 4
    elif age == 1:
        s += 3
    elif age <= 3:
        s += 0
    elif age <= 7:
        s -= 5
    else:
        s -= 12
    return max(0, min(100, s))


def grade_of(n: dict, today: datetime.date | None = None) -> dict:
    score = score_of(n, today)
    if score >= 88:
        level, label = "S", "重大"
    elif score >= 72:
        level, label = "A", "重要"
    elif score >= 55:
        level, label = "B", "一般"
    else:
        level, label = "C", "参考"
    title = str(n.get("title") or "")
    reason = ["强度%d" % int(n.get("impact_strength") or n.get("impactStrength") or 50)]
    if str(n.get("stock_code") or n.get("stockCode") or "").strip():
        reason.append("明确个股")
    if str(n.get("sector") or "").strip():
        reason.append("板块" + str(n.get("sector")))
    hits = [k for k in HARD_KEYS if k in title][:2]
    if hits:
        reason.append("关键词" + "/".join(hits))
    return {"level": level, "label": label, "score": score, "reason": " · ".join(reason)}


def prefix(n: dict) -> str:
    """推送正文用的前缀：`【S·重大】`。"""
    g = grade_of(n)
    return "【%s·%s】" % (g["level"], g["label"])


def _load_news() -> list[dict]:
    path = os.path.join(ROOT, "data", "daily_macro_news.json")
    if not os.path.exists(path):
        return []
    raw = json.load(open(path, encoding="utf-8"))
    if isinstance(raw, dict):
        for k in ("items", "news", "rows", "list", "events"):
            if isinstance(raw.get(k), list):
                rows = raw[k]
                # 兼容宏观事件条目：name/note/sectors → title/content/sector
                out = []
                for r in rows:
                    if isinstance(r, dict):
                        r = dict(r)
                        if "title" not in r and r.get("name"):
                            r["title"] = r["name"]
                        if "content" not in r and r.get("note"):
                            r["content"] = r["note"]
                        if not r.get("sector") and isinstance(r.get("sectors"), dict):
                            r["sector"] = "、".join(list(r["sectors"])[:2])
                        out.append(r)
                return out
        return []
    return raw if isinstance(raw, list) else []


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--limit", type=int, default=20)
    args = ap.parse_args()
    rows = _load_news()[: args.limit]
    out = []
    for r in rows:
        g = grade_of(r)
        g["title"] = str(r.get("title") or "")[:60]
        out.append(g)
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return
    if not rows:
        print("data/daily_macro_news.json 无数据")
        return
    hist = {}
    for g in out:
        hist[g["level"]] = hist.get(g["level"], 0) + 1
    print("等级分布:", " ".join("%s=%d" % (k, hist.get(k, 0)) for k in "SABC"))
    for g in out:
        print("%s %3d  %s  | %s" % (g["level"], g["score"], g["title"], g["reason"]))


if __name__ == "__main__":
    main()
