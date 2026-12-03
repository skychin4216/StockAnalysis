# -*- coding: utf-8 -*-
"""持仓综合日报：单一邮件出口（2026-11-06 用户口径）。

用户反馈：
  ① 「持仓/板块监控 (table)」下面又拆出纯文本两行 —— 同一只票由
     _check_trim_advice / _check_unwind 两个闸各发一条，且纯文本 CLI 与
     HTML 邮件同源发了两遍。
  ② 「持仓做T定性建议」「持仓做T计划」「持仓做T/解套」三封内容相近、时间相近。
  ③ 「持仓做T/解套」11:35 发两次（push + push_email_mirror 双通道）。

整改：三个触发点只负责「写片段」，本模块按账户 + 按票合并成一张 HTML 表格，
一天按段只发一封邮件（内容签名 + 最小间隔去重），不再发纯文本/邮件镜像。

数据源（全部落盘，跨进程可读）：
  data/_holdings.json              持仓（账户/名称/代码/数量/成本/板块）
  data/hm_monitor_latest.json     监控消息（hm_publish 写，已按票合并）
  data/_holdings_daily_parts.json 三类片段：advice / tplan / unwind
  data/t_plans/*.json             次日做T区间结构化

用法：
  python smalltools/_holdings_daily_mail.py           # 生成并发送（有节流）
  python smalltools/_holdings_daily_mail.py --dry    # 只打印，不发送
  python smalltools/_holdings_daily_mail.py --force  # 绕过时间节流
"""
from __future__ import annotations

import datetime
import glob
import hashlib
import html as _html
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bs_path 
ROOT = _bs_path.ensure_path()
DATA = os.path.join(ROOT, "data")
PARTS = os.path.join(DATA, "_holdings_daily_parts.json")
MONITOR = os.path.join(DATA, "hm_monitor_latest.json")
HOLDINGS = os.path.join(DATA, "_holdings.json")
STATE = os.path.join(DATA, "_holdings_daily_state.json")
LATEST = os.path.join(DATA, "holdings_daily_latest.json")
TPLAN_DIR = os.path.join(DATA, "t_plans")
MIN_SEC = int(os.environ.get("HOLDINGS_DAILY_MIN_SEC") or 3600)

HEADER = ["账户", "名称", "代码", "数量", "成本", "昨收", "低吸", "高抛",
          "振幅%", "做T定性", "仓位建议", "解套", "监控"]


def _load(p, default):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _dump(p, obj):
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        return True
    except OSError:
        return False


def _c6(x):
    return str(x or "").strip()[-6:]


def write_part(key, value):
    """三个触发点写片段（advice / tplan / unwind）。

    value = {"text": 全文, "by_code": {6位码: {"line": 一句话结论}}}
    """
    doc = _load(PARTS, {}) or {}
    if not isinstance(doc, dict):
        doc = {}
    doc[key] = {"at": datetime.datetime.now().isoformat(timespec="seconds"),
                "data": value}
    return _dump(PARTS, doc)


def _accounts():
    try:
        from util import account_labels as AL 
    except ImportError:
        import importlib
        AL = importlib.import_module("smalltools.util.account_labels")
    return AL


def _tplan_rows():
    fs = sorted(glob.glob(os.path.join(TPLAN_DIR, "*.json")))
    if not fs:
        return {}, ""
    doc = _load(fs[-1], {}) or {}
    return (doc.get("plans") or {}), str(doc.get("date") or os.path.basename(fs[-1])[:-5])


