# -*- coding: utf-8 -*-
"""收盘选股整轮补推（表格正文版，2026-11-06）。

旧实现：`round_pages(scene="盘外选股")` 产出 PNG 长图 / XLSX / CSV，
再逐条 send_image / send_file 发附件 —— 非交易时段被远程 push.round 触发时
会发出「图片 · 盘外选股_*.png」，用户明确「目前非交易时间就不需要盘外选股了」。

现在：
  · 非交易时段（含周末、17:00~08:00）一律跳过，除非 --force；
  · 不再生成/发送 PNG 截图附件，选股表格直接复制到**邮件正文**（HTML table），
    打开邮件一眼就能看到；
  · 结构化选股表来自 _push_bundle.pick_section()（含板块/买卖区间/入选理由），
    整轮正文作为 <pre> 段落附后。
"""
import argparse
import datetime
import json
import os
import sys

import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)      # smalltools/
_ROOT = _os.path.dirname(_TOOLS)      # 仓库根
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
import publish_candidates as pc  # noqa: E402
from push import push_channel as PC # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="收盘选股完整轮（正文表格，非交易时段跳过）")
    ap.add_argument("--file", default=os.path.join(_TOOLS, "_last_publish.json"),
                    help="候选清单 JSON，默认 _last_publish.json")
    ap.add_argument("--dry", action="store_true", help="只打印不推送")
    ap.add_argument("--force", action="store_true", help="绕过非交易时段门控（仅调试）")
    ap.add_argument("--no-pos", action="store_true", help="不推送实仓建议段")
    args = ap.parse_args()

    ok_gate, why = PC.push_gate_ok("盘外选股", "")
    if not args.force and not ok_gate:
        print("[推送门控] 非交易时段不再推送盘外选股（%s）；如需强制补推加 --force" % why)
        return 0

    with open(args.file, encoding="utf-8") as f:
        data = json.load(f)
    cfg = pc.load_notify_cfg()
    cache = pc.load_cache()
    # table_img_dir=None：不生成长图/表格截图，正文仍保留完整可读行
    pages, _imgs = pc.round_pages(
        data, None, cfg,
        old_secids=set(),
        cache=cache,
        pos_advice=not args.no_pos,
        scene="盘外选股",
        file_tag="盘外选股",
        note_offline=None,
        lowbuy_offline=None,
        table_img_dir=None,
    )
    parts = []
    try:
        from push import push_bundle as PB 
        sec = PB.pick_section()
        if sec.get("rows"):
            parts.append({"title": sec.get("title") or "选股表格",
                          "header": sec.get("header") or [],
                          "table_rows": sec.get("rows") or [],
                          "body": sec.get("note") or ""})
    except Exception as e:  # noqa: BLE001
        print("结构化选股表读取失败（不阻塞）:", e)
    for title, content in pages:
        parts.append({"title": title, "body": content})
    title = "📊 选股表格（正文） " + datetime.datetime.now().strftime("%m-%d %H:%M")
    if args.dry:
        print("=" * 40, title)
        for p in parts:
            print("[", p.get("title"), "] table rows:", len(p.get("table_rows") or []))
            print((p.get("body") or "")[:1000])
        return 0
    html = PC.parts_to_html(title, parts)
    ok = bool(PC.push_html_mail(title, html))
    print("PUSH-TABLE[%s] -> %s (%d parts)" % (title, "OK" if ok else "FAIL", len(parts)))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
