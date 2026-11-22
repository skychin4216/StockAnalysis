# -*- coding: utf-8 -*-
"""统一实盘交易开关（2026-11-18，券商 API 接入准备）——三周期选股 + 基金 + 共振买卖单一来源。

背景：明天接入券商 API。当前所有买卖都是模拟（PaperGateway / APK VIRTUAL），
必须先把「能不能真买真卖」收口到**一个开关**，避免三周期/基金/共振各自判断导致误下单。

设计（fail-closed，默认全关）：
  - 真下单必须同时满足 2 个条件（2026-11-19 两总闸合一）：
      1) 全局总闸 TRADE_LIVE=1（底层 _trade_gateway 双闸，全仓库唯一总闸）
      2) 对应策略子闸 =1（LIVE_STOCK / LIVE_FUND / LIVE_RESONANCE…，默认 0）
  - LIVE_TRADING 旧总闸已彻底移除（不留别名）；旧配置里若还有该键，set_flags/status 会清理/不展示。
  - 子闸可多个同时开（共振 + 三周期 + 基金并行），不是三选一。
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
ENV_TRADE_LIVE = "TRADE_LIVE"        # 全局唯一总闸（_trade_gateway 既有，全仓库直接读它）
# 2026-11-20：QMT 客户端「模拟模式」桥接验证专用闸（独立于 TRADE_LIVE）。
#   仅当 QMT 运行在模拟模式(编辑器模拟按钮)时可用；让 exe 签发 live 指令走 passorder→QMT模拟撮合，
#   不碰真钱。用前必须确认 QMT 停在模拟模式，否则 passorder 会打实盘账号!
ENV_QMT_SIM_BRIDGE = "QMT_SIM_BRIDGE"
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
    """写入开关文件（供 CLI / exe UI 调用）。只接受已知闸名，值 True/False。

    2026-11-19：旧 LIVE_TRADING 键一律剔除（不留别名），避免历史配置复活已删除概念。
    """
    d = {k: v for k, v in _flags().items() if k != "LIVE_TRADING"}
    known = {ENV_TRADE_LIVE, ENV_QMT_SIM_BRIDGE, "CRASH_AUTO_EXIT"} | set(ENV_SUB.values())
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
    """返回 (可否真下单: bool, 原因: str)。fail-closed。

    2026-11-19 用户口径「TRADE_LIVE 和 LIVE_TRADING 合成一个，不留别名」：
      唯一总闸 = TRADE_LIVE（底层 _trade_gateway 45 处直接读它，不能改名）；
      LIVE_TRADING 已彻底删除（ENV_MASTER 常量都不存在）。
    判定 = 总闸(TRADE_LIVE) AND 该策略子闸(LIVE_RESONANCE / LIVE_STOCK / LIVE_FUND …)。
    子闸是「每个策略各自能否真下单」，可多个同时开（共振+三周期+基金并行），
    不是「三选一用哪个策略」。
    """
    s = (strategy or "stock").strip().lower()
    if s not in ENV_SUB:
        return False, "未知策略 %s（应属 %s）" % (s, ",".join(STRATEGIES))
    if not _on(ENV_TRADE_LIVE):
        return False, "TRADE_LIVE≠1（实盘总闸未开，当前全模拟）"
    sub = ENV_SUB[s]
    if not _on(sub):
        return False, "%s≠1（%s 子闸未开）" % (sub, s)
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
        "QMT_SIM_BRIDGE": _on(ENV_QMT_SIM_BRIDGE),
        "CRASH_AUTO_EXIT": os.environ.get("CRASH_AUTO_EXIT", "") in ("1", "on", "true"),
        "sub": {s: _on(v) for s, v in ENV_SUB.items()},
        "effective": {s: should_live(s)[0] for s in STRATEGIES},
        "flags_file": FLAGS_PATH,
        "flags": {k: v for k, v in _flags().items() if k != "LIVE_TRADING"},
        "env_overrides": {n: os.environ.get(n) for n in
                          (ENV_TRADE_LIVE,) + tuple(ENV_SUB.values())
                          if os.environ.get(n)},
        "note": "总闸 TRADE_LIVE AND 策略子闸(LIVE_RESONANCE/LIVE_STOCK/LIVE_FUND…) 才真下单；"
                "LIVE_TRADING 已删除；环境变量优先于 data/_live_trade_flags.json；"
                "APK 永远 VIRTUAL，真单经 COS 中继回 PC 落地。",
    }


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="实盘开关（fail-closed）：总闸 TRADE_LIVE + 策略子闸")
    ap.add_argument("--set", nargs="*", default=None,
                    help="设置开关，如 --set TRADE_LIVE=1 LIVE_RESONANCE=1 LIVE_STOCK=1 LIVE_FUND=1")
    ap.add_argument("--off", action="store_true", help="全部关闭（紧急停手）")
    a = ap.parse_args()
    if a.off:
        set_flags({n: False for n in (ENV_TRADE_LIVE,) + tuple(ENV_SUB.values())})
    elif a.set:
        patch = {}
        for kv in a.set:
            if "=" in kv:
                k, v = kv.split("=", 1)
                patch[k] = v
        set_flags(patch)
    print(json.dumps(status(), ensure_ascii=False, indent=2))
