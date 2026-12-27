# -*- coding: utf-8 -*-
"""统一实盘交易开关（2026-12-21 四周期版，替代原策略子闸）。

用户口径（2026-12-21）：
  - 策略不需要开关：所有策略/算法永远运行、永远参与选股与统计（效果好坏靠统计看）。
  - 只需要四个周期开关：短线 / 中线 / 长线 / 基金。
  - 周期开关只拦「新开仓买单」；止损/解套/反T等减仓卖单由 mode / 手动开关控制具体个股
    （不受周期开关约束）。
  - 非周期策略（共振、高息、抄底、持仓做T、解套、风控）默认打开，不需要映射到周期。
  - TRADE_LIVE 保留为唯一总闸（fail-closed，默认关）；真实报单必须 TRADE_LIVE=1。
  - 原策略子闸 LIVE_STOCK / LIVE_RESONANCE / LIVE_DIVIDEND / LIVE_DIP 已删除。

判定：
  · 周期新开仓买单：should_live_period("short|mid|long|fund")
        = TRADE_LIVE AND 对应周期开关
  · 非周期订单（共振/高息/抄底/做T/解套/风控）：should_live_non_period()
        = TRADE_LIVE（默认打开，无周期映射；具体个股由各自 mode/手动开关控制）
  · should_live(strategy, period) 兼容旧调用方，内部映射到上面两条。

配置：data/live_trade_flags.json（环境变量优先于文件，便于调试；exe UI 写文件）
  {"TRADE_LIVE": false, "LIVE_SHORT": false, "LIVE_MID": false,
   "LIVE_LONG": false, "LIVE_FUND": false}
"""
from __future__ import print_function
import json
import os
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)
try:
    from util import bootstrap as _bootstrap
    ROOT = _bootstrap.repo_root()
except Exception:  # noqa: BLE001
    pass

FLAGS_PATH = os.path.join(ROOT, "data", "live_trade_flags.json")

ENV_TRADE_LIVE = "TRADE_LIVE"
PERIOD_KEYS = ("short", "mid", "long", "fund")
PERIOD_FLAGS = {
    "short": "LIVE_SHORT",
    "mid": "LIVE_MID",
    "long": "LIVE_LONG",
    "fund": "LIVE_FUND",
}
PERIOD_LABELS = {"short": "短线", "mid": "中线", "long": "长线", "fund": "基金"}
_PERIOD_ALIAS = {"短线": "short", "中线": "mid", "长线": "long", "基金": "fund",
                 "short": "short", "mid": "mid", "long": "long", "fund": "fund"}
# 旧策略子闸（已删除；set_flags 会从旧文件清理，不再读取）
LEGACY_FLAGS = ("LIVE_STOCK", "LIVE_RESONANCE", "LIVE_DIVIDEND", "LIVE_DIP")
KNOWN_FLAGS = (ENV_TRADE_LIVE, "CRASH_AUTO_EXIT") + tuple(PERIOD_FLAGS.values())


def _flags():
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
    """写入开关文件（exe UI / CLI 调用）。只接受已知闸名；清理旧策略子闸键。"""
    d = {k: v for k, v in _flags().items() if k in KNOWN_FLAGS}
    for k, v in (patch or {}).items():
        if k in KNOWN_FLAGS:
            d[k] = bool(v) if not isinstance(v, str) else v.strip().lower() in (
                "1", "true", "yes", "on")
    tmp = FLAGS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(tmp, FLAGS_PATH)
    return d


def _norm_period(period):
    p = str(period or "").strip().lower()
    return _PERIOD_ALIAS.get(p) or _PERIOD_ALIAS.get(str(period or "").strip())


def should_live_non_period():
    """非周期订单（共振/高息/抄底/做T/解套/风控）：默认打开，只受总闸约束。"""
    if not _on(ENV_TRADE_LIVE):
        return False, "TRADE_LIVE≠1（实盘总闸未开，当前全模拟）"
    return True, "允许实盘：非周期策略（默认打开，仅受总闸约束）"


def should_live_period(period):
    """四周期新开仓买单：TRADE_LIVE AND 对应周期开关。"""
    p = _norm_period(period)
    if not p:
        return False, "未知周期 %s（应属 short/mid/long/fund）" % (period,)
    if not _on(ENV_TRADE_LIVE):
        return False, "TRADE_LIVE≠1（实盘总闸未开，当前全模拟）"
    flag = PERIOD_FLAGS[p]
    if not _on(flag):
        return False, "%s≠1（%s周期开关未开）" % (flag, PERIOD_LABELS[p])
    return True, "允许实盘：%s周期新开仓（%s=1）" % (PERIOD_LABELS[p], flag)


