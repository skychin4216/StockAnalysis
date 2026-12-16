# -*- coding: utf-8 -*-
"""QMT 通道**全局单一事实源**（2026-12-16）。

## 为什么需要这个模块

此前「QMT 能不能用」在仓库里有 6 套各自为政的判据：

| 位置 | 判据 | 回答的问题 |
|---|---|---|
| `core/broker_api/qmt.py::probe` | import + QMT_PATH + QMT_ACCOUNT | 能不能构造网关 |
| `core/broker_api/xtquant_full.py::probe` | import xtdata/xttrader | SDK 模块在不在 |
| `smalltools/qmt/qmt_status.py::collect` | 桥接文件 mtime / 心跳 | 文件桥健不健康 |
| `smalltools/qmt/qmt_inner_config.py::live_token` | 写单闸（live switch） | 允不允许写单 |
| `core/data_source.py::_effective_data_source` | `DATA_SOURCE` 档位 | 日线读哪路 |
| `core/trading/broker_adapter.py::ready` | dry_run + TRADE_LIVE + import | 允不允许试真单 |

导致两个实际后果：
1. 界面上「无法连接 xtquant 服务」到处刷，但**实际有可用通道**（文件桥），
   用户以为整套 QMT 坏了；
2. 每个调用点各自判断、各自抛错，谁先谁后不确定（`trade_gateway.place()`
   会在 `dry_run=True` 时也无条件去连 xttrader → 明明是模拟单也报连接失败）。

## 本模块的口径

把「QMT 可用」拆成**三层互不冒充**的能力，一次探测、全局复用：

| 层 | 能力 | 判定方式 |
|---|---|---|
| `bridge` | **文件桥**（默认通道） | 桥接目录存在 + 心跳新鲜（`live_heartbeat.json` ≤ TTL） |
| `data` | xtdata **只读行情** | `xtdata.connect()` 成功（真连一次，失败即缓存，不反复重连） |
| `trade` | xttrader **实盘交易** | `XtQuantTrader.connect()` 返回 0（需 xtquantservice） |

**关键实测结论（2026-12-16）**：
- 本机 QMT 客户端 `XtItClient` 监听 **58600**，该端口是**行情/研究**服务
  （`IPythonApiClient`），`xtdata.get_data_dir()` 能通；
- 但**没有** `XtQuantServer` 进程 → xtquantservice 未启用 →
  `XtQuantTrader.connect()` 返回 **-1** → **实盘交易通道不可用**；
- 因此下单/撤单**必须走文件桥**（`orders.json` / `cancel_orders.json`），
  这也是 QMT 内置策略唯一支持的执行方式。

## 用法

    from core.broker_api.qmt_channels import qmt_channels, channel_status
    ch = qmt_channels()          # 进程内缓存，探测一次
    if ch.trade_ok:  ...         # 直连实盘（当前本机为 False）
    else:            ...         # 走文件桥

    python -m core.broker_api.qmt_channels            # 打印三层能力
    python -m core.broker_api.qmt_channels --reset    # 清缓存重探
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _p in (_ROOT, os.path.join(_ROOT, "smalltools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

BRIDGE_DIR = os.path.join(_ROOT, "data", "qmt_bridge")
HEARTBEAT_PATH = os.path.join(BRIDGE_DIR, "live_heartbeat.json")

#: 客户端行情服务端口（XtItClient 监听）。**不是** xtquantservice。
XT_DATA_PORT = 58600
#: xtquantservice 默认端口（交易服务）。极简版默认不开。
XT_TRADE_PORT = 58610
#: 桥接心跳新鲜阈值（秒）。QMT 侧 token TTL 30s，这里留余量。
BRIDGE_TTL_SEC = 60
#: 能力探测缓存有效期（秒）。避免每次调用都去连端口。
PROBE_TTL_SEC = 300

# 环境变量：强制指定通道（auto=自动判定 / bridge=只用文件桥 / direct=只用直连）
ENV_CHANNEL = "QMT_CHANNEL"

_CACHE = {}


def _now():
    return time.time()


def _bridge_state():
    """文件桥健康度（不 import xtquant，纯文件）。"""
    out = {"dir": BRIDGE_DIR, "exists": os.path.isdir(BRIDGE_DIR),
           "heartbeat_ok": False, "heartbeat_age_sec": None,
           "live": False, "sim": None}
    try:
        with open(HEARTBEAT_PATH, "r", encoding="utf-8") as f:
            hb = json.load(f)
        ts = float(hb.get("ts") or 0)
        age = _now() - ts if ts else None
        out["heartbeat_age_sec"] = round(age, 1) if age is not None else None
        out["heartbeat_ok"] = bool(age is not None and age <= BRIDGE_TTL_SEC)
        out["live"] = bool(hb.get("live"))
        out["sim"] = hb.get("sim")
    except Exception:  # noqa: BLE001
        pass
    return out


def _probe_data():
    """xtdata 只读行情能力（真连一次）。"""
    out = {"ok": False, "port": XT_DATA_PORT, "error": None, "data_dir": None}
    try:
        from xtquant import xtdata
        try:
            xtdata.connect("127.0.0.1", XT_DATA_PORT)
        except Exception:  # noqa: BLE001
            pass
        cl = xtdata.get_client()
        if cl is None:
            out["error"] = "get_client() 返回 None"
            return out
        out["ok"] = True
        try:
            out["data_dir"] = xtdata.get_data_dir()
        except Exception:  # noqa: BLE001
            pass
    except Exception as e:  # noqa: BLE001
        out["error"] = "%s: %s" % (type(e).__name__, str(e)[:120])
    return out


def _probe_trade():
    """xttrader 实盘交易能力（真连一次；需要 xtquantservice）。"""
    out = {"ok": False, "port": XT_TRADE_PORT, "error": None, "ret": None}
    try:
        from xtquant import xttrader
        tr = xttrader.XtQuantTrader("127.0.0.1", XT_TRADE_PORT, "StockAnalysisProbe")
        tr.start()
        ret = tr.connect()
        out["ret"] = ret
        if ret == 0:
            out["ok"] = True
        else:
            out["error"] = "connect() 返回 %s（xtquantservice 未启用？）" % ret
    except Exception as e:  # noqa: BLE001
        out["error"] = "%s: %s" % (type(e).__name__, str(e)[:120])
    return out


def qmt_channels(force=False):
    """返回三层能力字典（进程内缓存，默认 5 分钟）。

    字段：
        bridge_ok  文件桥可用（目录在 + 心跳新鲜）→ **默认下单/撤单通道**
        data_ok    xtdata 只读行情可用
        trade_ok   xttrader 实盘交易可用（本机当前为 False）
        preferred  实际该用哪条通道：'bridge' | 'direct'
        reason     为什么选它（中文，可直接给用户看）
    """
    now = _now()
    if not force and _CACHE and now - _CACHE.get("ts", 0) < PROBE_TTL_SEC:
        return dict(_CACHE["res"])

    forced = (os.environ.get(ENV_CHANNEL) or "").strip().lower()
    bridge = _bridge_state()
    data = _probe_data()
    trade = _probe_trade()

    bridge_ok = bool(bridge["exists"] and bridge["heartbeat_ok"])
    if forced == "bridge":
        preferred, reason = "bridge", "QMT_CHANNEL=bridge 强制走文件桥"
    elif forced == "direct":
        preferred = "direct" if trade["ok"] else "bridge"
        reason = ("QMT_CHANNEL=direct 强制直连" if trade["ok"]
                  else "QMT_CHANNEL=direct 但直连不可用 → 回落文件桥")
    elif trade["ok"]:
        preferred, reason = "direct", "xttrader.connect()==0，直连可用"
    else:
        preferred = "bridge"
        reason = ("直连不可用（%s）→ 走文件桥 orders.json/cancel_orders.json"
                  % (trade.get("error") or "未知"))

    res = {
        "bridge_ok": bridge_ok,
        "data_ok": bool(data.get("ok")),
        "trade_ok": bool(trade.get("ok")),
        "preferred": preferred,
        "reason": reason,
        "forced": forced or None,
        "bridge": bridge,
        "data": data,
        "trade": trade,
    }
    _CACHE["ts"] = now
    _CACHE["res"] = res
    return dict(res)


def channel_status():
    """人类可读的三层能力摘要（给 UI / 日志用）。"""
    c = qmt_channels()
    lines = [
        "QMT 通道能力：",
        "  文件桥(默认下单/撤单) : %s%s" % (
            "✅ 可用" if c["bridge_ok"] else "❌ 不可用",
            "｜心跳 %.0fs 前%s" % (c["bridge"]["heartbeat_age_sec"] or -1,
                                  "，live=%s" % c["bridge"]["live"])
            if c["bridge"]["heartbeat_age_sec"] is not None else ""),
        "  xtdata 只读行情       : %s%s" % (
            "✅ 可用" if c["data_ok"] else "❌ 不可用",
            "｜数据目录 %s" % c["data"].get("data_dir") if c["data_ok"] else
            "｜%s" % (c["data"].get("error") or "")),
        "  xttrader 实盘交易     : %s%s" % (
            "✅ 可用" if c["trade_ok"] else "❌ 不可用",
            "" if c["trade_ok"] else "｜%s" % (c["trade"].get("error") or "")),
        "  → 实际使用通道        : %s（%s）" % (c["preferred"], c["reason"]),
    ]
    return "\n".join(lines)


def _main():
    ap = argparse.ArgumentParser(description="QMT 通道能力单一事实源")
    ap.add_argument("--reset", action="store_true", help="清缓存重新探测")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    a = ap.parse_args()
    c = qmt_channels(force=a.reset)
    if a.json:
        print(json.dumps(c, ensure_ascii=False, indent=1))
    else:
        print(channel_status())
    return 0


if __name__ == "__main__":
    sys.exit(_main())
