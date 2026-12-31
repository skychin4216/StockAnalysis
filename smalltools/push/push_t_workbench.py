# -*- coding: utf-8 -*-
"""把「做T / 解套 / 波段」逐只操作结论推送到 PC 通知页（2026-12-28）。

复用 data/notify_history.jsonl（push_channel._record_notify），kind=tt/un/swing，
exe「持仓 → 通知」页的分类筛选即可按 做T/解套/波段 查看、搜索、按日期分组与删除统计。
只给简洁定性建议，不堆砌区间与回溯拟合数字。

用法：
  python smalltools/push/push_t_workbench.py                 # 推送全部三类
  python smalltools/push/push_t_workbench.py --mode tt       # 只推做T
  python smalltools/push/push_t_workbench.py --dry           # 只打印不写盘
"""
from __future__ import print_function
import argparse
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from trade import trade_params as TP  # noqa: E402
from push import push_channel as PC  # noqa: E402

_LABEL = {"tt": "做T", "un": "解套", "swing": "波段"}


def _qualitative(r, mode):
    """逐只简洁定性建议，不堆砌区间/回溯数字（用户偏好）。"""
    try:
        pnl = float(r.get("pnl") or 0)
    except (TypeError, ValueError):
        pnl = 0.0
    try:
        amp = float(r.get("amp") or 0)
    except (TypeError, ValueError):
        amp = 0.0
    if not r.get("cur") or r.get("rt_error"):
        return "无实时价，先补行情再判断"
    if mode == "un":
        if pnl <= -8:
            return "浮亏较深，不盲目摊平，等反弹至成本附近分批减"
        if pnl >= 8:
            return "已有浮盈，逐步上移止盈、留底仓"
        return "接近成本，按振幅择反弹分批降低仓位" if amp >= 4 else "振幅偏窄，先观察不急于动作"
    if mode == "swing":
        if pnl <= -8:
            return "弱势未扭转，等站上均线再考虑加仓"
        if pnl >= 8:
            return "趋势有收益，放量滞涨时分批兑现"
        return "振幅尚可，等方向确认再顺势持有" if amp >= 4 else "波动不足，波段空间有限，维持观察"
    # tt
    if pnl <= -8:
        return "深套票不宜做T加仓，先控仓、只在明显冲高时减"
    if pnl >= 8:
        return "高位只做高抛、不追买回，防卖飞留底仓"
    if amp >= 5:
        return "振幅够，适合区间高抛低吸，不追涨杀跌"
    if amp >= 4:
        return "振幅中等，轻仓做T、日内了结不隔夜"
    return "振幅偏窄，做T空间小，不勉强下单"


def build_texts():
    """返回 {mode: (title, content)}，仅含逐只定性操作建议。

    持仓未设 tt/un/swing 模式时回落全量持仓做通用定性提示，并在标题标注，
    避免通知页三类长期空空如也（用户要求「做T/解套/波段参考通知推送文本」）。
    """
    store = TP.load_store_slim(TP.needed_codes())
    out = {}
    for mode in ("tt", "un", "swing"):
        rows = [r for r in TP.build_rows(True, store, mode) if r.get("kind") == "row"]
        fallback = False
        if not rows:
            rows = [r for r in TP.build_rows(False, store, None) if r.get("kind") == "row"]
            fallback = True
        if not rows:
            continue
        lines = ["%s %s：%s" % (r.get("name") or r.get("code"), r.get("code"),
                              _qualitative(r, mode)) for r in rows]
        title = "%s · 逐只操作建议（%d 只%s）" % (
            _LABEL[mode], len(rows), " · 未设模式，按通用口径" if fallback else "")
        out[mode] = (title, "\n".join(lines))
    return out


def push_all(modes=("tt", "un", "swing"), dry=False):
    texts = build_texts()
    done = []
    for m in modes:
        if m not in texts:
            continue
        title, content = texts[m]
        if dry:
            print("[DRY] %s\n%s" % (title, content))
            continue
        try:
            PC._record_notify(title, content, m)
            print("[OK] %s → notify_history.jsonl (kind=%s)" % (title, m))
            done.append(m)
        except Exception as e:  # noqa: BLE001
            print("[FAIL] %s: %s" % (m, e))
    return done


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="做T/解套/波段结论推送到 PC 通知页")
    ap.add_argument("--mode", choices=("tt", "un", "swing", "all"), default="all")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    modes = ("tt", "un", "swing") if a.mode == "all" else (a.mode,)
    push_all(modes=modes, dry=a.dry)