def should_live(strategy, period=None):
    """兼容旧调用方：周期策略→周期开关；非周期策略/基金→默认打开仅总闸。

    返回 (bool, 原因)。
    """
    s = str(strategy or "").strip().lower()
    p = _norm_period(period) if period is not None else None
    if p:
        return should_live_period(p)
    if s in ("stock", "period", "short", "mid", "long", "periodic"):
        # 未给 period 的 stock 调用无法判定周期 → fail-closed（要求显式周期）
        return False, "缺少周期参数（四周期开关需要 period=short/mid/long/fund）"
    if s == "fund":
        return should_live_period("fund")
    # 共振/高息/抄底/做T/解套/风控等非周期：默认打开（仅总闸）
    return should_live_non_period()


def gateway_name(strategy, period=None):
    return "qmt" if should_live(strategy, period)[0] else "paper"


def source_tag(strategy, period=None, side=None):
    tag = str(strategy or "stock").lower()
    if strategy == "stock" and period:
        tag += "_" + str(period).lower()
    if side:
        tag += "_" + str(side).lower()
    return tag


def status():
    """给 GUI / 诊断用：总闸 + 四周期开关状态快照。"""
    periods = {p: _on(PERIOD_FLAGS[p]) for p in PERIOD_KEYS}
    master = _on(ENV_TRADE_LIVE)
    flags = {k: v for k, v in _flags().items() if k in KNOWN_FLAGS}
    env_over = {n: os.environ.get(n) for n in KNOWN_FLAGS
                if os.environ.get(n) not in (None, "")}
    return {
        "TRADE_LIVE": master,
        "periods": periods,
        "sub": periods,          # 兼容旧字段名（现在是四周期）
        "effective": {p: bool(master and periods[p]) for p in PERIOD_KEYS},
        "effective_non_period": bool(master),
        "flags_file": FLAGS_PATH,
        "flags": flags,
        "legacy_removed": list(LEGACY_FLAGS),
        "env_overrides": env_over,
        "note": ("总闸 TRADE_LIVE + 四周期开关(LIVE_SHORT/LIVE_MID/LIVE_LONG/LIVE_FUND) "
                 "只拦新开仓买单；止损/解套/反T等减仓卖单由个股 mode/手动开关控制；"
                 "非周期策略默认打开（仅受总闸约束）；环境变量优先于数据文件。"),
    }


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="实盘开关（总闸 TRADE_LIVE + 四周期开关）")
    ap.add_argument("--set", nargs="*", default=None,
                    help="设置开关，如 --set TRADE_LIVE=1 LIVE_SHORT=1 LIVE_MID=1")
    ap.add_argument("--off", action="store_true", help="全部关闭（紧急停手）")
    ap.add_argument("--guard-order", nargs=2, metavar=("ACTION", "PARAMS_FILE"),
                    help="APK 远程报单安全护栏：接收并留痕，但不自动下真实单")
    a = ap.parse_args()
    if a.guard_order:
        action, pfile = a.guard_order
        try:
            with open(pfile, encoding="utf-8") as f:
                payload = json.load(f)
            params = (payload or {}).get("params") or {}
        except Exception as e:  # noqa: BLE001
            params = {"_read_error": str(e)}
        print(json.dumps({
            "ok": False,
            "action": action,
            "received_params": params,
            "gate": status().get("effective"),
            "reason": "APK 远程指令已到达 PC 并留痕；真实清仓/加减仓涉及实盘报单，"
                      "须在 PC/exe 逐票确认后执行（安全护栏，禁止手机一键自动报单）",
        }, ensure_ascii=False, indent=2))
        sys.exit(2)
    if a.off:
        set_flags({n: False for n in (ENV_TRADE_LIVE,) + tuple(PERIOD_FLAGS.values())})
    elif a.set:
        patch = {}
        for kv in a.set:
            if "=" in kv:
                k, v = kv.split("=", 1)
                patch[k] = v
        set_flags(patch)
    print(json.dumps(status(), ensure_ascii=False, indent=2))
