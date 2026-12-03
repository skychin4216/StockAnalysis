# -*- coding: utf-8 -*-
"""用户点名的「近期热点关注」清单（2026-10-25）。

## 为什么需要
选股链只读 `data/kline_store.json` + 板块动量 + 事件库，**用户在对话里告知的热点题材
（物理AI / SoC / 端侧AI / AI 应用 …）没有任何落库通道** → 算法完全不知道你关注什么，
自然一路选不到（曾出现：影石创新/税友股份连宇宙都不在，鼎捷数智在池内但熊市候选源只给
「防守高息」的银行/石油/电力）。

本模块提供「口述热点 → 结构化清单」的唯一入口：记录下来后可被
  · 选股候选补充（后续接线）
  · 推送里的「🔥 热点关注」卡片
  · APK 同步（随云端数据包下发）
消费，并自动按 `until` 到期失效。

## 数据文件
`data/_hot_focus.json`
    {"updated": "...", "items": [
        {"code": "sh688775", "name": "影石创新", "theme": "物理AI/端侧AI",
         "reason": "用户 2026-10-25 点名", "added": "2026-10-25", "until": "2026-11-30"}]}

## 用法
    python smalltools/screen/hot_focus.py list
    python smalltools/screen/hot_focus.py add 688775 603171 --theme "物理AI/端侧AI" --until 2026-12-31
    python smalltools/screen/hot_focus.py add 300378 --theme "AI应用" --reason "用户在 workbuddy 点名"
    python smalltools/screen/hot_focus.py expire          # 只清理过期项
"""
import argparse
import datetime
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

FILE = os.path.join(ROOT, "data", "_hot_focus.json")
DEFAULT_KEEP_DAYS = 60


def full_code(code):
    c = str(code or "").strip()
    if c[:2].lower() in ("sh", "sz", "bj"):
        return c
    if len(c) == 6 and c.isdigit():
        return ("sh" if c[0] in "56" else ("bj" if c[0] in "48" else "sz")) + c
    return c


def load():
    if not os.path.exists(FILE):
        return {"updated": "", "items": []}
    try:
        with open(FILE, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, list):
            return {"updated": "", "items": d}
        d.setdefault("items", [])
        return d
    except Exception:                                   # noqa: BLE001
        return {"updated": "", "items": []}


def save(d):
    d["updated"] = datetime.date.today().isoformat()
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    with open(FILE, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)


def active(d=None):
    """未过期的关注项（until 为空视为长期）。"""
    d = d or load()
    today = datetime.date.today().isoformat()
    return [it for it in d.get("items", [])
            if not it.get("until") or str(it["until"]) >= today]


def add(codes, theme="", reason="", until=None, keep_days=DEFAULT_KEEP_DAYS):
    from kline.kline_store import load_store
    try:
        store = load_store()
    except Exception:                                   # noqa: BLE001
        store = {}
    d = load()
    by_code = {it.get("code"): it for it in d["items"]}
    until = until or (datetime.date.today()
                      + datetime.timedelta(days=keep_days)).isoformat()
    out = []
    for raw in codes:
        code = full_code(raw)
        if not code:
            continue
        name = (store.get(code) or {}).get("name") or code
        in_store = code in store
        by_code[code] = {
            "code": code, "name": name, "theme": theme or (by_code.get(code) or {}).get("theme", ""),
            "reason": reason or "用户点名", "added": datetime.date.today().isoformat(),
            "until": until, "in_kline_store": in_store,
        }
        out.append((code, name, in_store))
    d["items"] = list(by_code.values())
    save(d)
    return out


def expire():
    d = load()
    before = len(d["items"])
    d["items"] = active(d)
    save(d)
    return before, len(d["items"])


def main():
    ap = argparse.ArgumentParser(description="近期热点关注清单")
    ap.add_argument("cmd", nargs="?", default="list", choices=["list", "add", "expire"])
    ap.add_argument("codes", nargs="*")
    ap.add_argument("--theme", default="")
    ap.add_argument("--reason", default="")
    ap.add_argument("--until", default=None)
    ap.add_argument("--keep-days", type=int, default=DEFAULT_KEEP_DAYS)
    a = ap.parse_args()
    if a.cmd == "add":
        if not a.codes:
            print("用法: add <代码...> --theme X [--reason Y] [--until YYYY-MM-DD]")
            return 2
        rows = add(a.codes, a.theme, a.reason, a.until, a.keep_days)
        for code, name, in_store in rows:
            flag = "" if in_store else "  ⚠️ 不在 kline_store（先 python smalltools/kline/kline_add_codes.py %s）" % code
            print("+ %s %s%s" % (code, name, flag))
        print("→", FILE)
        return 0
    if a.cmd == "expire":
        b, af = expire()
        print("清理过期: %d → %d" % (b, af))
        return 0
    items = active()
    if not items:
        print("（清单为空）")
        return 0
    print("%-9s %-8s %-16s %-12s %s" % ("代码", "名称", "题材", "到期", "在库"))
    for it in items:
        print("%-9s %-8s %-16s %-12s %s" % (
            it.get("code"), it.get("name"), (it.get("theme") or "")[:14],
            it.get("until") or "长期", "✓" if it.get("in_kline_store") else "✗"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
