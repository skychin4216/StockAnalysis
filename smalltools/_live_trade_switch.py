# -*- coding: utf-8 -*-
"""统一实盘交易开关（2026-11-18，券商 API 接入准备）——三周期选股 + 基金 + 共振买卖单一来源。

背景：明天接入券商 API。当前所有买卖都是模拟（PaperGateway / APK VIRTUAL），
必须先把「能不能真买真卖」收口到**一个开关**，避免三周期/基金/共振各自判断导致误下单。

设计（fail-closed，默认全关）：
  - 真下单必须同时满足 3 个条件：
      1) 全局总闸 TRADE_LIVE=1（沿用 _trade_gateway 双闸，不重复造轮子）
      2) 本模块 LIVE_TRADING=1（新增总开关，默认 0 = 全模拟）
      3) 对应策略子开关 =1（LIVE_STOCK / LIVE_FUND / LIVE_RESONANCE，默认 0）
  - 任一不满足 → 返回 (False, 原因)，调用方必须走 PaperGateway（模拟）。
  - 所有真单打 source 标签（periodic_short/mid/long、fund、resonance_buy/sell），
    落 data/_trade_orders.jsonl 的 reason 字段，便于事后归因。

与 PC `_trade_gateway.build()` / APK `TradingApi.get(VIRTUAL)` 的关系：
  - PC：调用方先问 `should_live("stock")`，True 才 `tg.build("qmt", dry_run=False)`；
  - APK：永远 VIRTUAL（真单经 COS 中继回 PC 网关落地，APK 不直连券商）。

用法：
  from _live_trade_switch import should_live, gateway_name, source_tag
  live, reason = should_live("stock", period="short")
  gw = build("qmt" if live else "paper", dry_run=not live)
"""
from __future__ import print_function
import json
import os

FLAGS_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "data", "_live_trade_flags.json")

# 策略来源枚举
STRATEGIES = ("stock", "fund", "resonance", "dividend", "dip")
PERIODS = ("short", "mid", "long")

# 环境变量名（全部默认 0 = 模拟）
ENV_MASTER = "LIVE_TRADING"          # 本模块总闸
ENV_TRADE_LIVE = "TRADE_LIVE"        # _trade_gateway 既有总闸
ENV_SUB = {
    "stock": "LIVE_STOCK",
    "fund": "LIVE_FUND",
    "resonance": "LIVE_RESONANCE",
    "dividend": "LIVE_DIVIDEND",
    "dip": "LIVE_DIP",
}


def _flags():
    """读取本地开关文件（2026-11-19）：环境变量优先，文件作便捷覆盖。"""
    try:
        with open(FLAGS_PATH, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _on(name):
    env = os.environ.get(name)
    if env is not None and str(env).strip() != "":
        return str(env).strip().lower() in ("1", "true", "yes", "on")
    v = _flags().get(name, False)
    return v is True or (isinstance(v, (int, float)) and v == 1) or (
        isinstance(v, str) and v.strip().lower() in ("1", "true", "yes", "on"))


def set_flags(patch):
    """写入开关文件（供 CLI / exe UI 调用）。只接受已知闸名，值 True/False。"""
    d = _flags()
    known = {ENV_MASTER, ENV_TRADE_LIVE} | set(ENV_SUB.values())
    for k, v in (patch or {}).items():
        if k in known:
            d[k] = bool(v) if not isinstance(v, str) else v.strip().lower() in (
                "1", "true", "yes", "on")
    tmp = FLAGS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(tmp, FLAGS_PATH)
    return d


def should_live(strategy, period=None):
    """返回 (可否真下单: bool, 原因: str)。任何一闸未开都返回 False（fail-closed）。"""
    s = (strategy or "stock").strip().lower()
    if s not in ENV_SUB:
        return False, "未知策略 %s（应属 %s）" % (s, ",".join(STRATEGIES))
    if not _on(ENV_TRADE_LIVE):
        return False, "TRADE_LIVE≠1（_trade_gateway 全局总闸未开）"
    if not _on(ENV_MASTER):
        return False, "LIVE_TRADING≠1（实盘总闸未开，当前全模拟）"
    sub = ENV_SUB[s]
    if not _on(sub):
        return False, "%s≠1（%s 子开关未开）" % (sub, s)
    if period is not None and s == "stock":
        pp = (period or "").strip().lower()
        if pp not in PERIODS:
            return False, "未知周期 %s（应属 %s）" % (pp, ",".join(PERIODS))
    return True, "允许实盘：%s%s" % (s, ("/" + period) if period else "")


def gateway_name(strategy, period=None):
    """给 _trade_gateway.build() 用的网关名：允许实盘→qmt，否则→paper。"""
    return "qmt" if should_live(strategy, period)[0] else "paper"


def source_tag(strategy, period=None, side=None):
    """订单来源标签（写进 reason，便于归因统计）。"""
    tag = str(strategy or "stock").lower()
    if strategy == "stock" and period:
        tag += "_" + str(period).lower()
    if side:
        tag += "_" + str(side).lower()
    return tag


def status():
    """给 GUI / 诊断用：当前所有闸的状态快照。"""
    return {
        "TRADE_LIVE": _on(ENV_TRADE_LIVE),
        "LIVE_TRADING": _on(ENV_MASTER),
        "sub": {s: _on(v) for s, v in ENV_SUB.items()},
        "effective": {s: should_live(s)[0] for s in STRATEGIES},
        "flags_file": FLAGS_PATH,
        "flags": _flags(),
        "env_overrides": {n: os.environ.get(n) for n in (
            ENV_TRADE_LIVE, ENV_MASTER) + tuple(ENV_SUB.values())
            if os.environ.get(n)},
        "note": "三闸全开才真下单；环境变量优先，其次 data/_live_trade_flags.json；"
                "APK 永远 VIRTUAL，真单经 COS 中继回 PC 落地。",
    }


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="实盘三闸开关（fail-closed）")
    ap.add_argument("--set", nargs="*", default=None,
                    help="设置开关，如 --set TRADE_LIVE=1 LIVE_TRADING=1 LIVE_RESONANCE=1")
    ap.add_argument("--off", action="store_true", help="全部关闭（紧急停手）")
    a = ap.parse_args()
    if a.off:
        set_flags({n: False for n in (ENV_TRADE_LIVE, ENV_MASTER) + tuple(ENV_SUB.values())})
    elif a.set:
        patch = {}
        for kv in a.set:
            if "=" in kv:
                k, v = kv.split("=", 1)
                patch[k] = v
        set_flags(patch)
    print(json.dumps(status(), ensure_ascii=False, indent=2))