def build_rows():
    """按账户 + 按票合并成一张表：同票的监控/定性/计划/解套都落在同一行。"""
    AL = _accounts()
    parts = _load(PARTS, {}) or {}
    plans, plan_date = _tplan_rows()
    mon = _load(MONITOR, {}) or {}
    mon_by_code = {}
    for r in (mon.get("rows") or []):
        if isinstance(r, list) and len(r) >= 4:
            mon_by_code.setdefault(_c6(r[2]), []).append(str(r[3]))
    advice_by = ((parts.get("advice") or {}).get("data") or {}).get("by_code") or {}
    unwind_by = ((parts.get("unwind") or {}).get("data") or {}).get("by_code") or {}

    by_code = {}
    for h in (_load(HOLDINGS, []) or []):
        if not isinstance(h, dict):
            continue
        code = _c6(h.get("code"))
        if code:
            by_code[code] = h
    for secid, p in plans.items():
        if isinstance(p, dict) and not p.get("error"):
            by_code.setdefault(_c6(secid), {"code": _c6(secid),
                                            "name": p.get("name") or ""})
    for r in (mon.get("rows") or []):
        if isinstance(r, list) and len(r) >= 3 and _c6(r[2]):
            by_code.setdefault(_c6(r[2]), {"code": _c6(r[2]), "name": str(r[1] or "")})

    rows = []
    for code, h in by_code.items():
        try:
            acc_lab = AL.label(AL.of_code(code) or h.get("account") or "main")
        except Exception:
            acc_lab = str(h.get("account") or "main")
        p = {}
        for k, v in plans.items():
            if _c6(k) == code and isinstance(v, dict) and not v.get("error"):
                p = v
                break
        buy = p.get("buy_tiers") or []
        sell = p.get("sell_tiers") or []
        adv = p.get("pos_advice") or {}
        a = advice_by.get(code) or {}
        u = unwind_by.get(code) or {}
        # 2026-11-11：即使 parts 里残留旧解套片段，T+0 新仓也不显示「解套/补仓」
        try:
            from screen import hold_age as HA 
            _ok, _gw, _age = HA.unwind_eligible(h)
            if not _ok:
                u = {"line": "🆕 " + _gw}
        except ImportError:
            pass
        rows.append([
            acc_lab,
            str(h.get("name") or p.get("name") or ""),
            code,
            str(h.get("qty") or h.get("quantity") or ""),
            str(h.get("avg") or h.get("avg_buy_price") or ""),
            str(p.get("base") or ""),
            "/".join(str(x) for x in buy[:3]),
            "/".join(str(x) for x in sell[:3]),
            ("{:.2f}".format(float(p["amp_pct"]))) if p.get("amp_pct") is not None else "",
            str(a.get("line") or ""),
            str(adv.get("action_cn") or adv.get("line") or "") if isinstance(adv, dict) else "",
            str(u.get("line") or ""),
            " / ".join(mon_by_code.get(code, [])),
        ])
    rows.sort(key=lambda r: (r[0], r[2]))
    return rows, plan_date, parts


def build_html():
    e = _html.escape
    rows, plan_date, parts = build_rows()
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    out = ['<html><body style="font-family:Consolas,Microsoft YaHei,sans-serif;font-size:13px">']
    out.append('<h2>持仓综合日报 ' + e(now) + '（按账户 · 单表）</h2>')
    out.append('<p>监控 / 做T定性建议 / 做T计划 / 解套 已按账户+按票合并；'
               '同一只票只出现一行，不再分开发多封邮件。</p>')
    # 2026-11-07 用户口径：实测 `_TT_LAST` 定性建议不具方向预测力、
    # `_unwind` 降本信号 f20 胜率 47% 低于基线 49%，两者只作参考 → 浅灰小字弱化；
    # `t_plans` 区间是唯一有审计数据（低吸可成交 78.2% / 高抛 71.7%）的执行依据，保持醒目。
    WEAK = 'color:#8A8A8A;font-size:11px'
    weak_cols = {HEADER.index("做T定性"), HEADER.index("解套"), HEADER.index("监控")}
    out.append('<table border="1" cellspacing="0" cellpadding="4" style="border-collapse:collapse">')
    out.append('<tr>' + ''.join('<th>' + e(x) + '</th>' for x in HEADER) + '</tr>')
    for r in rows:
        cells = []
        for i, x in enumerate(r):
            st = ' style="' + WEAK + '"' if i in weak_cols else ''
            cells.append('<td' + st + '>' + e(str(x)) + '</td>')
        out.append('<tr>' + ''.join(cells) + '</tr>')
    out.append('</table>')
    # 2026-11-24 用户要求：邮件里说明减仓依据（看到"减仓"能知道为什么）
    out.append('<div style="font-size:11px;color:#E65100;margin-top:10px;line-height:1.6">'
               '📌 <b>减仓依据</b>：大盘 BEARISH + 个股接近 60 日高位 / 破位未放量 + 浮亏票基本面弱'
               '（技术位 + 大盘环境双确认；非熔断）。'
               '详见 docs/量化统计与算法手册.md §94</div>')
    tplan_text = str(((parts.get("tplan") or {}).get("data") or {}).get("text") or "")
    if tplan_text:
        out.append('<h3>✅ 做T计划明细（执行依据 · 基准 ' + e(plan_date) + '）</h3>')
        out.append('<pre style="white-space:pre-wrap">' + e(tplan_text) + '</pre>')
    for key, lab in (("advice", "做T定性建议（仅状态描述 · 实测无方向预测力）"),
                     ("unwind", "解套结论（算术方案 · f20 胜率 47% 低于基线 49%）")):
        t = str(((parts.get(key) or {}).get("data") or {}).get("text") or "")
        if t:
            out.append('<h4 style="' + WEAK + '">' + e(lab) + '</h4>')
            out.append('<pre style="white-space:pre-wrap;' + WEAK + '">' + e(t) + '</pre>')
    out.append('</body></html>')
    return "\n".join(out), rows, plan_date


