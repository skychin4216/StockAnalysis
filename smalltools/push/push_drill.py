#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""四类推送链路演练（2026-11-07 用户需求）。

按顺序跑一遍守护的四类推送，验证「生成 → 通道 → 账本」全链路：
  ① 盘前推送   `_push_pre_market()`      —— 大盘速览 + 候选表 + 指数图邮件
  ② 盘中选股   `_do_round("am")`         —— 整轮选股 + COS + 统一表 + 做T/解套
  ③ 盘中总结   `_push_lunch_summary()`   —— 上午轮次 + 主线快照 + 持仓
  ④ 收盘总结   `_push_eod_summary()`     —— 当日汇总 + 持仓回顾 + 纪律

非交易日（周六/盘后）默认被 `push_channel.push_gate_ok` 拦住，演练时进程内设
`PUSH_DEBUG=1` 放行；每步异常时降级为一条同类摘要推送，保证四类都有实发记录。
结果写 `data/_stats/push_drill_YYYYMMDD.json`。

用法：
  python smalltools/push/push_drill.py --dry      # 只预演不发送
  python smalltools/push/push_drill.py --push     # 真实推送四类
  python smalltools/push/push_drill.py --push --no-round   # 跳过耗时的整轮选股
"""
import argparse
import datetime as dt
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

STEPS = ["盘前推送", "盘中选股", "盘中总结", "收盘总结"]


def _fallback(cfg, name, err):
    """某类真实函数失败时，仍发一条同类演练摘要，保证链路可观测。"""
    try:
        from push import push_channel 
        text = ("【推送链路演练·%s】%s\n"
                "真实生成函数失败：%s\n"
                "时间：%s\n（本条为降级摘要，仅用于验证推送通道连通性）"
                % (name, dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                   str(err)[:200], dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        ok = push_channel.push("🧪 演练·" + name, text, cfg, relay=False)
        return bool(ok), "fallback"
    except Exception as e:  # noqa: BLE001
        return False, "fallback_failed:" + str(e)[:120]


def run(push=True, skip_round=False):
    os.environ["PUSH_DEBUG"] = "1"   # 非交易日演练放行推送门控
    import publish_candidates as pc
    dry = not push
    cfg = pc.load_notify_cfg() if push else None
    results = []
    for name in STEPS:
        if name == "盘中选股" and skip_round:
            results.append({"name": name, "status": "skipped"})
            print("[%s] 跳过（--no-round）" % name)
            continue
        t0 = time.time()
        status, detail = "ok", ""
        try:
            if name == "盘前推送":
                ok = pc._push_pre_market(dry, log=print)
            elif name == "盘中选股":
                # 返回 None，靠异常判定；整轮内部自带 finally 标记轮次
                pc._do_round("am", dry, use_ctx=False, log=print)
                ok = True
            elif name == "盘中总结":
                ok = pc._push_lunch_summary(dry, use_ctx=False, log=print)
            else:
                ok = pc._push_eod_summary(dry, use_ctx=False, log=print)
            if ok is False:
                status = "function_returned_false"
        except Exception as e:  # noqa: BLE001
            status = "error"
            detail = "%s: %s" % (type(e).__name__, e)
            traceback.print_exc()
        if push and status != "ok":
            ok2, how = _fallback(cfg, name, detail or status)
            status = "fallback_ok" if ok2 else "fallback_failed"
            detail = (detail + " | " + how).strip(" |")
        rec = {"name": name, "status": status, "elapsed_s": round(time.time() - t0, 1),
               "detail": detail[:400]}
        results.append(rec)
        print("[%s] %s %.1fs %s" % (name, status, rec["elapsed_s"], rec["detail"][:120]))

    out = os.path.join(ROOT, "data", "_stats",
                       "push_drill_%s.json" % dt.date.today().strftime("%Y%m%d"))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                   "pushed": bool(push), "steps": results}, f, ensure_ascii=False, indent=2)
    print("演练结果已写出", os.path.relpath(out, ROOT))
    return results


def main():
    ap = argparse.ArgumentParser(description="四类推送链路演练")
    ap.add_argument("--dry", action="store_true", help="只预演不发送")
    ap.add_argument("--push", action="store_true", help="真实推送")
    ap.add_argument("--no-round", action="store_true", help="跳过耗时的整轮选股")
    a = ap.parse_args()
    run(push=bool(a.push and not a.dry), skip_round=a.no_round)
    return 0


if __name__ == "__main__":
    sys.exit(main())
