# -*- coding: utf-8 -*-
"""PC 侧熔断自动清仓（2026-11-20）——受开关控制，默认关闭。

启用：CRASH_AUTO_EXIT=1。执行前备份 data/_holdings.json，日志落 data/_crash_exit_log.jsonl。
触发：_crash_circuit.state() 返回 clear/halted。当日只清一次（flag 文件）。
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json, os, sys, time, shutil

HERE = TOOLS
if HERE not in sys.path:
    sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
HOLDINGS = os.path.join(ROOT, "data", "_holdings.json")
LOG = os.path.join(ROOT, "data", "_crash_exit_log.jsonl")
REC = os.path.join(ROOT, "data", "_records")


def enabled():
    try:
        from live import live_trade_switch as _LTS 
        return _LTS._on("CRASH_AUTO_EXIT")
    except Exception:
        return os.environ.get("CRASH_AUTO_EXIT", "") in ("1", "on", "true")

def flag_path():
    os.makedirs(REC, exist_ok=True)
    return os.path.join(REC, "_crash_exit_%s.flag" % time.strftime("%Y-%m-%d"))


def log_action(act, detail):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    rec = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "action": act, "detail": detail}
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print("[CrashAutoExit]", act, detail)


def run(crash_state, exclude_bare=None, dry=False):
    """crash_state = _crash_circuit.state()；clear/halted 时清仓。返回 {acted, cleared, reason}。"""
    if not enabled():
        return {"acted": False, "reason": "CRASH_AUTO_EXIT 未开(默认关)"}
    if not (crash_state.get("clear") or crash_state.get("halted")):
        fp = flag_path()
        if os.path.exists(fp):
            os.remove(fp)
        return {"acted": False, "reason": "无熔断"}
    fp = flag_path()
    if os.path.exists(fp):
        return {"acted": False, "reason": "当日已执行过"}
    try:
        data = json.load(open(HOLDINGS, encoding="utf-8"))
    except Exception as e:
        return {"acted": False, "reason": "读持仓失败:%s" % e}
    exclude = set(exclude_bare or [])
    cleared, kept = [], []
    for h in data:
        code = str(h.get("code") or "")
        bare = code[2:] if code[:2].isalpha() else code
        # 兼容 qty / quantity 两种字段名（_holdings.json 实际用 qty）
        qty_field = "qty" if "qty" in h else "quantity"
        qty = float(h.get(qty_field) or 0)
        if qty <= 0:
            continue
        if bare in exclude or h.get("core") or h.get("locked"):
            kept.append(code)
            continue
        h[qty_field] = 0
        h["crash_exit_reason"] = crash_state.get("reason", "")
        h["crash_exit_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        cleared.append(code)
    if not cleared:
        return {"acted": False, "reason": "无可清仓位(全锁定/核心)"}
    if dry:
        log_action("DRY", {"cleared": cleared, "kept": kept})
        return {"acted": False, "cleared": cleared, "reason": "dry-run"}
    bak = HOLDINGS.replace(".json", "_crash_bak_%s.json" % time.strftime("%Y%m%d_%H%M%S"))
    shutil.copyfile(HOLDINGS, bak)
    tmp = HOLDINGS + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, HOLDINGS)
    with open(fp, "w", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S"))
    log_action("CLEAR", {"cleared": cleared, "kept": kept,
                         "backup": os.path.basename(bak), "reason": crash_state.get("reason")})
    return {"acted": True, "cleared": cleared, "kept": kept,
            "backup": bak, "reason": crash_state.get("reason")}