def push_once(tag="", force=False, dry=False, log=print):
    """单一出口：签名 + 最小间隔去重，只发一封 HTML 表格邮件。"""
    import time
    try:
        from push import push_channel as PC 
    except Exception as ex:  # noqa: BLE001
        log("持仓日报：push_channel 不可用 " + repr(ex))
        return False
    htm, rows, plan_date = build_html()
    # 签名只取表格数据，不取 HTML 里的「生成时间」——否则每分钟时间戳都变，
    # 内容完全没变也会在节流窗口过后重发一封。
    sig = hashlib.md5(json.dumps(rows, ensure_ascii=False, sort_keys=True)
                      .encode("utf-8", "ignore")).hexdigest()
    st = _load(STATE, {}) or {}
    now_ts = time.time()
    # 2026-11-24 用户要求：同一天同一 tag 只发一次（跨小时也不重发），除非 force
    _today = datetime.date.today().isoformat()
    if not force and st.get("day") == _today and st.get("tag") == tag:
        log("持仓日报：今日 [%s] 已发过，跳过（按天去重）" % tag)
        return False
    if st.get("sig") == sig:
        log("持仓日报：内容与上封一致，跳过（" + tag + "）")
        return False
    if not force and (now_ts - float(st.get("ts") or 0)) < MIN_SEC:
        log("持仓日报：距上封不足 {} 分钟，跳过（{}）".format(MIN_SEC // 60, tag))
        return False
    # 2026-11-24 用户明确：收盘后【不发持仓日报】，15:10 有专门的「收盘总结」。
    # 持仓日报只在盘中使用，收盘后直接跳过（force=True 手动补发除外）。
    _hour = datetime.datetime.now().hour
    _min = datetime.datetime.now().minute
    if not force and (_hour > 15 or (_hour == 15 and _min >= 10)):
        log("持仓日报：已收盘（%02d:%02d），跳过——收盘总结由 _push_eod_summary 负责" % (_hour, _min))
        return False
    title = "持仓综合日报 " + datetime.date.today().isoformat() + (("（" + tag + "）") if tag else "")
    _dump(LATEST, {"generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
                   "title": title, "plan_date": plan_date,
                   "header": HEADER, "rows": rows})
    if dry:
        log("[dry] 持仓日报：" + title + " / " + str(len(rows)) + " 行")
        return True
    ok = PC.push_html_mail(title, htm)
    log("持仓日报推送：" + ("成功" if ok else "失败/被门控") + "（" + tag + "，" + str(len(rows)) + " 行）")
    if ok:
        _dump(STATE, {"ts": now_ts, "sig": sig, "tag": tag, "day": _today})
    return ok


def main():
    import argparse
    ap = argparse.ArgumentParser(description="持仓综合日报（单封 HTML 表格邮件）")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--tag", default="")
    a = ap.parse_args()
    htm, rows, _ = build_html()
    print("rows:", len(rows), "html chars:", len(htm))
    push_once(tag=a.tag, force=a.force, dry=a.dry)


if __name__ == "__main__":
    main()
